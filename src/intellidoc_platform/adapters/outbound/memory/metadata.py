"""In-memory metadata store for unit tests; behaves like the PostgreSQL adapter (read committed).

Each unit of work collects its writes and applies them to the shared committed state on
``commit``. ``commit_fault`` simulates a commit that fails in one of the ways ADR-0012 handles.
"""

import itertools
import threading
from collections.abc import Collection, Iterable, Sequence
from dataclasses import replace
from datetime import datetime
from enum import Enum, auto
from types import TracebackType
from typing import Self
from uuid import UUID

from intellidoc_platform.application.ports import (
    CommitOutcomeUnknown,
    TransactionOutcome,
)
from intellidoc_platform.domain.contexts import Context, SelectedDocument, SelectedPassage
from intellidoc_platform.domain.documents import (
    Chunk,
    ChunkKind,
    Document,
    JobKind,
    OutboxJob,
    ProcessingJob,
    ProcessingStatus,
)
from intellidoc_platform.domain.errors import RepositoryNameTaken, UsernameTaken
from intellidoc_platform.domain.extraction import (
    Extraction,
    ExtractionStatus,
    FieldValue,
    Template,
    TemplateNameTaken,
)
from intellidoc_platform.domain.repositories import Member, Repository, Role
from intellidoc_platform.domain.users import User, Username


class CommitFault(Enum):
    """A simulated commit failure; consumed by the next commit that reads its transaction ID."""

    REJECTED = auto()
    """The database rejects the commit: nothing is applied, the outcome is known."""
    LOST_AFTER_COMMIT = auto()
    """The commit is applied, but the connection is lost before the client hears of it."""
    LOST_ABORTED = auto()
    """The connection is lost before the commit; the transaction is aborted."""
    LOST_IN_PROGRESS = auto()
    """The connection is lost before the commit; the transaction stays in progress."""


class CommitRejected(Exception):
    """Raised for ``CommitFault.REJECTED``."""


class InMemoryStore:
    """Committed state shared by all units of work created from it."""

    def __init__(self) -> None:
        self.users: dict[UUID, User] = {}
        self.repositories: dict[UUID, Repository] = {}
        self.memberships: dict[tuple[UUID, UUID], Role] = {}
        self.documents: dict[UUID, Document] = {}
        self.outbox: dict[tuple[UUID, JobKind, int], OutboxJob] = {}
        self.chunks: dict[UUID, list[Chunk]] = {}
        self.contexts: dict[UUID, Context] = {}
        self.context_documents: dict[tuple[UUID, UUID], datetime] = {}
        self.context_passages: dict[tuple[UUID, UUID], datetime] = {}
        """Per context and chunk: when it was selected."""
        self.templates: dict[UUID, Template] = {}
        self.repository_templates: set[tuple[UUID, UUID]] = set()
        self.extractions: dict[UUID, Extraction] = {}
        self.field_values: dict[UUID, tuple[UUID, list[FieldValue]]] = {}
        """Per document: its template and values."""
        self.commit_lock = threading.Lock()
        self.context_lock = threading.Lock()
        self.global_admin_lock = threading.Lock()
        self.repository_lock = threading.Lock()
        self.document_locks: dict[UUID, threading.Lock] = {}
        self.template_locks: dict[UUID, threading.Lock] = {}
        self.extraction_locks: dict[UUID, threading.Lock] = {}
        self.locked_outbox: set[tuple[UUID, JobKind, int]] = set()
        self.commit_fault: CommitFault | None = None
        self.chunk_write_fault: Exception | None = None
        """Raised by the next ``chunks.replace``, e.g. to simulate a statement timeout."""
        self.statement_limits: list[float] = []
        self.transactions: dict[str, TransactionOutcome] = {}
        self._transaction_ids = itertools.count(1)

    def unit_of_work(self) -> "InMemoryUnitOfWork":
        return InMemoryUnitOfWork(self)

    def next_transaction_id(self) -> str:
        transaction_id = str(next(self._transaction_ids))
        self.transactions[transaction_id] = TransactionOutcome.IN_PROGRESS
        return transaction_id


_DELETED = object()


class _Changes:
    """Pending writes of one unit of work, per table; ``_DELETED`` marks a removed key."""

    def __init__(self) -> None:
        self.users: dict[UUID, User] = {}
        self.repositories: dict[UUID, Repository] = {}
        self.memberships: dict[tuple[UUID, UUID], Role | object] = {}
        self.documents: dict[UUID, Document] = {}
        self.outbox: dict[tuple[UUID, JobKind, int], OutboxJob | object] = {}
        self.chunks: dict[UUID, list[Chunk]] = {}
        self.contexts: dict[UUID, Context | object] = {}
        self.context_documents: dict[tuple[UUID, UUID], datetime | object] = {}
        self.context_passages: dict[tuple[UUID, UUID], datetime | object] = {}
        self.templates: dict[UUID, Template] = {}
        self.repository_templates: dict[tuple[UUID, UUID], bool] = {}
        self.extractions: dict[UUID, Extraction | object] = {}
        self.field_values: dict[UUID, tuple[UUID, list[FieldValue]] | object] = {}

    def clear(self) -> None:
        self.templates.clear()
        self.repository_templates.clear()
        self.extractions.clear()
        self.field_values.clear()
        self.contexts.clear()
        self.context_documents.clear()
        self.context_passages.clear()
        self.users.clear()
        self.repositories.clear()
        self.memberships.clear()
        self.documents.clear()
        self.outbox.clear()
        self.chunks.clear()


