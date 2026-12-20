"""Ports: the interfaces the use cases need from infrastructure (ADR-0002).

Every port has an adapter in ``adapters/outbound`` and a contract test suite in ``tests/contract``.
"""

from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from intellidoc_platform.domain.access import RepositoryScope
from intellidoc_platform.domain.answers import Prompt
from intellidoc_platform.domain.contexts import Context, SelectedDocument, SelectedPassage
from intellidoc_platform.domain.documents import (
    Chunk,
    Document,
    Embedding,
    OutboxJob,
    ParsedChunk,
    ProcessingJob,
    TextSearchConfig,
)
from intellidoc_platform.domain.extraction import Extraction, FieldValue, Template
from intellidoc_platform.domain.maps import EmbeddedPassages, Layout
from intellidoc_platform.domain.repositories import Member, Repository, Role
from intellidoc_platform.domain.search import (
    NO_FILTER,
    NO_OPTIONS,
    HitPage,
    Passage,
    ResultOptions,
    SearchFilter,
    SearchQuery,
)
from intellidoc_platform.domain.users import Principal, User, Username


class Clock(Protocol):
    def now(self) -> datetime:
        """The current time as a timezone-aware UTC datetime."""
        ...


class HealthProbe(Protocol):
    def check(self) -> bool:
        """Whether the metadata store answers a trivial query; never raises."""
        ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str:
        """A salted hash of ``password`` with a deliberately slow algorithm (NFR-4)."""
        ...

    def verify(self, password_hash: str, password: str) -> bool:
        """Whether ``password`` matches ``password_hash``; ``False`` for a malformed hash."""
        ...


@dataclass(frozen=True)
class IssuedToken:
    access_token: str
    expires_at: datetime


class TokenIssuer(Protocol):
    def issue(self, user: User) -> IssuedToken:
        """A signed access token for ``user`` that expires after the configured lifetime."""
        ...


class Authenticator(Protocol):
    def authenticate(self, credential: str) -> Principal:
        """Turn a request credential into a Principal, checking the current user record.

        Raises ``AuthenticationFailed`` if the credential is invalid or expired, or if its user
        no longer exists, is inactive or has a newer token version (ADR-0004).
        """
        ...


class UserRepository(Protocol):
    def get(self, user_id: UUID) -> User | None: ...

    def get_by_username(self, username: Username) -> User | None:
        """The user whose username equals ``username`` case-insensitively."""
        ...

    def list_page(self, *, offset: int, limit: int) -> list[User]:
        """Users ordered by username (case-insensitive)."""
        ...

    def count(self) -> int: ...

    def get_usernames(self, user_ids: Collection[UUID]) -> dict[UUID, str]:
        """The usernames of the given users; unknown IDs are left out."""
        ...

    def add(self, user: User) -> None:
        """Raises ``UsernameTaken`` if the username is taken (case-insensitive)."""
        ...

    def update(self, user: User) -> None:
        """Store all fields of ``user``. Raises ``UsernameTaken`` if the new username is taken."""
        ...

    def lock_global_admins(self) -> int:
        """Serialize changes to the set of Global Admins until the unit of work ends.

        Returns the number of active Global Admins as committed after the lock was acquired.
        Every change that could remove an active Global Admin, and the bootstrap, call this
        first, so concurrent requests cannot remove the last one (REQ-USR-3).
        """
        ...


class RepositoryCatalog(Protocol):
    """The repositories (ERD ``REPOSITORY``)."""

    def get(self, repository_id: UUID, *, for_update: bool = False) -> Repository | None:
        """The repository, active or not.

        With ``for_update`` the repository is locked until the unit of work ends, which
        serializes membership changes and renames of one repository.
        """
        ...

    def add(self, repository: Repository) -> None:
        """Raises ``RepositoryNameTaken`` if an active repository has the name (any case)."""
        ...

    def update(self, repository: Repository) -> None:
        """Store all fields. Raises ``RepositoryNameTaken`` like ``add``."""
        ...

    def list_visible(
        self, user_id: UUID, *, all_active: bool, offset: int, limit: int
    ) -> list[tuple[Repository, Role | None]]:
        """Active repositories in which the user holds a role, with that role.

        With ``all_active`` (Global Admin) all active repositories, with the user's role or
        ``None``. Ordered by name (case-insensitive), then ID.
        """
        ...

    def count_visible(self, user_id: UUID, *, all_active: bool) -> int:
        """The number of repositories ``list_visible`` returns over all pages."""
        ...

    def accessible_ids(self, user_id: UUID, *, all_active: bool) -> list[UUID]:
        """The IDs of all repositories ``list_visible`` returns, for the search scope (ADR-0005)."""
        ...


