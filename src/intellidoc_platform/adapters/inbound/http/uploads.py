"""Streaming receipt of an upload into a temporary file (ADR-0012).

The multipart body is parsed as a stream; the one file part ``file`` is written to a temporary
file while its bytes are counted and hashed. The body is never held in memory in full, and
reading stops with 413 as soon as the file exceeds the limit.
"""

import hashlib
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import IO

from fastapi import Request
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.concurrency import run_in_threadpool

from intellidoc_platform.application.documents import ReceivedFile
from intellidoc_platform.domain.errors import DocumentTooLarge, InvalidValue

FILE_FIELD = "file"
# Allowance for the multipart framing around the file when the declared Content-Length is
# checked: boundaries and part headers. The file itself is limited exactly while reading.
MULTIPART_OVERHEAD_BYTES = 64 * 1024


class InvalidUploadRequest(InvalidValue):
    def __init__(self, message: str) -> None:
        super().__init__(f"{message} Send the PDF as multipart/form-data in one part 'file'.")


class _FilePartWriter:
    """Callbacks for ``MultipartParser``: writes the ``file`` part, rejects every other part."""

    def __init__(self, target: IO[bytes], max_bytes: int) -> None:
        self._target = target
        self._max_bytes = max_bytes
        self._header_field = b""
        self._header_value = b""
        self._headers: dict[bytes, bytes] = {}
        self._in_file = False
        self.received = False
        self.client_name: str | None = None
        self.size_bytes = 0
        self.sha256 = hashlib.sha256()

    def on_part_begin(self) -> None:
        self._headers = {}

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._header_field += data[start:end]

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._header_value += data[start:end]

    def on_header_end(self) -> None:
        self._headers[self._header_field.lower()] = self._header_value
        self._header_field = b""
        self._header_value = b""

    def on_headers_finished(self) -> None:
        _, options = parse_options_header(self._headers.get(b"content-disposition", b""))
        name = options.get(b"name")
        filename = options.get(b"filename")
        if name != FILE_FIELD.encode() or filename is None:
            raise InvalidUploadRequest("Unexpected form field.")
        if self.received:
            raise InvalidUploadRequest("Only one file can be uploaded per request.")
        self.received = True
        self._in_file = True
        self.client_name = filename.decode("utf-8", errors="replace")

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if not self._in_file:
            return
        chunk = data[start:end]
        self.size_bytes += len(chunk)
        if self.size_bytes > self._max_bytes:
            raise DocumentTooLarge(self._max_bytes)
        self.sha256.update(chunk)
        self._target.write(chunk)

    def on_part_end(self) -> None:
        self._in_file = False


def _boundary(request: Request) -> bytes:
    content_type, options = parse_options_header(request.headers.get("content-type", ""))
    boundary = options.get(b"boundary")
    if content_type != b"multipart/form-data" or not boundary:
        raise InvalidUploadRequest("The request is not multipart/form-data.")
    return boundary


def check_declared_length(request: Request, max_bytes: int) -> None:
    """Reject a declared ``Content-Length`` above the limit before reading (413)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes + MULTIPART_OVERHEAD_BYTES:
        raise DocumentTooLarge(max_bytes)


@asynccontextmanager
async def receive_file(
    request: Request, *, max_bytes: int, temp_dir: str | None = None
) -> AsyncIterator[ReceivedFile]:
    """Receive the file part into a temporary file that is deleted on leaving the context.

    Raises ``DocumentTooLarge`` (413) and ``InvalidValue`` (422) for a malformed request.
    """
    boundary = _boundary(request)
    check_declared_length(request, max_bytes)
    descriptor, name = tempfile.mkstemp(prefix="upload-", suffix=".pdf", dir=temp_dir)
    path = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as target:
            writer = _FilePartWriter(target, max_bytes)
            parser = MultipartParser(
                boundary,
                {
                    "on_part_begin": writer.on_part_begin,
                    "on_header_field": writer.on_header_field,
                    "on_header_value": writer.on_header_value,
                    "on_header_end": writer.on_header_end,
                    "on_headers_finished": writer.on_headers_finished,
                    "on_part_data": writer.on_part_data,
                    "on_part_end": writer.on_part_end,
                },
            )
            try:
                async for chunk in request.stream():
                    if chunk:
                        # Parsing, hashing and writing run off the event loop.
                        await run_in_threadpool(parser.write, chunk)
                parser.finalize()
            except MultipartParseError:
                raise InvalidUploadRequest("The multipart body is malformed.") from None
        if not writer.received:
            raise InvalidUploadRequest("The request contains no file.")
        yield ReceivedFile(
            path=path,
            client_name=writer.client_name,
            size_bytes=writer.size_bytes,
            sha256=writer.sha256.hexdigest(),
        )
    finally:
        with suppress(FileNotFoundError):
            path.unlink()