class _Tables:
    """Committed state overlaid with the pending writes of one unit of work."""

    def __init__(self, store: InMemoryStore, changes: _Changes) -> None:
        self._store = store
        self._changes = changes

    def users(self) -> dict[UUID, User]:
        with self._store.commit_lock:
            users = dict(self._store.users)
        users.update(self._changes.users)
        return users

    def repositories(self) -> dict[UUID, Repository]:
        with self._store.commit_lock:
            repositories = dict(self._store.repositories)
        repositories.update(self._changes.repositories)
        return repositories

    def memberships(self) -> dict[tuple[UUID, UUID], Role]:
        with self._store.commit_lock:
            memberships = dict(self._store.memberships)
        for key, role in self._changes.memberships.items():
            if isinstance(role, Role):
                memberships[key] = role
            else:
                memberships.pop(key, None)
        return memberships

    def documents(self) -> dict[UUID, Document]:
        with self._store.commit_lock:
            documents = dict(self._store.documents)
        documents.update(self._changes.documents)
        return documents

    def outbox(self) -> dict[tuple[UUID, JobKind, int], OutboxJob]:
        with self._store.commit_lock:
            outbox = dict(self._store.outbox)
        for key, job in self._changes.outbox.items():
            if isinstance(job, OutboxJob):
                outbox[key] = job
            else:
                outbox.pop(key, None)
        return outbox

    def contexts(self) -> dict[UUID, Context]:
        with self._store.commit_lock:
            contexts = dict(self._store.contexts)
        return _overlay(contexts, self._changes.contexts, Context)

    def context_documents(self) -> dict[tuple[UUID, UUID], datetime]:
        with self._store.commit_lock:
            rows = dict(self._store.context_documents)
        return _overlay(rows, self._changes.context_documents, datetime)

    def context_passages(self) -> dict[tuple[UUID, UUID], datetime]:
        with self._store.commit_lock:
            rows = dict(self._store.context_passages)
        return _overlay(rows, self._changes.context_passages, datetime)

    def all_chunks(self) -> dict[UUID, Chunk]:
        """Every chunk of every document by ID."""
        with self._store.commit_lock:
            per_document = dict(self._store.chunks)
        per_document.update(self._changes.chunks)
        return {chunk.id: chunk for chunks in per_document.values() for chunk in chunks}

    def templates(self) -> dict[UUID, Template]:
        with self._store.commit_lock:
            templates = dict(self._store.templates)
        templates.update(self._changes.templates)
        return templates

    def repository_templates(self) -> set[tuple[UUID, UUID]]:
        with self._store.commit_lock:
            rows = set(self._store.repository_templates)
        for key, enabled in self._changes.repository_templates.items():
            if enabled:
                rows.add(key)
            else:
                rows.discard(key)
        return rows

    def extractions(self) -> dict[UUID, Extraction]:
        with self._store.commit_lock:
            extractions = dict(self._store.extractions)
        return _overlay(extractions, self._changes.extractions, Extraction)

    def field_values(self) -> dict[UUID, tuple[UUID, list[FieldValue]]]:
        with self._store.commit_lock:
            values = dict(self._store.field_values)
        return _overlay(values, self._changes.field_values, tuple)

    def chunks(self, document_id: UUID) -> list[Chunk]:
        if document_id in self._changes.chunks:
            return list(self._changes.chunks[document_id])
        with self._store.commit_lock:
            return list(self._store.chunks.get(document_id, []))


class InMemoryUserRepository:
    def __init__(self, store: InMemoryStore, tables: _Tables, changes: _Changes) -> None:
        self._store = store
        self._tables = tables
        self._changes = changes
        self.holds_global_admin_lock = False

    def get(self, user_id: UUID) -> User | None:
        user = self._tables.users().get(user_id)
        return replace(user) if user else None

    def get_by_username(self, username: Username) -> User | None:
        for user in self._tables.users().values():
            if user.username == username:
                return replace(user)
        return None

    def list_page(self, *, offset: int, limit: int) -> list[User]:
        users = sorted(self._tables.users().values(), key=lambda u: u.username.normalized)
        return [replace(u) for u in users[offset : offset + limit]]

    def count(self) -> int:
        return len(self._tables.users())

    def get_usernames(self, user_ids: Collection[UUID]) -> dict[UUID, str]:
        users = self._tables.users()
        return {i: users[i].username.value for i in user_ids if i in users}

    def add(self, user: User) -> None:
        _ensure_username_free(user, self._tables.users())
        self._changes.users[user.id] = replace(user)

    def update(self, user: User) -> None:
        _ensure_username_free(user, self._tables.users())
        self._changes.users[user.id] = replace(user)

    def lock_global_admins(self) -> int:
        if not self.holds_global_admin_lock:
            self._store.global_admin_lock.acquire()
            self.holds_global_admin_lock = True
        return sum(1 for u in self._tables.users().values() if u.is_active_global_admin)