class MembershipRepository(Protocol):
    """Repository roles of users (ERD ``REPOSITORY_MEMBERSHIP``); at most one per repository."""

    def get_role(self, repository_id: UUID, user_id: UUID) -> Role | None: ...

    def set_role(self, repository_id: UUID, user_id: UUID, role: Role) -> None:
        """Grant ``role``, replacing the user's previous role in the repository."""
        ...

    def remove(self, repository_id: UUID, user_id: UUID) -> None:
        """Revoke the user's role; does nothing if they hold none."""
        ...

    def list_page(self, repository_id: UUID, *, offset: int, limit: int) -> list[Member]:
        """Members of the repository, active and inactive users, ordered by username."""
        ...

    def count(self, repository_id: UUID) -> int: ...


class DocumentRepository(Protocol):
    """Document metadata (ERD ``DOCUMENT``)."""

    def add(self, document: Document) -> None: ...

    def get(self, document_id: UUID, *, for_update: bool = False) -> Document | None:
        """The document, active or not.

        With ``for_update`` the document is locked until the unit of work ends; processing
        changes and deactivation of one document are serialized by this lock (ADR-0009).
        """
        ...

    def update_processing(self, document: Document) -> None:
        """Store the processing fields of ``document`` (status, generation, attempt, recovery
        count, start, step, error message); the caller holds the document's lock.
        """
        ...

    def list_lease_expired(self, started_before: datetime, *, limit: int) -> list[UUID]:
        """Active documents of active repositories in ``processing`` that started at or before
        ``started_before``, oldest first (recovery sweep, ADR-0007).
        """
        ...

    def list_active(self, repository_id: UUID, *, offset: int, limit: int) -> list[Document]:
        """Active documents of the repository, newest upload first, then by ID."""
        ...

    def count_active(self, repository_id: UUID) -> int: ...

    def deactivate(self, document_id: UUID) -> bool:
        """Set the document inactive if it is still active; return whether it was.

        A conditional update: of concurrent deactivations exactly one returns ``True``.
        """
        ...


class OutboxRepository(Protocol):
    """Processing jobs to publish after commit (ERD ``OUTBOX_JOB``, ADR-0007)."""

    def add(self, job: OutboxJob) -> None: ...

    def list_unpublished(self, *, limit: int) -> list[OutboxJob]:
        """Jobs not yet published, oldest generation first."""
        ...

    def claim_unpublished(self, *, limit: int) -> list[OutboxJob]:
        """Like ``list_unpublished``, but lock the jobs until the unit of work ends and skip
        jobs another unit of work holds, so relays do not publish a job concurrently.
        """
        ...

    def mark_published(self, job: ProcessingJob, published_at: datetime) -> None: ...

    def delete_published_before(self, cutoff: datetime, *, limit: int) -> int:
        """Delete up to ``limit`` jobs published before ``cutoff``, skipping locked ones; return
        how many were deleted. Unpublished jobs are never deleted.
        """
        ...


class StatementTimedOut(Exception):
    """A statement ran longer than ``UnitOfWork.limit_statements`` allowed and was aborted."""


class ChunkRepository(Protocol):
    """The chunks of documents (ERD ``CHUNK``, ADR-0009, ADR-0019)."""

    def replace(self, document_id: UUID, chunks: Sequence[Chunk]) -> None:
        """Delete the document's text chunks and insert ``chunks``, all text chunks (REQ-ING-4).
        The ``fields`` chunk is kept.

        Raises ``StatementTimedOut`` if the statement limit of the unit of work is exceeded.
        """
        ...

    def can_refresh_passages(self, document_id: UUID, *, target_version: int = 2) -> bool:
        """Lock text chunks. Only refresh legacy documents without saved passage references."""
        ...

    def replace_fields(self, document_id: UUID, chunk: Chunk | None) -> None:
        """Replace the document's ``fields`` chunk by ``chunk``, or delete it."""
        ...

    def delete_fields_of_template(self, template_id: UUID) -> None:
        """Delete the ``fields`` chunks of the documents that have the template."""
        ...

    def list_for_document(self, document_id: UUID) -> list[Chunk]:
        """The document's chunks in ``seq`` order, the ``fields`` chunk (seq -1) first."""
        ...

    def get(self, chunk_id: UUID) -> Chunk | None:
        """The chunk, text or ``fields``, of any document; ``None`` if it does not exist."""
        ...


