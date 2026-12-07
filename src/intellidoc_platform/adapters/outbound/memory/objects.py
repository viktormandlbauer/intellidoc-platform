"""In-memory object store for unit tests."""

import threading
from collections.abc import Iterator
from pathlib import Path

from intellidoc_platform.application.ports import ObjectNotFound, StoredObject
from intellidoc_platform.domain.errors import ServiceUnavailable

CHUNK_BYTES = 64 * 1024


class InMemoryObjectStore:
    """Objects as bytes in a dict; ``available = False`` simulates an unreachable store."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}
        self.available = True
        self._lock = threading.Lock()

    def put(self, key: str, source: Path, *, content_type: str) -> None:
        self._ensure_available()
        data = source.read_bytes()
        with self._lock:
            self.objects[key] = data
            self.content_types[key] = content_type

    def get(self, key: str) -> StoredObject:
        self._ensure_available()
        with self._lock:
            data = self.objects.get(key)
        if data is None:
            raise ObjectNotFound(key)
        return StoredObject(size_bytes=len(data), chunks=_chunks(data))

    def head(self, key: str) -> int | None:
        self._ensure_available()
        with self._lock:
            data = self.objects.get(key)
        return None if data is None else len(data)

    def delete(self, key: str) -> None:
        self._ensure_available()
        with self._lock:
            self.objects.pop(key, None)
            self.content_types.pop(key, None)

    def _ensure_available(self) -> None:
        if not self.available:
            raise ServiceUnavailable("The object store cannot be reached.")


def _chunks(data: bytes) -> Iterator[bytes]:
    for start in range(0, len(data), CHUNK_BYTES):
        yield data[start : start + CHUNK_BYTES]