class InMemoryRepositoryCatalog:
    def __init__(self, store: InMemoryStore, tables: _Tables, changes: _Changes) -> None:
        self._store = store
        self._tables = tables
        self._changes = changes
        self.holds_lock = False

    def get(self, repository_id: UUID, *, for_update: bool = False) -> Repository | None:
        if for_update and not self.holds_lock:
            # One lock for all repositories: simpler than row locks, same effect for tests.
            self._store.repository_lock.acquire()
            self.holds_lock = True
        repository = self._tables.repositories().get(repository_id)
        return replace(repository) if repository else None

    def add(self, repository: Repository) -> None:
        _ensure_repository_name_free(repository, self._tables.repositories())
        self._changes.repositories[repository.id] = replace(repository)

    def update(self, repository: Repository) -> None:
        _ensure_repository_name_free(repository, self._tables.repositories())
        self._changes.repositories[repository.id] = replace(repository)

    def list_visible(
        self, user_id: UUID, *, all_active: bool, offset: int, limit: int
    ) -> list[tuple[Repository, Role | None]]:
        rows = self._visible(user_id, all_active=all_active)
        return rows[offset : offset + limit]

    def count_visible(self, user_id: UUID, *, all_active: bool) -> int:
        return len(self._visible(user_id, all_active=all_active))

    def accessible_ids(self, user_id: UUID, *, all_active: bool) -> list[UUID]:
        return [repository.id for repository, _ in self._visible(user_id, all_active=all_active)]

    def _visible(self, user_id: UUID, *, all_active: bool) -> list[tuple[Repository, Role | None]]:
        memberships = self._tables.memberships()
        rows: list[tuple[Repository, Role | None]] = []
        for repository in self._tables.repositories().values():
            role = memberships.get((repository.id, user_id))
            if repository.active and (all_active or role is not None):
                rows.append((replace(repository), role))
        rows.sort(key=lambda row: (row[0].name.normalized, str(row[0].id)))
        return rows


class InMemoryMembershipRepository:
    def __init__(self, tables: _Tables, changes: _Changes) -> None:
        self._tables = tables
        self._changes = changes

    def get_role(self, repository_id: UUID, user_id: UUID) -> Role | None:
        return self._tables.memberships().get((repository_id, user_id))

    def set_role(self, repository_id: UUID, user_id: UUID, role: Role) -> None:
        if repository_id not in self._tables.repositories():
            raise ValueError("unknown repository")
        if user_id not in self._tables.users():
            raise ValueError("unknown user")
        self._changes.memberships[(repository_id, user_id)] = role

    def remove(self, repository_id: UUID, user_id: UUID) -> None:
        self._changes.memberships[(repository_id, user_id)] = _DELETED

    def list_page(self, repository_id: UUID, *, offset: int, limit: int) -> list[Member]:
        return self._members(repository_id)[offset : offset + limit]

    def count(self, repository_id: UUID) -> int:
        return len(self._members(repository_id))

    def _members(self, repository_id: UUID) -> list[Member]:
        users = self._tables.users()
        members = [
            Member(
                user_id=user_id,
                username=users[user_id].username.value,
                user_active=users[user_id].active,
                role=role,
            )
            for (repo_id, user_id), role in self._tables.memberships().items()
            if repo_id == repository_id
        ]
        members.sort(key=lambda m: (m.username.lower(), str(m.user_id)))
        return members