class TemplateRepository(Protocol):
    """Extraction templates and the global templates repositories enabled (ERD
    ``EXTRACTION_TEMPLATE``, ``REPOSITORY_TEMPLATE``, ADR-0019)."""

    def get(self, template_id: UUID, *, for_update: bool = False) -> Template | None:
        """The template, active or not. With ``for_update`` it is locked until the unit of work
        ends, which serializes its changes and the extractions that read it."""
        ...

    def get_many(self, template_ids: Collection[UUID]) -> dict[UUID, Template]:
        """The templates with the given IDs, active or not; unknown IDs are left out."""
        ...

    def add(self, template: Template) -> None:
        """Raises ``TemplateNameTaken`` if an active template of the same scope has the name."""
        ...

    def update(self, template: Template) -> None:
        """Store all fields. Raises ``TemplateNameTaken`` like ``add``."""
        ...

    def list_global(self) -> list[Template]:
        """The active global templates, by name (case-insensitive), then ID."""
        ...

    def list_available(self, repository_id: UUID) -> list[Template]:
        """The repository's active templates and the active global templates it enabled, by
        name (case-insensitive), then ID (REQ-EXT-3)."""
        ...

    def enabled_ids(self, repository_id: UUID) -> set[UUID]:
        """The global templates the repository enabled, active or not."""
        ...

    def enable(self, repository_id: UUID, template_id: UUID) -> None:
        """Enable a global template; does nothing if it is enabled."""
        ...

    def disable(self, repository_id: UUID, template_id: UUID) -> None:
        """Disable a global template; does nothing if it is not enabled."""
        ...

    def clear_default(self, template_id: UUID, *, repository_id: UUID | None = None) -> None:
        """Remove the template as the default of every repository, or of one."""
        ...


class ExtractionRepository(Protocol):
    """Documents' templates, extraction state and values (ERD ``DOCUMENT_EXTRACTION``,
    ``FIELD_VALUE``, ADR-0019)."""

    def get(self, document_id: UUID, *, for_update: bool = False) -> Extraction | None:
        """The document's extraction, if it has a template. With ``for_update`` it is locked
        until the unit of work ends; claims and fenced writes hold this lock."""
        ...

    def save(self, extraction: Extraction) -> None:
        """Insert or update the document's extraction."""
        ...

    def delete(self, document_id: UUID) -> None:
        """Delete the extraction and all values of the document."""
        ...

    def list_lease_expired(self, started_before: datetime, *, limit: int) -> list[UUID]:
        """Documents whose extraction is ``extracting`` and started at or before
        ``started_before``, oldest first (recovery sweep)."""
        ...

    def values(self, document_id: UUID) -> list[FieldValue]:
        """The document's values, by key."""
        ...

    def replace_values(
        self, document_id: UUID, template_id: UUID, values: Sequence[FieldValue]
    ) -> None:
        """Replace all values of the document."""
        ...

    def delete_values_of_fields(self, template_id: UUID, keys: Collection[str]) -> None:
        """Delete the values of the template's removed fields in all documents (REQ-EXT-2)."""
        ...


