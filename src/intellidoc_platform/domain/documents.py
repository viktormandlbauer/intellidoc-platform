"""Documents, their names and processing status (US-5, US-6, US-9, REQ-DOC-1..8, REQ-ING-2..4)."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum, StrEnum, auto
from uuid import UUID

DOCUMENT_NAME_MAX_LENGTH = 255
DEFAULT_DOCUMENT_NAME = "document.pdf"
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


class ProcessingStatus(StrEnum):
    """Processing status of a document (REQ-ING-2)."""

    PENDING = "pending"
    PROCESSING = "processing"
    INDEXED = "indexed"
    FAILED = "failed"


ALLOWED_TRANSITIONS: dict[ProcessingStatus, frozenset[ProcessingStatus]] = {
    # Claim by a worker, or the job cannot be delivered (dead letter).
    ProcessingStatus.PENDING: frozenset({ProcessingStatus.PROCESSING, ProcessingStatus.FAILED}),
    # Finished, failed, or reset by the recovery sweep after a worker interruption (NFR-7).
    ProcessingStatus.PROCESSING: frozenset(
        {ProcessingStatus.INDEXED, ProcessingStatus.FAILED, ProcessingStatus.PENDING}
    ),
    # Retry (REQ-ING-6).
    ProcessingStatus.FAILED: frozenset({ProcessingStatus.PENDING}),
    ProcessingStatus.INDEXED: frozenset(),
}
"""The transitions of REQ-ING-2; every other status change is rejected."""


class InvalidTransition(Exception):
    """A status change outside REQ-ING-2; a programming error, never shown to a client."""

    def __init__(self, current: ProcessingStatus, target: ProcessingStatus) -> None:
        super().__init__(f"Processing status cannot change from {current} to {target}.")


class ProcessingStep(StrEnum):
    """The step a document is in or failed in (REQ-ING-3, ADR-0007, ADR-0008)."""

    DELIVER = "deliver"
    """The job could not be delivered to a worker (dead-lettered before any claim)."""
    EXTRACT = "extract"
    CHUNK = "chunk"
    EMBED = "embed"
    INDEX = "index"


TIMEOUT_MESSAGE = "timeout"
MEMORY_LIMIT_MESSAGE = "memory limit"
INTERRUPTED_MESSAGE = "processing interrupted repeatedly"
UNDELIVERABLE_MESSAGE = "the job could not be delivered to a worker"
ERROR_MESSAGE_MAX_LENGTH = 1000


class Recovery(Enum):
    """What the recovery sweep did with a document (ADR-0007)."""

    NOT_DUE = auto()
    """Not in ``processing``, inactive, or its lease has not expired: nothing changed."""
    REQUEUED = auto()
    """Set back to ``pending`` with the next enqueue generation."""
    FAILED = auto()
    """The maximum number of recoveries was reached: set to ``failed``."""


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

    # Processing (ADR-0007). Each method changes the document only if its precondition holds and
    # returns whether it did; the caller holds the document's row lock and stores the result.
    # Inactive documents are never changed: their status is frozen (REQ-DOC-7).

    def claim(self, enqueue_generation: int, now: datetime) -> bool:
        """Start processing for a job of ``enqueue_generation``: ``pending → processing``.

        Fails if the document is inactive, not ``pending``, or the job is of an older generation.
        """
        if not (
            self.active
            and self.processing_status is ProcessingStatus.PENDING
            and enqueue_generation == self.enqueue_generation
        ):
            return False
        self._move(ProcessingStatus.PROCESSING)
        self.processing_attempt += 1
        self.processing_started_at = now
        self.processing_step = ProcessingStep.EXTRACT
        self.error_message = None
        return True

    def holds(self, attempt: int) -> bool:
        """Whether a worker that claimed ``attempt`` may still write (fencing, ADR-0007)."""
        return (
            self.active
            and self.processing_status is ProcessingStatus.PROCESSING
            and self.processing_attempt == attempt
        )

    def record_step(self, attempt: int, step: ProcessingStep) -> bool:
        if not self.holds(attempt):
            return False
        self.processing_step = step
        return True

    def fail(self, attempt: int, step: ProcessingStep, message: str) -> bool:
        """``processing → failed`` with the failed step and the error message (REQ-ING-3)."""
        if not self.holds(attempt):
            return False
        self._move(ProcessingStatus.FAILED)
        self.processing_step = step
        self.error_message = message[:ERROR_MESSAGE_MAX_LENGTH]
        return True

    def mark_indexed(self, attempt: int) -> bool:
        """``processing → indexed``; the caller replaces the chunks in the same transaction."""
        if not self.holds(attempt):
            return False
        self._move(ProcessingStatus.INDEXED)
        self.error_message = None
        return True

    def fail_undelivered(self, enqueue_generation: int) -> bool:
        """``pending → failed`` with step ``deliver`` for a dead-lettered job (ADR-0007).

        Only if the document is active, still ``pending`` and the job's generation is current.
        """
        if not (
            self.active
            and self.processing_status is ProcessingStatus.PENDING
            and enqueue_generation == self.enqueue_generation
        ):
            return False
        self._move(ProcessingStatus.FAILED)
        self.processing_step = ProcessingStep.DELIVER
        self.error_message = UNDELIVERABLE_MESSAGE
        return True

    def lease_expired(self, now: datetime, lease: timedelta) -> bool:
        """Whether the document is being processed for longer than ``lease`` (NFR-7)."""
        return (
            self.active
            and self.processing_status is ProcessingStatus.PROCESSING
            and self.processing_started_at is not None
            and self.processing_started_at + lease <= now
        )

    def recover(self, now: datetime, lease: timedelta, max_recoveries: int) -> Recovery:
        """Reset a document whose worker stopped: ``processing → pending`` with the next
        generation, or ``failed`` once ``max_recoveries`` is reached (ADR-0007).

        On ``REQUEUED`` the caller adds the outbox job of the new generation.
        """
        if not self.lease_expired(now, lease):
            return Recovery.NOT_DUE
        if self.recovery_count >= max_recoveries:
            self._move(ProcessingStatus.FAILED)
            self.error_message = INTERRUPTED_MESSAGE
            return Recovery.FAILED
        self._move(ProcessingStatus.PENDING)
        self.recovery_count += 1
        self.enqueue_generation += 1
        self.processing_started_at = None
        self.processing_step = None
        return Recovery.REQUEUED

    def _move(self, target: ProcessingStatus) -> None:
        if target not in ALLOWED_TRANSITIONS[self.processing_status]:
            raise InvalidTransition(self.processing_status, target)
        self.processing_status = target


class JobKind(StrEnum):
    """What a job asks a worker to do (ADR-0007, ADR-0019)."""

    PROCESS = "process"
    """Extract text, chunk, embed and index the document."""
    EXTRACT = "extract"
    """Extract the fields of the document's template."""