class InMemoryDocumentRepository:
    def __init__(self, store: InMemoryStore, tables: _Tables, changes: _Changes) -> None:
        self._store = store
        self._tables = tables
        self._changes = changes
        self.held_locks: list[threading.Lock] = []
        self._locked: set[UUID] = set()

    def add(self, document: Document) -> None:
        if document.id in self._tables.documents():
            raise ValueError("duplicate document ID")
        if document.repository_id not in self._tables.repositories():
            raise ValueError("unknown repository")
        if document.uploader_id not in self._tables.users():
            raise ValueError("unknown uploader")
        self._changes.documents[document.id] = replace(document)

    def get(self, document_id: UUID, *, for_update: bool = False) -> Document | None:
        if for_update and document_id not in self._locked:
            with self._store.commit_lock:
                lock = self._store.document_locks.setdefault(document_id, threading.Lock())
            lock.acquire()
            self.held_locks.append(lock)
            self._locked.add(document_id)
        document = self._tables.documents().get(document_id)
        return replace(document) if document else None

    def update_processing(self, document: Document) -> None:
        current = self._tables.documents().get(document.id)
        if current is None:
            raise ValueError("unknown document")
        self._changes.documents[document.id] = replace(
            current,
            processing_status=document.processing_status,
            enqueue_generation=document.enqueue_generation,
            processing_attempt=document.processing_attempt,
            recovery_count=document.recovery_count,
            processing_started_at=document.processing_started_at,
            processing_step=document.processing_step,
            error_message=document.error_message,
        )

    def list_lease_expired(self, started_before: datetime, *, limit: int) -> list[UUID]:
        repositories = self._tables.repositories()
        expired = [
            d
            for d in self._tables.documents().values()
            if d.processing_status is ProcessingStatus.PROCESSING
            and d.processing_started_at is not None
            and d.processing_started_at <= started_before
            and d.active
            and repositories[d.repository_id].active
        ]
        expired.sort(key=lambda d: (d.processing_started_at, str(d.id)))
        return [d.id for d in expired[:limit]]

    def release_locks(self) -> None:
        for lock in self.held_locks:
            lock.release()
        self.held_locks.clear()
        self._locked.clear()

    def list_active(self, repository_id: UUID, *, offset: int, limit: int) -> list[Document]:
        return [replace(d) for d in self._active(repository_id)[offset : offset + limit]]

    def count_active(self, repository_id: UUID) -> int:
        return len(self._active(repository_id))

    def deactivate(self, document_id: UUID) -> bool:
        document = self._tables.documents().get(document_id)
        if document is None or not document.active:
            return False
        self._changes.documents[document_id] = replace(document, active=False)
        return True

    def _active(self, repository_id: UUID) -> list[Document]:
        documents = [
            d
            for d in self._tables.documents().values()
            if d.repository_id == repository_id and d.active
        ]
        documents.sort(key=lambda d: str(d.id))
        documents.sort(key=lambda d: d.uploaded_at, reverse=True)
        return documents


class InMemoryOutboxRepository:
    def __init__(self, store: InMemoryStore, tables: _Tables, changes: _Changes) -> None:
        self._store = store
        self._tables = tables
        self._changes = changes
        self.held: set[tuple[UUID, JobKind, int]] = set()

    def add(self, job: OutboxJob) -> None:
        key = job.key
        if key in self._tables.outbox():
            raise ValueError("duplicate outbox job")
        if job.document_id not in self._tables.documents():
            raise ValueError("unknown document")
        self._changes.outbox[key] = job

    def list_unpublished(self, *, limit: int) -> list[OutboxJob]:
        jobs = [j for j in self._tables.outbox().values() if j.published_at is None]
        jobs.sort(key=lambda j: (j.enqueue_generation, str(j.document_id), j.kind.value))
        return jobs[:limit]

    def claim_unpublished(self, *, limit: int) -> list[OutboxJob]:
        claimed: list[OutboxJob] = []
        candidates = self.list_unpublished(limit=len(self._tables.outbox()))
        with self._store.commit_lock:
            for job in candidates:
                key = job.key
                if len(claimed) == limit:
                    break
                if key in self._store.locked_outbox and key not in self.held:
                    continue  # SKIP LOCKED
                self._store.locked_outbox.add(key)
                self.held.add(key)
                claimed.append(job)
        return claimed

    def mark_published(self, job: ProcessingJob, published_at: datetime) -> None:
        key = OutboxJob(job.document_id, job.enqueue_generation, kind=job.kind).key
        current = self._tables.outbox().get(key)
        if current is not None:
            self._changes.outbox[key] = replace(current, published_at=published_at)

    def delete_published_before(self, cutoff: datetime, *, limit: int) -> int:
        deleted = 0
        with self._store.commit_lock:
            locked = set(self._store.locked_outbox)
        for key, job in sorted(self._tables.outbox().items(), key=lambda item: str(item[0])):
            if deleted == limit:
                break
            if job.published_at is None or job.published_at >= cutoff:
                continue
            if key in locked and key not in self.held:
                continue
            self._changes.outbox[key] = _DELETED
            deleted += 1
        return deleted

    def release_locks(self) -> None:
        with self._store.commit_lock:
            self._store.locked_outbox -= self.held
        self.held.clear()