class ContextRepository(Protocol):
    """Saved contexts and their selected documents and passages (ERD ``CONTEXT``,
    ``CONTEXT_DOCUMENT``, ``CONTEXT_PASSAGE``, ADR-0017)."""

    def get(self, context_id: UUID, *, for_update: bool = False) -> Context | None:
        """The context of any owner. With ``for_update`` it is locked until the unit of work
        ends, which serializes changes to its selection."""
        ...

    def add(self, context: Context) -> None: ...

    def update(self, context: Context) -> None:
        """Store the name and ``updated_at``."""
        ...

    def delete(self, context_id: UUID) -> None:
        """Delete the context and its selection; the documents are not affected."""
        ...

    def list_for_owner(self, owner_id: UUID, *, offset: int, limit: int) -> list[Context]:
        """The owner's contexts, most recently changed first, then by ID."""
        ...

    def count_for_owner(self, owner_id: UUID) -> int: ...

    def count_documents(self, context_ids: Collection[UUID]) -> dict[UUID, int]:
        """Number of selected documents per context, available or not; 0 for none."""
        ...

    def list_documents(self, context_id: UUID) -> list[SelectedDocument]:
        """All selected documents with their repositories, whatever their state, in the order
        they were added, then by document ID."""
        ...

    def add_document(self, context_id: UUID, document_id: UUID, added_at: datetime) -> None:
        """Select the document; does nothing if it is selected already."""
        ...

    def remove_document(self, context_id: UUID, document_id: UUID) -> None:
        """Remove the document from the selection; does nothing if it is not selected."""
        ...

    def count_passages(self, context_ids: Collection[UUID]) -> dict[UUID, int]:
        """Number of selected passages per context, available or not; 0 for none."""
        ...

    def list_passages(self, context_id: UUID) -> list[SelectedPassage]:
        """All selected passages whose chunk still exists, with document and repository,
        whatever their state, in the order they were added, then by chunk ID."""
        ...

    def add_passage(self, context_id: UUID, chunk_id: UUID, added_at: datetime) -> None:
        """Select the chunk; does nothing if it is selected already. The selection goes away
        with the chunk when its document's chunks are replaced."""
        ...

    def remove_passage(self, context_id: UUID, chunk_id: UUID) -> None:
        """Remove the chunk from the selection; does nothing if it is not selected."""
        ...


class CommitOutcomeUnknown(Exception):
    """The connection was lost while committing; the transaction may or may not commit.

    Raised by ``UnitOfWork.commit`` only after ``transaction_id`` was read; the caller asks
    ``TransactionStatus`` for the outcome (ADR-0012).
    """

    def __init__(self, transaction_id: str) -> None:
        super().__init__(f"Commit outcome of transaction {transaction_id} is unknown.")
        self.transaction_id = transaction_id


class UnitOfWork(Protocol):
    """One transaction over the metadata store (ADR-0002's ``MetadataRepository``).

    Changes become visible to others only on ``commit``; leaving the context without committing
    rolls them back. Reads see what other units of work have committed (read committed).
    """

    @property
    def users(self) -> UserRepository: ...

    @property
    def repositories(self) -> RepositoryCatalog: ...

    @property
    def memberships(self) -> MembershipRepository: ...

    @property
    def documents(self) -> DocumentRepository: ...

    @property
    def outbox(self) -> OutboxRepository: ...

    @property
    def chunks(self) -> ChunkRepository: ...

    @property
    def contexts(self) -> ContextRepository: ...

    @property
    def templates(self) -> TemplateRepository: ...

    @property
    def extractions(self) -> ExtractionRepository: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    def transaction_id(self) -> str:
        """The ID of this transaction, for ``TransactionStatus`` if the commit outcome is lost."""
        ...

    def limit_statements(self, seconds: float) -> None:
        """Abort any later statement of this unit of work that runs longer than ``seconds``."""
        ...

    def commit(self) -> None:
        """Commit. Raises ``CommitOutcomeUnknown`` if the connection is lost while committing
        after ``transaction_id`` was read; any other error means the transaction rolled back.
        """
        ...


type UnitOfWorkFactory = Callable[[], UnitOfWork]


class TransactionOutcome(StrEnum):
    COMMITTED = "committed"
    ABORTED = "aborted"
    IN_PROGRESS = "in progress"
    UNKNOWN = "unknown"


class TransactionStatus(Protocol):
    def outcome(self, transaction_id: str) -> TransactionOutcome:
        """The status of a transaction, read over a new connection (``pg_xact_status``).

        ``UNKNOWN`` if it cannot be determined; never raises.
        """
        ...


@dataclass(frozen=True)
class StoredObject:
    """An object being read from the object store; ``chunks`` streams its bytes."""

    size_bytes: int
    chunks: Iterator[bytes]


class ObjectNotFound(Exception):
    """The object store holds no object under the key."""


