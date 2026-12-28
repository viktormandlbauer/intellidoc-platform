"""Repositories, memberships, documents, the outbox and contexts in PostgreSQL, via SQLAlchemy
Core."""

import logging
from array import array
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

from psycopg.errors import QueryCanceled
from sqlalchemy import (
    Connection,
    Engine,
    Insert,
    Row,
    Select,
    Update,
    bindparam,
    cast,
    delete,
    func,
    insert,
    select,
    text,
    true,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError

from intellidoc_platform.adapters.outbound.postgres.tables import (
    REPOSITORY_NAME_UNIQUE_INDEX,
    chunks,
    context_documents,
    context_passages,
    contexts,
    document_extractions,
    documents,
    outbox_jobs,
    repositories,
    repository_memberships,
    users,
)
from intellidoc_platform.application.ports import StatementTimedOut, TransactionOutcome
from intellidoc_platform.domain.contexts import Context, SelectedDocument, SelectedPassage
from intellidoc_platform.domain.documents import (
    Chunk,
    ChunkKind,
    Document,
    JobKind,
    OutboxJob,
    ProcessingJob,
    ProcessingStatus,
    TextSearchConfig,
)
from intellidoc_platform.domain.errors import RepositoryNameTaken
from intellidoc_platform.domain.repositories import Member, Repository, RepositoryName, Role

logger = logging.getLogger(__name__)


def _utc(value: datetime | None) -> datetime | None:
    return value.astimezone(UTC) if value is not None else None


@contextmanager
def _statement_limit() -> Iterator[None]:
    """Translate a statement cancelled by ``statement_timeout`` into ``StatementTimedOut``."""
    try:
        yield
    except OperationalError as error:
        if isinstance(error.orig, QueryCanceled):
            raise StatementTimedOut() from None
        raise


class PostgresRepositoryCatalog:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def get(self, repository_id: UUID, *, for_update: bool = False) -> Repository | None:
        query = select(repositories).where(repositories.c.id == repository_id)
        if for_update:
            query = query.with_for_update()
        row = self._connection.execute(query).one_or_none()
        return _to_repository(row) if row else None

    def add(self, repository: Repository) -> None:
        self._write(insert(repositories).values(id=repository.id, **_repository_values(repository)))

    def update(self, repository: Repository) -> None:
        self._write(
            update(repositories)
            .where(repositories.c.id == repository.id)
            .values(**_repository_values(repository))
        )

    def list_visible(
        self, user_id: UUID, *, all_active: bool, offset: int, limit: int
    ) -> list[tuple[Repository, Role | None]]:
        query = (
            self._visible(user_id, all_active=all_active)
            .order_by(func.lower(repositories.c.name), repositories.c.id)
            .offset(offset)
            .limit(limit)
        )
        return [
            (_to_repository(row), Role(row.role) if row.role else None)
            for row in self._connection.execute(query)
        ]

    def count_visible(self, user_id: UUID, *, all_active: bool) -> int:
        query = select(func.count()).select_from(
            self._visible(user_id, all_active=all_active).subquery()
        )
        return self._connection.execute(query).scalar_one()

    def accessible_ids(self, user_id: UUID, *, all_active: bool) -> list[UUID]:
        query = self._visible(user_id, all_active=all_active).with_only_columns(repositories.c.id)
        return list(self._connection.execute(query).scalars())

    @staticmethod
    def _visible(user_id: UUID, *, all_active: bool) -> Select[UUID, str, bool, UUID | None, str]:
        membership = repository_memberships
        query = select(
            repositories.c.id,
            repositories.c.name,
            repositories.c.active,
            repositories.c.default_template_id,
            membership.c.role,
        ).select_from(
            repositories.outerjoin(
                membership,
                (membership.c.repository_id == repositories.c.id)
                & (membership.c.user_id == user_id),
            )
        )
        query = query.where(repositories.c.active)
        if not all_active:
            query = query.where(membership.c.role.is_not(None))
        return query

    def _write(self, statement: Insert | Update) -> None:
        try:
            # A savepoint keeps the transaction usable after a unique violation.
            with self._connection.begin_nested():
                self._connection.execute(statement)
        except IntegrityError as error:
            if REPOSITORY_NAME_UNIQUE_INDEX in str(error.orig):
                raise RepositoryNameTaken() from None
            raise


def _repository_values(repository: Repository) -> dict[str, object]:
    return {
        "name": repository.name.value,
        "active": repository.active,
        "default_template_id": repository.default_template_id,
    }


def _to_repository(row: Row[*tuple[object, ...]]) -> Repository:
    return Repository(
        id=row.id,
        name=RepositoryName(row.name),
        active=row.active,
        default_template_id=row.default_template_id,
    )


class PostgresMembershipRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def get_role(self, repository_id: UUID, user_id: UUID) -> Role | None:
        query = select(repository_memberships.c.role).where(
            repository_memberships.c.repository_id == repository_id,
            repository_memberships.c.user_id == user_id,
        )
        role = self._connection.execute(query).scalar_one_or_none()
        return Role(role) if role else None

    def set_role(self, repository_id: UUID, user_id: UUID, role: Role) -> None:
        statement = pg_insert(repository_memberships).values(
            repository_id=repository_id, user_id=user_id, role=role.value
        )
        statement = statement.on_conflict_do_update(
            index_elements=[
                repository_memberships.c.repository_id,
                repository_memberships.c.user_id,
            ],
            set_={"role": statement.excluded.role},
        )
        self._connection.execute(statement)

    def remove(self, repository_id: UUID, user_id: UUID) -> None:
        self._connection.execute(
            delete(repository_memberships).where(
                repository_memberships.c.repository_id == repository_id,
                repository_memberships.c.user_id == user_id,
            )
        )

    def list_page(self, repository_id: UUID, *, offset: int, limit: int) -> list[Member]:
        query = (
            select(users.c.id, users.c.username, users.c.active, repository_memberships.c.role)
            .select_from(
                repository_memberships.join(users, users.c.id == repository_memberships.c.user_id)
            )
            .where(repository_memberships.c.repository_id == repository_id)
            .order_by(func.lower(users.c.username), users.c.id)
            .offset(offset)
            .limit(limit)
        )
        return [
            Member(
                user_id=row.id, username=row.username, user_active=row.active, role=Role(row.role)
            )
            for row in self._connection.execute(query)
        ]

    def count(self, repository_id: UUID) -> int:
        query = (
            select(func.count())
            .select_from(repository_memberships)
            .where(repository_memberships.c.repository_id == repository_id)
        )
        return self._connection.execute(query).scalar_one()


_DOCUMENT_COLUMNS = tuple(documents.c)


class PostgresDocumentRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def add(self, document: Document) -> None:
        self._connection.execute(insert(documents).values(**_document_values(document)))

    def get(self, document_id: UUID, *, for_update: bool = False) -> Document | None:
        query = select(*_DOCUMENT_COLUMNS).where(documents.c.id == document_id)
        if for_update:
            query = query.with_for_update()
        with _statement_limit():
            row = self._connection.execute(query).one_or_none()
        return _to_document(row) if row else None

    def update_processing(self, document: Document) -> None:
        values = _document_values(document)
        statement = (
            update(documents)
            .where(documents.c.id == document.id)
            .values({name: values[name] for name in _PROCESSING_FIELDS})
        )
        self._connection.execute(statement)

    def list_lease_expired(self, started_before: datetime, *, limit: int) -> list[UUID]:
        query = (
            select(documents.c.id)
            .select_from(
                documents.join(repositories, repositories.c.id == documents.c.repository_id)
            )
            .where(
                documents.c.processing_status == ProcessingStatus.PROCESSING.value,
                documents.c.processing_started_at <= started_before,
                documents.c.active,
                repositories.c.active,
            )
            .order_by(documents.c.processing_started_at, documents.c.id)
            .limit(limit)
        )
        return list(self._connection.execute(query).scalars())

    def list_active(self, repository_id: UUID, *, offset: int, limit: int) -> list[Document]:
        query = (
            select(*_DOCUMENT_COLUMNS)
            .where(documents.c.repository_id == repository_id, documents.c.active)
            .order_by(documents.c.uploaded_at.desc(), documents.c.id)
            .offset(offset)
            .limit(limit)
        )
        return [_to_document(row) for row in self._connection.execute(query)]

    def count_active(self, repository_id: UUID) -> int:
        query = (
            select(func.count())
            .select_from(documents)
            .where(documents.c.repository_id == repository_id, documents.c.active)
        )
        return self._connection.execute(query).scalar_one()

    def deactivate(self, document_id: UUID) -> bool:
        # Waits for the row lock of a running indexing transaction (diagrams/sequence.md §10).
        statement = (
            update(documents)
            .where(documents.c.id == document_id, documents.c.active == true())
            .values(active=False)
        )
        return self._connection.execute(statement).rowcount == 1


_PROCESSING_FIELDS = (
    "processing_status",
    "enqueue_generation",
    "processing_attempt",
    "recovery_count",
    "processing_started_at",
    "processing_step",
    "error_message",
)


def _document_values(document: Document) -> dict[str, object]:
    return {
        "id": document.id,
        "repository_id": document.repository_id,
        "uploader_id": document.uploader_id,
        "name": document.name,
        "size_bytes": document.size_bytes,
        "sha256": document.sha256,
        "uploaded_at": document.uploaded_at,
        "active": document.active,
        "processing_status": document.processing_status.value,
        "enqueue_generation": document.enqueue_generation,
        "processing_attempt": document.processing_attempt,
        "recovery_count": document.recovery_count,
        "processing_started_at": document.processing_started_at,
        "processing_step": document.processing_step,
        "error_message": document.error_message,
    }


def _to_document(row: Row[*tuple[object, ...]]) -> Document:
    uploaded_at = _utc(row.uploaded_at)
    assert uploaded_at is not None  # noqa: S101  # NOT NULL column
    return Document(
        id=row.id,
        repository_id=row.repository_id,
        uploader_id=row.uploader_id,
        name=row.name,
        size_bytes=row.size_bytes,
        sha256=row.sha256,
        uploaded_at=uploaded_at,
        active=row.active,
        processing_status=ProcessingStatus(row.processing_status),
        enqueue_generation=row.enqueue_generation,
        processing_attempt=row.processing_attempt,
        recovery_count=row.recovery_count,
        processing_started_at=_utc(row.processing_started_at),
        processing_step=row.processing_step,
        error_message=row.error_message,
    )


class PostgresContextRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def get(self, context_id: UUID, *, for_update: bool = False) -> Context | None:
        query = select(contexts).where(contexts.c.id == context_id)
        if for_update:
            query = query.with_for_update()
        row = self._connection.execute(query).one_or_none()
        return _to_context(row) if row else None

    def add(self, context: Context) -> None:
        self._connection.execute(insert(contexts).values(**_context_values(context)))

    def update(self, context: Context) -> None:
        values = _context_values(context)
        self._connection.execute(
            update(contexts)
            .where(contexts.c.id == context.id)
            .values(name=values["name"], updated_at=values["updated_at"])
        )

    def delete(self, context_id: UUID) -> None:
        self._connection.execute(
            delete(context_documents).where(context_documents.c.context_id == context_id)
        )
        self._connection.execute(
            delete(context_passages).where(context_passages.c.context_id == context_id)
        )
        self._connection.execute(delete(contexts).where(contexts.c.id == context_id))

    def list_for_owner(self, owner_id: UUID, *, offset: int, limit: int) -> list[Context]:
        query = (
            select(contexts)
            .where(contexts.c.owner_id == owner_id)
            .order_by(contexts.c.updated_at.desc(), contexts.c.id)
            .offset(offset)
            .limit(limit)
        )
        return [_to_context(row) for row in self._connection.execute(query)]

    def count_for_owner(self, owner_id: UUID) -> int:
        query = select(func.count()).select_from(contexts).where(contexts.c.owner_id == owner_id)
        return self._connection.execute(query).scalar_one()

    def count_documents(self, context_ids: Collection[UUID]) -> dict[UUID, int]:
        counts = dict.fromkeys(context_ids, 0)
        if not counts:
            return counts
        query = (
            select(context_documents.c.context_id, func.count())
            .where(context_documents.c.context_id.in_(list(counts)))
            .group_by(context_documents.c.context_id)
        )
        for context_id, count in self._connection.execute(query):
            counts[context_id] = count
        return counts

    def list_documents(self, context_id: UUID) -> list[SelectedDocument]:
        query = (
            select(
                *_DOCUMENT_COLUMNS,
                repositories.c.name.label("repository_name"),
                repositories.c.active.label("repository_active"),
                context_documents.c.added_at,
            )
            .select_from(
                context_documents.join(
                    documents, documents.c.id == context_documents.c.document_id
                ).join(repositories, repositories.c.id == documents.c.repository_id)
            )
            .where(context_documents.c.context_id == context_id)
            .order_by(context_documents.c.added_at, context_documents.c.document_id)
        )
        selected = []
        for row in self._connection.execute(query):
            added_at = _utc(row.added_at)
            assert added_at is not None  # noqa: S101  # NOT NULL column
            selected.append(
                SelectedDocument(
                    document=_to_document(row),
                    repository=Repository(
                        id=row.repository_id,
                        name=RepositoryName(row.repository_name),
                        active=row.repository_active,
                    ),
                    added_at=added_at,
                )
            )
        return selected

    def add_document(self, context_id: UUID, document_id: UUID, added_at: datetime) -> None:
        statement = (
            pg_insert(context_documents)
            .values(context_id=context_id, document_id=document_id, added_at=added_at)
            .on_conflict_do_nothing(index_elements=["context_id", "document_id"])
        )
        self._connection.execute(statement)

    def remove_document(self, context_id: UUID, document_id: UUID) -> None:
        self._connection.execute(
            delete(context_documents).where(
                context_documents.c.context_id == context_id,
                context_documents.c.document_id == document_id,
            )
        )

    def count_passages(self, context_ids: Collection[UUID]) -> dict[UUID, int]:
        counts = dict.fromkeys(context_ids, 0)
        if not counts:
            return counts
        query = (
            select(context_passages.c.context_id, func.count())
            .where(context_passages.c.context_id.in_(list(counts)))
            .group_by(context_passages.c.context_id)
        )
        for context_id, count in self._connection.execute(query):
            counts[context_id] = count
        return counts

    def list_passages(self, context_id: UUID) -> list[SelectedPassage]:
        # Without the embedding: a selected passage is shown and filtered by, never compared.
        selected_rows = self._connection.execute(
            select(
                *(c for c in _CHUNK_COLUMNS if c.name not in ("embedding", "embedding_model")),
                context_passages.c.added_at,
            )
            .select_from(context_passages.join(chunks, chunks.c.id == context_passages.c.chunk_id))
            .where(context_passages.c.context_id == context_id)
            .order_by(context_passages.c.added_at, context_passages.c.chunk_id)
        ).all()
        if not selected_rows:
            return []
        owners = {
            row.id: row
            for row in self._connection.execute(
                select(
                    *_DOCUMENT_COLUMNS,
                    repositories.c.name.label("repository_name"),
                    repositories.c.active.label("repository_active"),
                )
                .select_from(
                    documents.join(repositories, repositories.c.id == documents.c.repository_id)
                )
                .where(documents.c.id.in_({row.document_id for row in selected_rows}))
            )
        }
        selected = []
        for row in selected_rows:
            added_at = _utc(row.added_at)
            assert added_at is not None  # noqa: S101  # NOT NULL column
            owner = owners[row.document_id]
            selected.append(
                SelectedPassage(
                    chunk=Chunk(
                        id=row.id,
                        document_id=row.document_id,
                        seq=row.seq,
                        page=row.page,
                        text=row.text,
                        headings=tuple(row.headings),
                        boxes=tuple(tuple(b) for b in row.boxes),
                        content_type=row.content_type,
                        context_text=row.context_text,
                        embedding_version=row.embedding_version,
                        text_search_config=TextSearchConfig(row.text_search_config),
                        kind=ChunkKind(row.kind),
                    ),
                    document=_to_document(owner),
                    repository=Repository(
                        id=owner.repository_id,
                        name=RepositoryName(owner.repository_name),
                        active=owner.repository_active,
                    ),
                    added_at=added_at,
                )
            )
        return selected

    def add_passage(self, context_id: UUID, chunk_id: UUID, added_at: datetime) -> None:
        statement = (
            pg_insert(context_passages)
            .values(context_id=context_id, chunk_id=chunk_id, added_at=added_at)
            .on_conflict_do_nothing(index_elements=["context_id", "chunk_id"])
        )
        self._connection.execute(statement)

    def remove_passage(self, context_id: UUID, chunk_id: UUID) -> None:
        self._connection.execute(
            delete(context_passages).where(
                context_passages.c.context_id == context_id,
                context_passages.c.chunk_id == chunk_id,
            )
        )


def _context_values(context: Context) -> dict[str, object]:
    return {
        "id": context.id,
        "owner_id": context.owner_id,
        "name": context.name,
        "created_at": context.created_at,
        "updated_at": context.updated_at,
    }


def _to_context(row: Row[*tuple[object, ...]]) -> Context:
    created_at, updated_at = _utc(row.created_at), _utc(row.updated_at)
    assert created_at is not None  # noqa: S101  # NOT NULL column
    assert updated_at is not None  # noqa: S101  # NOT NULL column
    return Context(
        id=row.id,
        owner_id=row.owner_id,
        name=row.name,
        created_at=created_at,
        updated_at=updated_at,
    )


class PostgresOutboxRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def add(self, job: OutboxJob) -> None:
        self._connection.execute(
            insert(outbox_jobs).values(
                document_id=job.document_id,
                kind=job.kind.value,
                enqueue_generation=job.enqueue_generation,
                published_at=job.published_at,
            )
        )

    def list_unpublished(self, *, limit: int) -> list[OutboxJob]:
        return self._unpublished(limit=limit, lock=False)

    def claim_unpublished(self, *, limit: int) -> list[OutboxJob]:
        return self._unpublished(limit=limit, lock=True)

    def _unpublished(self, *, limit: int, lock: bool) -> list[OutboxJob]:
        query = (
            select(outbox_jobs)
            .where(outbox_jobs.c.published_at.is_(None))
            .order_by(
                outbox_jobs.c.enqueue_generation, outbox_jobs.c.document_id, outbox_jobs.c.kind
            )
            .limit(limit)
        )
        if lock:
            query = query.with_for_update(skip_locked=True)
        return [
            OutboxJob(
                document_id=row.document_id,
                enqueue_generation=row.enqueue_generation,
                published_at=_utc(row.published_at),
                kind=JobKind(row.kind),
            )
            for row in self._connection.execute(query)
        ]

    def mark_published(self, job: ProcessingJob, published_at: datetime) -> None:
        self._connection.execute(
            update(outbox_jobs)
            .where(
                outbox_jobs.c.document_id == job.document_id,
                outbox_jobs.c.kind == job.kind.value,
                outbox_jobs.c.enqueue_generation == job.enqueue_generation,
            )
            .values(published_at=published_at)
        )

    def delete_published_before(self, cutoff: datetime, *, limit: int) -> int:
        key = tuple_(
            outbox_jobs.c.document_id, outbox_jobs.c.kind, outbox_jobs.c.enqueue_generation
        )
        batch = (
            select(outbox_jobs.c.document_id, outbox_jobs.c.kind, outbox_jobs.c.enqueue_generation)
            .where(outbox_jobs.c.published_at < cutoff)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = self._connection.execute(delete(outbox_jobs).where(key.in_(batch)))
        return result.rowcount


class PostgresChunkRepository:
    """Chunks with their text-search vectors and embeddings (ADR-0009)."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def replace(self, document_id: UUID, new_chunks: Sequence[Chunk]) -> None:
        if any(chunk.document_id != document_id for chunk in new_chunks):
            raise ValueError("every chunk must belong to the document")
        if any(chunk.kind is not ChunkKind.TEXT for chunk in new_chunks):
            raise ValueError("only text chunks are replaced")
        with _statement_limit():
            self._connection.execute(
                delete(chunks).where(
                    chunks.c.document_id == document_id, chunks.c.kind == ChunkKind.TEXT.value
                )
            )
            self._insert(new_chunks)

    def can_refresh_passages(self, document_id: UUID, *, target_version: int = 2) -> bool:
        # Lock first so that a concurrent context reference cannot slip in between
        # the reference check and replacement (foreign key key-share lock).
        rows = self._connection.execute(
            select(chunks.c.id, chunks.c.embedding_version)
            .where(chunks.c.document_id == document_id, chunks.c.kind == "text")
            .with_for_update()
        ).all()
        if not rows or any(row.embedding_version >= target_version for row in rows):
            return False
        saved = (
            select(context_passages.c.chunk_id)
            .join(chunks, chunks.c.id == context_passages.c.chunk_id)
            .where(chunks.c.document_id == document_id)
            .limit(1)
        )
        return self._connection.execute(saved).first() is None

    def replace_fields(self, document_id: UUID, chunk: Chunk | None) -> None:
        if chunk is not None and (
            chunk.document_id != document_id or chunk.kind is not ChunkKind.FIELDS
        ):
            raise ValueError("the chunk must be the document's fields chunk")
        self._connection.execute(
            delete(chunks).where(
                chunks.c.document_id == document_id, chunks.c.kind == ChunkKind.FIELDS.value
            )
        )
        if chunk is not None:
            self._insert([chunk])

    def delete_fields_of_template(self, template_id: UUID) -> None:
        self._connection.execute(
            delete(chunks).where(
                chunks.c.kind == ChunkKind.FIELDS.value,
                chunks.c.document_id.in_(
                    select(document_extractions.c.document_id).where(
                        document_extractions.c.template_id == template_id
                    )
                ),
            )
        )

    def _insert(self, new_chunks: Sequence[Chunk]) -> None:
        if not new_chunks:
            return
        # Bind parameter names differ from the column names, which SQLAlchemy reserves.
        config = cast(bindparam("p_config"), REGCONFIG)
        statement = insert(chunks).values(
            id=bindparam("p_id"),
            document_id=bindparam("p_document_id"),
            seq=bindparam("p_seq"),
            page=bindparam("p_page"),
            text=bindparam("p_text"),
            headings=bindparam("p_headings"),
            boxes=bindparam("p_boxes", type_=chunks.c.boxes.type),
            content_type=bindparam("p_content_type", type_=chunks.c.content_type.type),
            context_text=bindparam("p_context_text", type_=chunks.c.context_text.type),
            embedding_version=bindparam(
                "p_embedding_version", type_=chunks.c.embedding_version.type
            ),
            text_search_config=bindparam("p_config"),
            tsv=func.to_tsvector(config, bindparam("p_text")),
            tsv_simple=func.to_tsvector(cast("simple", REGCONFIG), bindparam("p_text")),
            embedding=bindparam("p_embedding", type_=chunks.c.embedding.type),
            embedding_model=bindparam("p_embedding_model"),
            kind=bindparam("p_kind"),
        )
        self._connection.execute(
            statement,
            [
                {
                    "p_id": chunk.id,
                    "p_document_id": chunk.document_id,
                    "p_seq": chunk.seq,
                    "p_page": chunk.page,
                    "p_text": chunk.text,
                    "p_headings": list(chunk.headings),
                    "p_boxes": chunk.boxes,
                    "p_content_type": chunk.content_type,
                    "p_context_text": chunk.context_text,
                    "p_embedding_version": chunk.embedding_version,
                    "p_config": chunk.text_search_config.value,
                    "p_embedding": list(chunk.embedding) if chunk.embedding else None,
                    "p_embedding_model": chunk.embedding_model,
                    "p_kind": chunk.kind.value,
                }
                for chunk in new_chunks
            ],
        )

    def list_for_document(self, document_id: UUID) -> list[Chunk]:
        query = (
            select(*_CHUNK_COLUMNS)
            .where(chunks.c.document_id == document_id)
            .order_by(chunks.c.seq)
        )
        return [_to_chunk(row) for row in self._connection.execute(query)]

    def get(self, chunk_id: UUID) -> Chunk | None:
        row = self._connection.execute(
            select(*_CHUNK_COLUMNS).where(chunks.c.id == chunk_id)
        ).one_or_none()
        return None if row is None else _to_chunk(row)


_CHUNK_COLUMNS = (
    chunks.c.id,
    chunks.c.document_id,
    chunks.c.seq,
    chunks.c.page,
    chunks.c.text,
    chunks.c.headings,
    chunks.c.boxes,
    chunks.c.content_type,
    chunks.c.context_text,
    chunks.c.embedding_version,
    chunks.c.text_search_config,
    chunks.c.embedding,
    chunks.c.embedding_model,
    chunks.c.kind,
)


def _to_chunk(row: Row[*tuple[object, ...]]) -> Chunk:
    return Chunk(
        id=row.id,
        document_id=row.document_id,
        seq=row.seq,
        page=row.page,
        text=row.text,
        headings=tuple(row.headings),
        boxes=tuple(tuple(b) for b in row.boxes),
        content_type=row.content_type,
        context_text=row.context_text,
        embedding_version=row.embedding_version,
        text_search_config=TextSearchConfig(row.text_search_config),
        # pgvector sends single-precision values as decimal text; rounding them back to single
        # precision gives exactly the stored values.
        embedding=None if row.embedding is None else tuple(array("f", row.embedding)),
        embedding_model=row.embedding_model,
        kind=ChunkKind(row.kind),
    )


_OUTCOMES = {
    "committed": TransactionOutcome.COMMITTED,
    "aborted": TransactionOutcome.ABORTED,
    "in progress": TransactionOutcome.IN_PROGRESS,
}


class PostgresTransactionStatus:
    """Reads ``pg_xact_status`` over a new connection (ADR-0012)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def outcome(self, transaction_id: str) -> TransactionOutcome:
        try:
            with self._engine.connect() as connection:
                status = connection.execute(
                    text("SELECT pg_xact_status(CAST(:id AS xid8))"), {"id": transaction_id}
                ).scalar_one_or_none()
        except SQLAlchemyError as error:
            # Only the error type: messages can contain connection details.
            logger.warning("Transaction status check failed: %s", type(error).__name__)
            return TransactionOutcome.UNKNOWN
        return _OUTCOMES.get(str(status), TransactionOutcome.UNKNOWN)