@dataclass(frozen=True)
class ProcessingJob:
    """The message that asks a worker to process a document or extract its fields (ADR-0007,
    ADR-0019); the generation is the document's or the extraction's, by ``kind``."""

    document_id: UUID
    enqueue_generation: int
    kind: JobKind = JobKind.PROCESS


@dataclass(frozen=True)
class OutboxJob:
    """A job to publish after commit (ADR-0007), keyed by document, kind and generation."""

    document_id: UUID
    enqueue_generation: int
    published_at: datetime | None = None
    kind: JobKind = JobKind.PROCESS

    @property
    def job(self) -> ProcessingJob:
        return ProcessingJob(self.document_id, self.enqueue_generation, self.kind)

    @property
    def key(self) -> tuple[UUID, JobKind, int]:
        return (self.document_id, self.kind, self.enqueue_generation)


class TextSearchConfig(StrEnum):
    """The PostgreSQL text-search configuration of a document's chunks (ADR-0009)."""

    GERMAN = "german"
    ENGLISH = "english"
    SIMPLE = "simple"
    """The language is unknown."""


type PageBox = tuple[float, float, float, float]
"""Left, top, right, bottom as fractions of the page, measured from the top left."""


@dataclass(frozen=True)
class ParsedChunk:
    """A passage of a document as the parser returns it (ADR-0008).

    Text belongs to a single PDF page. Ancestor headings are separate retrieval context.
    """

    text: str
    page: int
    headings: tuple[str, ...] = ()
    boxes: tuple[PageBox, ...] = ()
    content_type: str = "text"


type Embedding = tuple[float, ...]
"""A unit-length passage or query vector of the embedding model."""

EMBEDDING_DIMENSIONS = 1024
"""Vector dimension of the embedding model BAAI/bge-m3 (ADR-0014); the column type depends on it."""


class ChunkKind(StrEnum):
    """Text chunks come from processing; the ``fields`` chunk holds the extracted values
    (ADR-0019, rule 7)."""

    TEXT = "text"
    FIELDS = "fields"


FIELDS_CHUNK_SEQ = -1


@dataclass(frozen=True)
class Chunk:
    """A stored passage of a document (ERD ``CHUNK``); ``seq`` orders a document's chunks.

    ``embedding`` and ``embedding_model`` are set together. Chunks indexed before the embedding
    model existed have neither and are found only lexically until reprocessed (ADR-0009).
    """

    id: UUID
    document_id: UUID
    seq: int
    page: int
    text: str
    headings: tuple[str, ...]
    text_search_config: TextSearchConfig
    embedding: Embedding | None = None
    embedding_model: str | None = None
    kind: ChunkKind = ChunkKind.TEXT
    boxes: tuple[PageBox, ...] = ()
    content_type: str = "text"
    context_text: str = ""
    embedding_version: int = 1

    def __post_init__(self) -> None:
        if (self.embedding is None) != (self.embedding_model is None):
            raise ValueError("embedding and embedding_model are set together")
        if (self.kind is ChunkKind.FIELDS) != (self.seq == FIELDS_CHUNK_SEQ):
            raise ValueError("the fields chunk, and only it, has seq -1")