class InMemoryChunkRepository:
    def __init__(self, store: InMemoryStore, tables: _Tables, changes: _Changes) -> None:
        self._store = store
        self._tables = tables
        self._changes = changes

    def replace(self, document_id: UUID, chunks: Sequence[Chunk]) -> None:
        fault = self._store.chunk_write_fault
        if fault is not None:
            self._store.chunk_write_fault = None
            raise fault
        if document_id not in self._tables.documents():
            raise ValueError("unknown document")
        if any(chunk.document_id != document_id for chunk in chunks):
            raise ValueError("every chunk must belong to the document")
        if len({chunk.seq for chunk in chunks}) != len(chunks):
            raise ValueError("duplicate chunk seq")
        if any(chunk.kind is not ChunkKind.TEXT for chunk in chunks):
            raise ValueError("only text chunks are replaced")
        fields = [c for c in self._tables.chunks(document_id) if c.kind is ChunkKind.FIELDS]
        self._changes.chunks[document_id] = sorted([*fields, *chunks], key=lambda c: c.seq)

    def can_refresh_passages(self, document_id: UUID, *, target_version: int = 2) -> bool:
        rows = [c for c in self._tables.chunks(document_id) if c.kind is ChunkKind.TEXT]
        saved = {chunk_id for _, chunk_id in self._tables.context_passages()}
        return bool(rows) and all(
            c.embedding_version < target_version and c.id not in saved for c in rows
        )

    def replace_fields(self, document_id: UUID, chunk: Chunk | None) -> None:
        if chunk is not None and (
            chunk.document_id != document_id or chunk.kind is not ChunkKind.FIELDS
        ):
            raise ValueError("the chunk must be the document's fields chunk")
        kept = [c for c in self._tables.chunks(document_id) if c.kind is ChunkKind.TEXT]
        self._changes.chunks[document_id] = [chunk, *kept] if chunk is not None else kept

    def delete_fields_of_template(self, template_id: UUID) -> None:
        for document_id, extraction in self._tables.extractions().items():
            if extraction.template_id == template_id:
                self.replace_fields(document_id, None)

    def list_for_document(self, document_id: UUID) -> list[Chunk]:
        return self._tables.chunks(document_id)

    def get(self, chunk_id: UUID) -> Chunk | None:
        return self._tables.all_chunks().get(chunk_id)


class InMemoryContextRepository:
    def __init__(self, store: InMemoryStore, tables: _Tables, changes: _Changes) -> None:
        self._store = store
        self._tables = tables
        self._changes = changes
        self.holds_lock = False

    def get(self, context_id: UUID, *, for_update: bool = False) -> Context | None:
        if for_update and not self.holds_lock:
            # One lock for all contexts, like the repository lock.
            self._store.context_lock.acquire()
            self.holds_lock = True
        return self._tables.contexts().get(context_id)

    def add(self, context: Context) -> None:
        if context.id in self._tables.contexts():
            raise ValueError("duplicate context ID")
        if context.owner_id not in self._tables.users():
            raise ValueError("unknown owner")
        self._changes.contexts[context.id] = context

    def update(self, context: Context) -> None:
        self._changes.contexts[context.id] = context

    def delete(self, context_id: UUID) -> None:
        self._changes.contexts[context_id] = _DELETED
        for key in self._tables.context_documents():
            if key[0] == context_id:
                self._changes.context_documents[key] = _DELETED
        for key in self._tables.context_passages():
            if key[0] == context_id:
                self._changes.context_passages[key] = _DELETED

    def list_for_owner(self, owner_id: UUID, *, offset: int, limit: int) -> list[Context]:
        return self._owned(owner_id)[offset : offset + limit]

    def count_for_owner(self, owner_id: UUID) -> int:
        return len(self._owned(owner_id))

    def count_documents(self, context_ids: Collection[UUID]) -> dict[UUID, int]:
        counts = dict.fromkeys(context_ids, 0)
        for context_id, _ in self._tables.context_documents():
            if context_id in counts:
                counts[context_id] += 1
        return counts

    def list_documents(self, context_id: UUID) -> list[SelectedDocument]:
        documents = self._tables.documents()
        repositories = self._tables.repositories()
        rows = sorted(
            (
                (added_at, document_id)
                for (selected_in, document_id), added_at in self._tables.context_documents().items()
                if selected_in == context_id
            ),
            key=lambda row: (row[0], str(row[1])),
        )
        return [
            SelectedDocument(
                document=replace(documents[document_id]),
                repository=replace(repositories[documents[document_id].repository_id]),
                added_at=added_at,
            )
            for added_at, document_id in rows
        ]

    def add_document(self, context_id: UUID, document_id: UUID, added_at: datetime) -> None:
        if context_id not in self._tables.contexts():
            raise ValueError("unknown context")
        if document_id not in self._tables.documents():
            raise ValueError("unknown document")
        if (context_id, document_id) not in self._tables.context_documents():
            self._changes.context_documents[(context_id, document_id)] = added_at

    def remove_document(self, context_id: UUID, document_id: UUID) -> None:
        if (context_id, document_id) in self._tables.context_documents():
            self._changes.context_documents[(context_id, document_id)] = _DELETED

    def count_passages(self, context_ids: Collection[UUID]) -> dict[UUID, int]:
        counts = dict.fromkeys(context_ids, 0)
        chunks = self._tables.all_chunks()
        for context_id, chunk_id in self._tables.context_passages():
            # A passage goes away with its chunk, like ON DELETE CASCADE.
            if context_id in counts and chunk_id in chunks:
                counts[context_id] += 1
        return counts

    def list_passages(self, context_id: UUID) -> list[SelectedPassage]:
        chunks = self._tables.all_chunks()
        documents = self._tables.documents()
        repositories = self._tables.repositories()
        rows = sorted(
            (
                (added_at, chunk_id)
                for (selected_in, chunk_id), added_at in self._tables.context_passages().items()
                if selected_in == context_id and chunk_id in chunks
            ),
            key=lambda row: (row[0], str(row[1])),
        )
        selected = []
        for added_at, chunk_id in rows:
            chunk = chunks[chunk_id]
            document = documents[chunk.document_id]
            selected.append(
                SelectedPassage(
                    chunk=chunk,
                    document=replace(document),
                    repository=replace(repositories[document.repository_id]),
                    added_at=added_at,
                )
            )
        return selected

    def add_passage(self, context_id: UUID, chunk_id: UUID, added_at: datetime) -> None:
        if context_id not in self._tables.contexts():
            raise ValueError("unknown context")
        if chunk_id not in self._tables.all_chunks():
            raise ValueError("unknown chunk")
        if (context_id, chunk_id) not in self._tables.context_passages():
            self._changes.context_passages[(context_id, chunk_id)] = added_at

    def remove_passage(self, context_id: UUID, chunk_id: UUID) -> None:
        if (context_id, chunk_id) in self._tables.context_passages():
            self._changes.context_passages[(context_id, chunk_id)] = _DELETED

    def release_lock(self) -> None:
        if self.holds_lock:
            self.holds_lock = False
            self._store.context_lock.release()

    def _owned(self, owner_id: UUID) -> list[Context]:
        owned = [c for c in self._tables.contexts().values() if c.owner_id == owner_id]
        # Most recently changed first, then by ID, like the PostgreSQL adapter.
        owned.sort(key=lambda c: str(c.id))
        owned.sort(key=lambda c: c.updated_at, reverse=True)
        return owned


