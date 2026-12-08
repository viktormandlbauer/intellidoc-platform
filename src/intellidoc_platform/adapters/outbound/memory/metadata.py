"""In-memory metadata store for unit tests; behaves like the PostgreSQL adapter (read committed).

Each unit of work collects its writes and applies them to the shared committed state on
``commit``. ``commit_fault`` simulates a commit that fails in one of the ways ADR-0012 handles.
"""

import itertools
import threading
from collections.abc import Collection, Sequence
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
from intellidoc_platform.domain.contexts import Context, SelectedDocument
from intellidoc_platform.domain.documents import (
    Chunk,
    Document,
    OutboxJob,
    ProcessingJob,
    ProcessingStatus,
)
from intellidoc_platform.domain.errors import RepositoryNameTaken, UsernameTaken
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
        self.outbox: dict[tuple[UUID, int], OutboxJob] = {}
        self.chunks: dict[UUID, list[Chunk]] = {}
        self.contexts: dict[UUID, Context] = {}
        self.context_documents: dict[tuple[UUID, UUID], datetime] = {}
        self.commit_lock = threading.Lock()
        self.context_lock = threading.Lock()
        self.global_admin_lock = threading.Lock()
        self.repository_lock = threading.Lock()
        self.document_locks: dict[UUID, threading.Lock] = {}
        self.locked_outbox: set[tuple[UUID, int]] = set()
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
        self.outbox: dict[tuple[UUID, int], OutboxJob | object] = {}
        self.chunks: dict[UUID, list[Chunk]] = {}
        self.contexts: dict[UUID, Context | object] = {}
        self.context_documents: dict[tuple[UUID, UUID], datetime | object] = {}

    def clear(self) -> None:
        self.contexts.clear()
        self.context_documents.clear()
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

    def outbox(self) -> dict[tuple[UUID, int], OutboxJob]:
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
        self.held: set[tuple[UUID, int]] = set()

    def add(self, job: OutboxJob) -> None:
        key = (job.document_id, job.enqueue_generation)
        if key in self._tables.outbox():
            raise ValueError("duplicate outbox job")
        if job.document_id not in self._tables.documents():
            raise ValueError("unknown document")
        self._changes.outbox[key] = job

    def list_unpublished(self, *, limit: int) -> list[OutboxJob]:
        jobs = [j for j in self._tables.outbox().values() if j.published_at is None]
        jobs.sort(key=lambda j: (j.enqueue_generation, str(j.document_id)))
        return jobs[:limit]

    def claim_unpublished(self, *, limit: int) -> list[OutboxJob]:
        claimed: list[OutboxJob] = []
        candidates = self.list_unpublished(limit=len(self._tables.outbox()))
        with self._store.commit_lock:
            for job in candidates:
                key = (job.document_id, job.enqueue_generation)
                if len(claimed) == limit:
                    break
                if key in self._store.locked_outbox and key not in self.held:
                    continue  # SKIP LOCKED
                self._store.locked_outbox.add(key)
                self.held.add(key)
                claimed.append(job)
        return claimed

    def mark_published(self, job: ProcessingJob, published_at: datetime) -> None:
        key = (job.document_id, job.enqueue_generation)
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
        self._changes.chunks[document_id] = sorted(chunks, key=lambda c: c.seq)

    def list_for_document(self, document_id: UUID) -> list[Chunk]:
        return self._tables.chunks(document_id)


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


class InMemoryTransactionStatus:
    """Reports the outcomes recorded by the in-memory store; ``fail`` simulates a failed check."""

    def __init__(self, store: InMemoryStore) -> None:
        self._store = store
        self.fail = False

    def outcome(self, transaction_id: str) -> TransactionOutcome:
        if self.fail:
            return TransactionOutcome.UNKNOWN
        return self._store.transactions.get(transaction_id, TransactionOutcome.UNKNOWN)
