"""Documents, their names and processing status (US-5, US-6, US-9, REQ-DOC-1..8, REQ-ING-2)."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

DOCUMENT_NAME_MAX_LENGTH = 255
DEFAULT_DOCUMENT_NAME = "document.pdf"
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


class ProcessingStatus(StrEnum):
    """Processing status of a document (REQ-ING-2); set by the pipeline from phase 4 on."""

    PENDING = "pending"
    PROCESSING = "processing"
    INDEXED = "indexed"
    FAILED = "failed"


def document_name(client_name: str | None) -> str:
    """The name stored for an upload, derived from the client's file name (ADR-0012).

    Path components (``/`` and ``\\``) and control characters are removed and the length is
    limited; the name is metadata only and never part of a storage key. An empty result becomes
    ``document.pdf``.
    """
    name = re.split(r"[/\\]", client_name or "")[-1]
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C")).strip()
    if name in {"", ".", ".."}:
        return DEFAULT_DOCUMENT_NAME
    if len(name) > DOCUMENT_NAME_MAX_LENGTH:
        stem, dot, extension = name.rpartition(".")
        if dot and stem and len(extension) <= 10:
            name = stem[: DOCUMENT_NAME_MAX_LENGTH - len(extension) - 1].rstrip() + "." + extension
        else:
            name = name[:DOCUMENT_NAME_MAX_LENGTH].rstrip()
    return name


def original_key(document_id: UUID) -> str:
    """The object store key of a document's original; derived from its ID only (ADR-0012)."""
    return f"originals/{document_id}"


@dataclass
class Document:
    """An uploaded PDF and its metadata (REQ-DOC-3); never physically deleted (REQ-DOC-6).

    The processing fields follow ADR-0007; upload sets generation 1 and attempt 0.
    """

    id: UUID
    repository_id: UUID
    uploader_id: UUID
    name: str
    size_bytes: int
    sha256: str
    uploaded_at: datetime
    active: bool = True
    processing_status: ProcessingStatus = ProcessingStatus.PENDING
    enqueue_generation: int = 1
    processing_attempt: int = 0
    recovery_count: int = 0
    processing_started_at: datetime | None = None
    processing_step: str | None = None
    error_message: str | None = None

    def __post_init__(self) -> None:
        if not _SHA256_HEX.fullmatch(self.sha256):
            raise ValueError("sha256 must be 64 lowercase hexadecimal digits")
        if self.size_bytes < 0:
            raise ValueError("size_bytes must not be negative")


@dataclass(frozen=True)
class OutboxJob:
    """A processing job to publish after commit (ADR-0007), keyed by document and generation."""

    document_id: UUID
    enqueue_generation: int
    published_at: datetime | None = None