class ObjectStore(Protocol):
    """Originals in the object store (ADR-0011): put, streamed get, head and delete.

    Every method raises ``ServiceUnavailable`` if the store cannot be reached.
    """

    def put(self, key: str, source: Path, *, content_type: str) -> None:
        """Store the file at ``source`` under ``key``, replacing an object with that key."""
        ...

    def get(self, key: str) -> StoredObject:
        """Start reading the object; raises ``ObjectNotFound`` if there is none."""
        ...

    def head(self, key: str) -> int | None:
        """The object's size in bytes, or ``None`` if there is no object under ``key``."""
        ...

    def delete(self, key: str) -> None:
        """Delete the object; does nothing if there is none."""
        ...


class PdfValidator(Protocol):
    def find_problem(self, path: Path) -> str | None:
        """Why the file is not accepted as a PDF, or ``None`` if it is (REQ-DOC-2, ADR-0012).

        Accepted: it starts with the PDF header, opens without a password and has a page.
        The reason is for logs only and never contains document text.
        """
        ...


class PublishFailed(Exception):
    """The broker did not confirm the job; it may or may not have been delivered."""


class JobPublisher(Protocol):
    """Publishes processing jobs to the workers (ADR-0007)."""

    def publish(self, job: ProcessingJob) -> None:
        """Publish ``job`` persistently and wait for the broker's confirmation.

        Raises ``PublishFailed`` if the broker cannot be reached or does not confirm.
        """
        ...

    def close(self) -> None: ...


class ParsingFailed(Exception):
    """The parser could not process a document; ``message`` is stored with it (REQ-ING-3)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ParsingTimedOut(ParsingFailed):
    """The parser did not finish before the deadline and was stopped (ADR-0008)."""

    def __init__(self) -> None:
        super().__init__("timeout")


class ParsingMemoryExceeded(ParsingFailed):
    """The parser used more memory than allowed and was stopped (ADR-0008)."""

    def __init__(self) -> None:
        super().__init__("memory limit")


class DocumentParser(Protocol):
    """Extracts text (with OCR) from a PDF and splits it into chunks (ADR-0008)."""

    def parse(
        self, source: Path, *, timeout: float, on_converted: Callable[[], None]
    ) -> list[ParsedChunk]:
        """The chunks of the PDF at ``source``, in document order.

        ``on_converted`` is called once when extraction is done and chunking starts. Raises
        ``ParsingTimedOut`` after ``timeout`` seconds, ``ParsingMemoryExceeded`` above the memory
        limit and ``ParsingFailed`` for any other error; the parser stays usable afterwards.
        """
        ...

    def close(self) -> None: ...


class LanguageDetector(Protocol):
    def detect(self, text: str) -> TextSearchConfig:
        """German or English if ``text`` is clearly in that language, otherwise ``SIMPLE``."""
        ...


class EmbeddingFailed(Exception):
    """The embedding service failed or did not answer in time."""


class Embedder(Protocol):
    """Turns passages and queries into vectors (ADR-0009); separate operations, because many
    retrieval models expect different prefixes for the two. BAAI/bge-m3 (ADR-0014) uses none,
    so its adapter sends both the same way.
    """

    @property
    def model(self) -> str:
        """The identifier of the embedding model, stored with each vector."""
        ...

    def embed_passages(self, texts: Sequence[str], *, timeout: float) -> list[Embedding]:
        """One unit-length vector of ``EMBEDDING_DIMENSIONS`` per text, in order, within
        ``timeout`` seconds in total. Raises ``EmbeddingFailed``.
        """
        ...

    def embed_query(self, text: str, *, timeout: float) -> Embedding:
        """Raises ``EmbeddingFailed``."""
        ...


class Reranker(Protocol):
    def scores(self, question: str, texts: Sequence[str]) -> list[float]:
        """One relevance score per input, in input order. Raises RerankingFailed."""
        ...


class RerankingFailed(Exception):
    """The local cross-encoder could not score the candidates."""


class SearchIndex(Protocol):
    """Hybrid search over the chunks of indexed documents (ADR-0009).

    Both operations require a ``RepositoryScope`` (ADR-0005); there is no search without one.
    Only chunks of active documents in status ``indexed`` in active repositories of the scope
    that satisfy ``filters`` are considered, in every sub-query, before ranking, counting and
    facets (ADR-0017). Only the sub-queries in ``filters.match`` run, the vector sub-query only
    with a query vector. Both raise ``ServiceUnavailable`` if the index cannot be reached.
    """

    def search(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        *,
        filters: SearchFilter = NO_FILTER,
        options: ResultOptions = NO_OPTIONS,
        offset: int,
        limit: int,
    ) -> HitPage:
        """One hit per document, ranked by its best chunk plus the semantic score of the
        extracted values or ordered by ``options.order``. Includes total and facets, template
        and extracted values. A query without text and positive term browses: every document
        the filters let through, newest first (ADR-0019)."""
        ...

    def passages(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        *,
        filters: SearchFilter = NO_FILTER,
        limit: int,
    ) -> list[Passage]:
        """The top ``limit`` fused text chunks, not collapsed per document, best first; the
        ``fields`` chunk is never a passage (ADR-0019, rule 7)."""
        ...

    def neighbors(
        self, scope: RepositoryScope, seeds: Sequence[Passage], filters: SearchFilter
    ) -> list[Passage]:
        """Adjacent text in the same section, under the same permissions and filters."""
        ...

    def embedded_passages(self, scope: RepositoryScope, *, limit: int) -> EmbeddedPassages:
        """The chunks with an embedding of the configured model, of the same documents as the
        other operations, the most recently uploaded documents first and in document order
        within a document, at most ``limit``; and how many there are in total (REQ-MAP-2).
        """
        ...


class PassageLayout(Protocol):
    """Lays out passage vectors in two dimensions (ADR-0018).

    The same vectors always get the same points, also when a query is placed among them.
    """

    def layout(
        self, vectors: Sequence[Embedding], query: Embedding | None, *, neighbours: int
    ) -> Layout:
        """One point per vector; with a query, its point and its ``neighbours`` most similar
        vectors by cosine similarity of the full vectors."""
        ...


@dataclass(frozen=True)
class StoredSetting:
    """A system-wide setting with who changed it last and when (diagrams/erd.md)."""

    value: str
    updated_by: UUID | None
    """The Global Admin who changed it last; ``None`` for the migration's default."""
    updated_at: datetime