class InMemoryTemplateRepository:
    def __init__(self, store: InMemoryStore, tables: _Tables, changes: _Changes) -> None:
        self._store = store
        self._tables = tables
        self._changes = changes
        self.held_locks: list[threading.Lock] = []
        self._locked: set[UUID] = set()

    def get(self, template_id: UUID, *, for_update: bool = False) -> Template | None:
        if for_update and template_id not in self._locked:
            with self._store.commit_lock:
                lock = self._store.template_locks.setdefault(template_id, threading.Lock())
            lock.acquire()
            self.held_locks.append(lock)
            self._locked.add(template_id)
        template = self._tables.templates().get(template_id)
        return replace(template) if template else None

    def get_many(self, template_ids: Collection[UUID]) -> dict[UUID, Template]:
        templates = self._tables.templates()
        return {i: replace(templates[i]) for i in template_ids if i in templates}

    def add(self, template: Template) -> None:
        templates = self._tables.templates()
        if template.id in templates:
            raise ValueError("duplicate template ID")
        _ensure_template_name_free(template, templates)
        self._changes.templates[template.id] = replace(template)

    def update(self, template: Template) -> None:
        _ensure_template_name_free(template, self._tables.templates())
        self._changes.templates[template.id] = replace(template)

    def list_global(self) -> list[Template]:
        return _sorted(t for t in self._tables.templates().values() if t.is_global and t.active)

    def list_available(self, repository_id: UUID) -> list[Template]:
        enabled = self.enabled_ids(repository_id)
        return _sorted(
            t
            for t in self._tables.templates().values()
            if t.active and (t.repository_id == repository_id or (t.is_global and t.id in enabled))
        )

    def enabled_ids(self, repository_id: UUID) -> set[UUID]:
        return {t for r, t in self._tables.repository_templates() if r == repository_id}

    def enable(self, repository_id: UUID, template_id: UUID) -> None:
        self._changes.repository_templates[(repository_id, template_id)] = True

    def disable(self, repository_id: UUID, template_id: UUID) -> None:
        self._changes.repository_templates[(repository_id, template_id)] = False

    def clear_default(self, template_id: UUID, *, repository_id: UUID | None = None) -> None:
        for repository in self._tables.repositories().values():
            if repository.default_template_id != template_id:
                continue
            if repository_id is not None and repository.id != repository_id:
                continue
            self._changes.repositories[repository.id] = replace(
                repository, default_template_id=None
            )

    def release_locks(self) -> None:
        for lock in self.held_locks:
            lock.release()
        self.held_locks.clear()
        self._locked.clear()


