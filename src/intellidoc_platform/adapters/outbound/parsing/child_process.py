"""``DocumentParser`` that runs a converter in a reusable child process (ADR-0008).

The child (``spawn``) creates the converter once, which loads its models, then converts one
document per request. The parent waits for the result at most until the deadline and polls the
child's resident memory (including its own child processes, e.g. Tesseract); on timeout or above
the memory limit it kills the child and starts a new one. A new child is also started after a
configurable number of documents, to contain memory leaks.

Messages from the child: ``("converted",)`` when conversion is done and chunking starts, then
``("result", chunks)`` or ``("error", message)``.
"""

import contextlib
import logging
import multiprocessing
import time
from collections.abc import Callable
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any, Protocol

import psutil

from intellidoc_platform.application.ports import (
    ParsingFailed,
    ParsingMemoryExceeded,
    ParsingTimedOut,
)
from intellidoc_platform.domain.documents import ParsedChunk

logger = logging.getLogger(__name__)

DEFAULT_MEMORY_LIMIT_BYTES = 4 * 1024**3
DEFAULT_MAX_DOCUMENTS_PER_CHILD = 50
DEFAULT_POLL_SECONDS = 0.25
# Error messages are stored with the document (REQ-ING-3); long ones are cut.
ERROR_MESSAGE_CHARACTERS = 500


class Converter(Protocol):
    """Converts and chunks one document; runs inside the child process."""

    def convert(self, source: Path, report_converted: Callable[[], None]) -> list[ParsedChunk]:
        """Call ``report_converted`` once extraction is done, then return the chunks."""
        ...


class Connection(Protocol):
    """One end of a ``multiprocessing`` pipe (``PipeConnection`` on Windows)."""

    # Any: pipes carry arbitrary picklable messages.
    def send(self, obj: Any) -> None: ...
    def recv(self) -> Any: ...
    def poll(self, timeout: float | None = ...) -> bool: ...
    def close(self) -> None: ...


type ConverterFactory = Callable[[], Converter]
"""Creates the converter in the child; must be picklable (a module-level class or function)."""


def _describe(error: BaseException) -> str:
    text = str(error).strip()
    message = f"{type(error).__name__}: {text}" if text else type(error).__name__
    return message[:ERROR_MESSAGE_CHARACTERS]


def _serve(connection: Connection, factory: ConverterFactory) -> None:
    """The child's main loop."""
    converter: Converter | None = None
    startup_error: str | None = None
    try:
        converter = factory()
    except Exception as error:
        startup_error = f"the parser could not start: {_describe(error)}"
    while True:
        try:
            request = connection.recv()
        except EOFError:
            return
        if request[0] == "stop":
            return
        if converter is None:
            connection.send(("error", startup_error))
            continue
        try:
            chunks = converter.convert(Path(request[1]), lambda: connection.send(("converted",)))
        except Exception as error:
            connection.send(("error", _describe(error)))
        else:
            connection.send(("result", chunks))


class ChildProcessParser:
    """Not thread-safe: one parse at a time, as the worker processes one job at a time."""

    def __init__(
        self,
        factory: ConverterFactory,
        *,
        memory_limit_bytes: int = DEFAULT_MEMORY_LIMIT_BYTES,
        max_documents_per_child: int = DEFAULT_MAX_DOCUMENTS_PER_CHILD,
        poll_seconds: float = DEFAULT_POLL_SECONDS,
    ) -> None:
        self._factory = factory
        self._memory_limit = memory_limit_bytes
        self._max_documents = max_documents_per_child
        self._poll = poll_seconds
        self._context = multiprocessing.get_context("spawn")
        self._process: BaseProcess | None = None
        self._connection: Connection | None = None
        self._documents = 0

    def start(self) -> None:
        """Start the child now, so it loads its models before the first document."""
        if self._process is None or not self._process.is_alive():
            self._start()

    def parse(
        self, source: Path, *, timeout: float, on_converted: Callable[[], None]
    ) -> list[ParsedChunk]:
        deadline = time.monotonic() + timeout
        if self._documents >= self._max_documents:
            self._stop()
        self.start()
        process, connection = self._process, self._connection
        assert process is not None  # noqa: S101  # started above
        assert connection is not None  # noqa: S101  # started above
        self._documents += 1
        try:
            connection.send(("convert", str(source)))
        except OSError:
            self._kill()
            raise ParsingFailed(self._exit_message(process)) from None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._kill()
                raise ParsingTimedOut()
            try:
                ready = connection.poll(min(self._poll, remaining))
                message = connection.recv() if ready else None
            except (EOFError, OSError):  # the child exited; Windows reports a broken pipe
                self._kill()
                raise ParsingFailed(self._exit_message(process)) from None
            if message is not None:
                if message[0] == "converted":
                    try:
                        on_converted()
                    except BaseException:
                        self._kill()  # the child is still chunking; its result is not wanted
                        raise
                elif message[0] == "result":
                    chunks: list[ParsedChunk] = message[1]
                    return chunks
                else:
                    raise ParsingFailed(str(message[1]))
            elif not process.is_alive():
                self._kill()
                raise ParsingFailed(self._exit_message(process))
            if self._resident_memory(process) > self._memory_limit:
                self._kill()
                raise ParsingMemoryExceeded()

    def close(self) -> None:
        self._stop()

    def _start(self) -> None:
        parent, child = self._context.Pipe()
        process = self._context.Process(
            target=_serve, args=(child, self._factory), name="document-parser", daemon=True
        )
        process.start()
        child.close()
        self._process, self._connection, self._documents = process, parent, 0
        logger.info("Started document parser process %s", process.pid)

    def _stop(self) -> None:
        """Ask the child to exit after its current document; kill it if it does not."""
        process, connection = self._process, self._connection
        if process is None or connection is None:
            return
        with contextlib.suppress(OSError):
            connection.send(("stop",))
        process.join(timeout=10)
        self._kill()

    def _kill(self) -> None:
        """Kill the child and its own child processes; the next parse starts a new one."""
        process, connection = self._process, self._connection
        self._process, self._connection = None, None
        if connection is not None:
            connection.close()
        if process is None:
            return
        if process.is_alive() and process.pid is not None:
            try:
                tree = psutil.Process(process.pid)
                for descendant in tree.children(recursive=True):
                    descendant.kill()
                tree.kill()
            except psutil.NoSuchProcess:
                pass
        process.join(timeout=10)
        logger.info("Stopped document parser process %s", process.pid)

    @staticmethod
    def _resident_memory(process: BaseProcess) -> int:
        if process.pid is None:
            return 0
        try:
            tree = psutil.Process(process.pid)
            total = tree.memory_info().rss
            for descendant in tree.children(recursive=True):
                with contextlib.suppress(psutil.NoSuchProcess):
                    total += descendant.memory_info().rss
            return total
        except psutil.NoSuchProcess:
            return 0

    @staticmethod
    def _exit_message(process: BaseProcess) -> str:
        process.join(timeout=1)
        return f"the parser exited unexpectedly (exit code {process.exitcode})"


def docling_converter(
    tokenizer_path: str, max_tokens: int, ocr_languages: tuple[str, ...] = ("deu", "eng")
) -> Converter:
    """``ConverterFactory`` for Docling; imports Docling only in the child process.

    Bind the arguments with ``functools.partial``; the factory is pickled for the child.
    """
    from intellidoc_platform.adapters.outbound.parsing.docling_converter import (
        DoclingConverter,
    )

    return DoclingConverter(
        tokenizer_path=tokenizer_path, max_tokens=max_tokens, ocr_languages=ocr_languages
    )