class SystemSettings(Protocol):
    """The system-wide settings in the metadata store (diagrams/erd.md, ``SYSTEM_SETTING``).

    Read without a cache, so a change takes effect with the next request (ADR-0010).
    """

    def get(self, name: str) -> str | None:
        """The value of the setting, ``None`` if it does not exist. Raises any error of the
        store; the caller fails closed.
        """
        ...

    def read(self, name: str) -> StoredSetting | None:
        """The setting with who changed it last and when, ``None`` if it does not exist."""
        ...

    def put(self, name: str, value: str, *, updated_by: UUID, updated_at: datetime) -> None:
        """Create or change the setting, committed when this returns. A value the store does
        not allow for the setting raises."""
        ...


class AnswerModelFailed(Exception):
    """The answer model failed, sent no usable answer or did not answer in time."""


class AnswerModel(Protocol):
    """A language model that generates an answer from a prompt (ADR-0010).

    One implementation serves the local answer model and any external provider through the
    OpenAI-compatible chat completions API. The model gets no tools and no access to anything but
    the prompt.
    """

    def generate(self, prompt: Prompt, *, max_tokens: int, timeout: float) -> str:
        """The answer text, at most ``max_tokens`` tokens long, within ``timeout`` seconds.

        Raises ``AnswerModelFailed``; its message never contains the prompt or the answer.
        """
        ...

    def stream(self, prompt: Prompt, *, max_tokens: int, timeout: float) -> Iterator[str]:
        """The answer text in pieces as the model generates it (ADR-0020); joined, they are the
        answer ``generate`` would give. The whole answer must arrive within ``timeout`` seconds.

        Raises ``AnswerModelFailed`` before the first piece or between pieces; closing the
        iterator early ends the request to the model.
        """
        ...


class ExtractionModelFailed(Exception):
    """The extraction model failed, sent no usable answer or did not answer in time; the
    message never contains document text and is stored with the extraction."""


class ExtractionModel(Protocol):
    """A language model that fills a template's fields (ADR-0019, rule 4): the local model, or
    the external provider while a Global Admin has enabled it for extraction (ADR-0021).
    """

    def extract(
        self, prompt: Prompt, schema: dict[str, object], *, max_tokens: int, timeout: float
    ) -> str:
        """The model's answer, constrained to the JSON ``schema``, within ``timeout`` seconds.

        Raises ``ExtractionModelFailed``.
        """
        ...