def _sorted(templates: Iterable[Template]) -> list[Template]:
    return [replace(t) for t in sorted(templates, key=lambda t: (t.name.lower(), str(t.id)))]


def _ensure_template_name_free(template: Template, templates: dict[UUID, Template]) -> None:
    if not template.active:
        return
    if any(
        t.active
        and t.id != template.id
        and t.repository_id == template.repository_id
        and t.name.lower() == template.name.lower()
        for t in templates.values()
    ):
        raise TemplateNameTaken()


class InMemoryExtractionRepository:
    def __init__(self, store: InMemoryStore, tables: _Tables, changes: _Changes) -> None:
        self._store = store
        self._tables = tables
        self._changes = changes
        self.held_locks: list[threading.Lock] = []
        self._locked: set[UUID] = set()

    def get(self, document_id: UUID, *, for_update: bool = False) -> Extraction | None:
        if for_update and document_id not in self._locked:
            with self._store.commit_lock:
                lock = self._store.extraction_locks.setdefault(document_id, threading.Lock())
            lock.acquire()
            self.held_locks.append(lock)
            self._locked.add(document_id)
        extraction = self._tables.extractions().get(document_id)
        return replace(extraction) if extraction else None

    def save(self, extraction: Extraction) -> None:
        if extraction.document_id not in self._tables.documents():
            raise ValueError("unknown document")
        if extraction.template_id not in self._tables.templates():
            raise ValueError("unknown template")
        self._changes.extractions[extraction.document_id] = replace(extraction)

    def delete(self, document_id: UUID) -> None:
        self._changes.extractions[document_id] = _DELETED
        self._changes.field_values[document_id] = _DELETED

    def list_lease_expired(self, started_before: datetime, *, limit: int) -> list[UUID]:
        expired = [
            e
            for e in self._tables.extractions().values()
            if e.status is ExtractionStatus.EXTRACTING
            and e.started_at is not None
            and e.started_at <= started_before
        ]
        expired.sort(key=lambda e: (e.started_at or started_before, str(e.document_id)))
        return [e.document_id for e in expired[:limit]]

    def values(self, document_id: UUID) -> list[FieldValue]:
        row = self._tables.field_values().get(document_id)
        return sorted(row[1], key=lambda v: v.key) if row else []

    def replace_values(
        self, document_id: UUID, template_id: UUID, values: Sequence[FieldValue]
    ) -> None:
        if len({v.key for v in values}) != len(values):
            raise ValueError("duplicate field key")
        self._changes.field_values[document_id] = (template_id, list(values))

    def delete_values_of_fields(self, template_id: UUID, keys: Collection[str]) -> None:
        for document_id, (row_template, values) in self._tables.field_values().items():
            if row_template == template_id:
                kept = [v for v in values if v.key not in keys]
                self._changes.field_values[document_id] = (template_id, kept)

    def release_locks(self) -> None:
        for lock in self.held_locks:
            lock.release()
        self.held_locks.clear()
        self._locked.clear()


def _overlay[K, V](
    committed: dict[K, V], changes: dict[K, V | object], kind: type[V]
) -> dict[K, V]:
    """Committed rows with pending writes applied; a value that is not a ``kind`` deletes."""
    for key, value in changes.items():
        if isinstance(value, kind):
            committed[key] = value
        else:
            committed.pop(key, None)
    return committed


def _ensure_username_free(user: User, users: dict[UUID, User]) -> None:
    if any(u.username == user.username and u.id != user.id for u in users.values()):
        raise UsernameTaken()


def _ensure_repository_name_free(
    repository: Repository, repositories: dict[UUID, Repository]
) -> None:
    if not repository.active:
        return
    if any(
        r.active and r.name == repository.name and r.id != repository.id
        for r in repositories.values()
    ):
        raise RepositoryNameTaken()


