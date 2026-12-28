"""Contract of the ObjectStore port (ADR-0011); runs against the in-memory store and RustFS."""

import hashlib
import os
from pathlib import Path

import pytest

from intellidoc_platform.adapters.outbound.storage.s3 import S3ObjectStore
from intellidoc_platform.application.ports import ObjectNotFound, ObjectStore
from intellidoc_platform.domain.errors import ServiceUnavailable
from tests.pdfs import pdf_bytes


def _file(tmp_path: Path, content: bytes, name: str = "original.pdf") -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


def test_put_then_get_returns_the_same_bytes(object_store: ObjectStore, tmp_path: Path) -> None:
    content = pdf_bytes()
    object_store.put("originals/a", _file(tmp_path, content), content_type="application/pdf")

    stored = object_store.get("originals/a")

    assert stored.size_bytes == len(content)
    assert b"".join(stored.chunks) == content


def test_large_object_is_streamed_in_chunks(object_store: ObjectStore, tmp_path: Path) -> None:
    content = pdf_bytes() + b"%" + os.urandom(12 * 1024 * 1024)
    object_store.put("originals/large", _file(tmp_path, content), content_type="application/pdf")

    stored = object_store.get("originals/large")
    digest = hashlib.sha256()
    chunk_count = 0
    largest = 0
    for chunk in stored.chunks:
        digest.update(chunk)
        chunk_count += 1
        largest = max(largest, len(chunk))

    assert digest.hexdigest() == hashlib.sha256(content).hexdigest()
    assert chunk_count > 1
    assert largest <= 1024 * 1024


def test_head_returns_size_or_none(object_store: ObjectStore, tmp_path: Path) -> None:
    object_store.put("originals/a", _file(tmp_path, b"12345"), content_type="application/pdf")

    assert object_store.head("originals/a") == 5
    assert object_store.head("originals/missing") is None


def test_get_of_a_missing_object_raises(object_store: ObjectStore) -> None:
    with pytest.raises(ObjectNotFound):
        object_store.get("originals/missing")


def test_put_replaces_an_existing_object(object_store: ObjectStore, tmp_path: Path) -> None:
    object_store.put("k", _file(tmp_path, b"first", "1"), content_type="application/pdf")
    object_store.put("k", _file(tmp_path, b"second", "2"), content_type="application/pdf")

    assert b"".join(object_store.get("k").chunks) == b"second"


def test_delete_removes_the_object_and_is_idempotent(
    object_store: ObjectStore, tmp_path: Path
) -> None:
    object_store.put("k", _file(tmp_path, b"x"), content_type="application/pdf")

    object_store.delete("k")
    object_store.delete("k")

    assert object_store.head("k") is None


def test_empty_object(object_store: ObjectStore, tmp_path: Path) -> None:
    object_store.put("empty", _file(tmp_path, b""), content_type="application/pdf")

    stored = object_store.get("empty")
    assert stored.size_bytes == 0
    assert b"".join(stored.chunks) == b""


@pytest.mark.s3
def test_unreachable_store_raises_service_unavailable(tmp_path: Path) -> None:
    store = S3ObjectStore(
        endpoint_url="http://127.0.0.1:9",
        access_key_id="x",
        secret_access_key="y",
        bucket="unreachable",
        max_attempts=1,
    )

    with pytest.raises(ServiceUnavailable):
        store.head("k")
    with pytest.raises(ServiceUnavailable):
        store.put("k", _file(tmp_path, b"x"), content_type="application/pdf")


@pytest.mark.s3
def test_ensure_bucket_is_idempotent(s3_settings: dict[str, str]) -> None:
    store = S3ObjectStore(**s3_settings, bucket="contract-idempotent")

    store.ensure_bucket()
    store.ensure_bucket()