class InMemoryUnitOfWork:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store
        self._changes = _Changes()
        tables = _Tables(store, self._changes)
        self._users = InMemoryUserRepository(store, tables, self._changes)
        self._repositories = InMemoryRepositoryCatalog(store, tables, self._changes)
        self._memberships = InMemoryMembershipRepository(tables, self._changes)
        self._documents = InMemoryDocumentRepository(store, tables, self._changes)
        self._outbox = InMemoryOutboxRepository(store, tables, self._changes)
        self._chunks = InMemoryChunkRepository(store, tables, self._changes)
        self._contexts = InMemoryContextRepository(store, tables, self._changes)
        self._templates = InMemoryTemplateRepository(store, tables, self._changes)
        self._extractions = InMemoryExtractionRepository(store, tables, self._changes)
        self._transaction_id: str | None = None

    @property
    def users(self) -> InMemoryUserRepository:
        return self._users

    @property
    def repositories(self) -> InMemoryRepositoryCatalog:
        return self._repositories

    @property
    def memberships(self) -> InMemoryMembershipRepository:
        return self._memberships

    @property
    def documents(self) -> InMemoryDocumentRepository:
        return self._documents

    @property
    def outbox(self) -> InMemoryOutboxRepository:
        return self._outbox

    @property
    def chunks(self) -> InMemoryChunkRepository:
        return self._chunks

    @property
    def contexts(self) -> InMemoryContextRepository:
        return self._contexts

    @property
    def templates(self) -> InMemoryTemplateRepository:
        return self._templates

    @property
    def extractions(self) -> InMemoryExtractionRepository:
        return self._extractions

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._end(TransactionOutcome.ABORTED)

    def transaction_id(self) -> str:
        if self._transaction_id is None:
            self._transaction_id = self._store.next_transaction_id()
        return self._transaction_id

    def limit_statements(self, seconds: float) -> None:
        self._store.statement_limits.append(seconds)

    def commit(self) -> None:
        fault = self._store.commit_fault if self._transaction_id is not None else None
        if fault is not None:
            self._store.commit_fault = None
        if fault is CommitFault.REJECTED:
            self._end(TransactionOutcome.ABORTED)
            raise CommitRejected("The database rejected the commit.")
        if fault in (CommitFault.LOST_ABORTED, CommitFault.LOST_IN_PROGRESS):
            assert self._transaction_id is not None  # noqa: S101  # fault needs an ID
            transaction_id = self._transaction_id
            if fault is CommitFault.LOST_IN_PROGRESS:
                self._transaction_id = None  # stays in progress
            self._end(TransactionOutcome.ABORTED)
            raise CommitOutcomeUnknown(transaction_id)
        self._apply()
        committed_id = self._transaction_id
        self._end(TransactionOutcome.COMMITTED)
        if fault is CommitFault.LOST_AFTER_COMMIT:
            assert committed_id is not None  # noqa: S101  # fault needs an ID
            raise CommitOutcomeUnknown(committed_id)

    def _apply(self) -> None:
        changes = self._changes
        with self._store.commit_lock:
            users = dict(self._store.users)
            for user in changes.users.values():
                _ensure_username_free(user, users)
                users[user.id] = user
            repositories = dict(self._store.repositories)
            for repository in changes.repositories.values():
                _ensure_repository_name_free(repository, repositories)
                repositories[repository.id] = repository
            memberships = dict(self._store.memberships)
            for key, role in changes.memberships.items():
                if isinstance(role, Role):
                    memberships[key] = role
                else:
                    memberships.pop(key, None)
            self._store.users = users
            self._store.repositories = repositories
            self._store.memberships = memberships
            self._store.documents = {**self._store.documents, **changes.documents}
            outbox = dict(self._store.outbox)
            for job_key, job in changes.outbox.items():
                if isinstance(job, OutboxJob):
                    outbox[job_key] = job
                else:
                    outbox.pop(job_key, None)
            self._store.outbox = outbox
            self._store.chunks = {**self._store.chunks, **changes.chunks}
            self._store.contexts = _overlay(dict(self._store.contexts), changes.contexts, Context)
            self._store.context_documents = _overlay(
                dict(self._store.context_documents), changes.context_documents, datetime
            )
            self._store.context_passages = _overlay(
                dict(self._store.context_passages), changes.context_passages, datetime
            )
            templates = dict(self._store.templates)
            for template in changes.templates.values():
                _ensure_template_name_free(template, templates)
                templates[template.id] = template
            self._store.templates = templates
            enabled = set(self._store.repository_templates)
            for key, on in changes.repository_templates.items():
                if on:
                    enabled.add(key)
                else:
                    enabled.discard(key)
            self._store.repository_templates = enabled
            self._store.extractions = _overlay(
                dict(self._store.extractions), changes.extractions, Extraction
            )
            self._store.field_values = _overlay(
                dict(self._store.field_values), changes.field_values, tuple
            )

    def _end(self, outcome: TransactionOutcome) -> None:
        """Discard pending writes, record the outcome and release the locks."""
        self._changes.clear()
        if self._transaction_id is not None:
            self._store.transactions[self._transaction_id] = outcome
            self._transaction_id = None
        if self._users.holds_global_admin_lock:
            self._users.holds_global_admin_lock = False
            self._store.global_admin_lock.release()
        if self._repositories.holds_lock:
            self._repositories.holds_lock = False
            self._store.repository_lock.release()
        self._documents.release_locks()
        self._outbox.release_locks()
        self._contexts.release_lock()
        self._templates.release_locks()
        self._extractions.release_locks()


class InMemoryTransactionStatus:
    """Reports the outcomes recorded by the in-memory store; ``fail`` simulates a failed check."""

    def __init__(self, store: InMemoryStore) -> None:
        self._store = store
        self.fail = False

    def outcome(self, transaction_id: str) -> TransactionOutcome:
        if self.fail:
            return TransactionOutcome.UNKNOWN
        return self._store.transactions.get(transaction_id, TransactionOutcome.UNKNOWN)
