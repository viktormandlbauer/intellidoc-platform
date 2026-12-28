"""Contract of the processing parts of the UnitOfWork: document lock and processing fields,
lease query, outbox claim and cleanup, chunks (ADR-0007, ADR-0009).

Runs against the in-memory and the PostgreSQL adapter; a few PostgreSQL-only tests check the
text-search vectors and statement timeouts.
"""

import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from intellidoc_platform.adapters.outbound.memory.processing import hash_vector
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import PostgresUnitOfWork
from intellidoc_platform.application.ports import StatementTimedOut, UnitOfWorkFactory
from intellidoc_platform.domain.documents import (
    Chunk,
    Document,
    OutboxJob,
    ProcessingJob,
    ProcessingStatus,
    ProcessingStep,
    TextSearchConfig,
)
from intellidoc_platform.domain.repositories import Repository, RepositoryName
from intellidoc_platform.domain.users import User
from tests.helpers import add_users, make_user

T0 = datetime(2026, 12, 1, 9, 30, 15, 123456, tzinfo=UTC)


@pytest.fixture
def bob(unit_of_work: UnitOfWorkFactory) -> User:
    user = make_user("bob")
    add_users(unit_of_work, user)
    return user


@pytest.fixture
def legal(unit_of_work: UnitOfWorkFactory) -> Repository:
    repository = Repository(id=uuid4(), name=RepositoryName("Legal"))
    with unit_of_work() as uow:
        uow.repositories.add(repository)
        uow.commit()
    return repository


def _add(
    unit_of_work: UnitOfWorkFactory, repository: Repository, uploader: User, **changes: object
) -> Document:
    document = replace(
        Document(
            id=uuid4(),
            repository_id=repository.id,
            uploader_id=uploader.id,
            name="Vertrag.pdf",
            size_bytes=1234,
            sha256="ab" * 32,
            uploaded_at=T0,
        ),
        **changes,  # type: ignore[arg-type]  # test overrides
    )
    with unit_of_work() as uow:
        uow.documents.add(document)
        uow.commit()
    return document


def _chunks(
    document_id: UUID, *texts: str, config: TextSearchConfig = TextSearchConfig.GERMAN
) -> list[Chunk]:
    return [
        Chunk(
            uuid4(),
            document_id,
            seq,
            seq + 1,
            value,
            (f"Heading {seq}",),
            config,
            embedding=hash_vector(value),
            embedding_model="test/model",
        )
        for seq, value in enumerate(texts)
    ]


# --- Documents --------------------------------------------------------------------------------


def test_update_processing_stores_every_processing_field(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _add(unit_of_work, legal, bob)
    changed = replace(
        document,
        name="ignored.pdf",
        processing_status=ProcessingStatus.FAILED,
        enqueue_generation=3,
        processing_attempt=4,
        recovery_count=2,
        processing_started_at=T0 + timedelta(minutes=1),
        processing_step=ProcessingStep.CHUNK,
        error_message="timeout",
    )

    with unit_of_work() as uow:
        uow.documents.update_processing(changed)
        uow.commit()

    with unit_of_work() as uow:
        stored = uow.documents.get(document.id)
    assert stored == replace(changed, name="Vertrag.pdf")


def test_get_for_update_serializes_processing_changes(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _add(unit_of_work, legal, bob)
    first_holds_lock = threading.Event()
    order: list[str] = []

    def claim_slowly() -> None:
        with unit_of_work() as uow:
            locked = uow.documents.get(document.id, for_update=True)
            assert locked is not None
            first_holds_lock.set()
            threading.Event().wait(0.3)
            assert locked.claim(1, T0)
            uow.documents.update_processing(locked)
            # Recorded while the lock is held: after the commit, the main thread may run first.
            order.append("first")
            uow.commit()

    thread = threading.Thread(target=claim_slowly)
    thread.start()
    assert first_holds_lock.wait(5)
    with unit_of_work() as uow:
        second = uow.documents.get(document.id, for_update=True)
        order.append("second")
    thread.join(5)

    assert order == ["first", "second"]
    assert second is not None
    assert not second.claim(1, T0)  # the second claim sees the first one's commit


def test_list_lease_expired_returns_active_processing_documents_started_before(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    archive = Repository(id=uuid4(), name=RepositoryName("Archive"), active=False)
    with unit_of_work() as uow:
        uow.repositories.add(archive)
        uow.commit()
    processing = {"processing_status": ProcessingStatus.PROCESSING}
    older = _add(
        unit_of_work, legal, bob, **processing, processing_started_at=T0 - timedelta(hours=1)
    )
    at_cutoff = _add(unit_of_work, legal, bob, **processing, processing_started_at=T0)
    _add(unit_of_work, legal, bob, **processing, processing_started_at=T0 + timedelta(seconds=1))
    _add(unit_of_work, legal, bob, **processing, processing_started_at=T0, active=False)
    _add(unit_of_work, archive, bob, **processing, processing_started_at=T0)
    _add(
        unit_of_work,
        legal,
        bob,
        processing_status=ProcessingStatus.INDEXED,
        processing_started_at=T0,
    )

    with unit_of_work() as uow:
        assert uow.documents.list_lease_expired(T0, limit=10) == [older.id, at_cutoff.id]
        assert uow.documents.list_lease_expired(T0, limit=1) == [older.id]


# --- Outbox -----------------------------------------------------------------------------------


def _outbox(
    unit_of_work: UnitOfWorkFactory,
    document: Document,
    generation: int,
    published_at: datetime | None = None,
) -> OutboxJob:
    job = OutboxJob(document.id, generation, published_at)
    with unit_of_work() as uow:
        uow.outbox.add(job)
        uow.commit()
    return job


def test_concurrent_claims_skip_locked_jobs(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _add(unit_of_work, legal, bob)
    jobs = [_outbox(unit_of_work, document, generation) for generation in (1, 2, 3)]

    with unit_of_work() as first, unit_of_work() as second:
        claimed_first = first.outbox.claim_unpublished(limit=2)
        claimed_second = second.outbox.claim_unpublished(limit=2)

    assert claimed_first == jobs[:2]
    assert claimed_second == jobs[2:]


def test_marked_jobs_are_no_longer_unpublished(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _add(unit_of_work, legal, bob)
    first, second = _outbox(unit_of_work, document, 1), _outbox(unit_of_work, document, 2)

    with unit_of_work() as uow:
        uow.outbox.mark_published(first.job, T0)
        uow.commit()

    with unit_of_work() as uow:
        assert uow.outbox.claim_unpublished(limit=10) == [second]


def test_cleanup_deletes_only_jobs_published_before_the_cutoff(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _add(unit_of_work, legal, bob)
    for generation in (1, 2, 3):
        _outbox(unit_of_work, document, generation, T0 - timedelta(days=generation))
    newer = _outbox(unit_of_work, document, 4, T0 + timedelta(seconds=1))
    unpublished = _outbox(unit_of_work, document, 5)

    with unit_of_work() as uow:
        assert uow.outbox.delete_published_before(T0, limit=2) == 2
        uow.commit()
    with unit_of_work() as uow:
        assert uow.outbox.delete_published_before(T0, limit=2) == 1
        uow.commit()

    with unit_of_work() as uow:
        remaining = uow.outbox.list_unpublished(limit=10)
        assert remaining == [unpublished]
        assert uow.outbox.delete_published_before(T0 + timedelta(days=1), limit=10) == 1
    assert newer.job == ProcessingJob(document.id, 4)


# --- Chunks -----------------------------------------------------------------------------------


def test_replace_replaces_all_chunks_of_a_document(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _add(unit_of_work, legal, bob)
    other = _add(unit_of_work, legal, bob)
    with unit_of_work() as uow:
        uow.chunks.replace(document.id, _chunks(document.id, "a", "b", "c"))
        uow.chunks.replace(other.id, _chunks(other.id, "x"))
        uow.commit()

    new = _chunks(document.id, "Vertrag", "Kündigung")
    new[0] = replace(
        new[0],
        context_text="contract.pdf",
        content_type="table",
        boxes=((0.1, 0.2, 0.8, 0.4),),
        embedding_version=2,
    )
    with unit_of_work() as uow:
        uow.chunks.replace(document.id, new)
        uow.commit()

    with unit_of_work() as uow:
        assert uow.chunks.list_for_document(document.id) == new
        assert [c.text for c in uow.chunks.list_for_document(other.id)] == ["x"]


def test_chunks_without_an_embedding_are_kept_as_they_are(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    """Chunks indexed before the embedding model existed have no vector (ADR-0009)."""
    document = _add(unit_of_work, legal, bob)
    legacy = [Chunk(uuid4(), document.id, 0, 1, "alt", (), TextSearchConfig.SIMPLE)]
    with unit_of_work() as uow:
        uow.chunks.replace(document.id, legacy)
        uow.commit()

    with unit_of_work() as uow:
        assert uow.chunks.list_for_document(document.id) == legacy


def test_replace_rejects_chunks_of_another_document(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _add(unit_of_work, legal, bob)

    with unit_of_work() as uow, pytest.raises(ValueError, match="belong"):
        uow.chunks.replace(document.id, _chunks(uuid4(), "x"))


def test_uncommitted_chunks_are_invisible_to_others(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _add(unit_of_work, legal, bob)

    with unit_of_work() as writer:
        writer.chunks.replace(document.id, _chunks(document.id, "a"))
        with unit_of_work() as reader:
            assert reader.chunks.list_for_document(document.id) == []


# --- PostgreSQL only --------------------------------------------------------------------------


@pytest.fixture
def pg(clean_postgres: Engine) -> UnitOfWorkFactory:
    return lambda: PostgresUnitOfWork(clean_postgres)


@pytest.mark.postgres
def test_text_search_vectors_use_the_chunk_configuration_and_simple(
    pg: UnitOfWorkFactory, clean_postgres: Engine
) -> None:
    """ADR-0009: language vector with the chunk's configuration, simple vector keeps identifiers."""
    bob = make_user("bob")
    add_users(pg, bob)
    repository = Repository(id=uuid4(), name=RepositoryName("Legal"))
    with pg() as uow:
        uow.repositories.add(repository)
        uow.commit()
    document = _add(pg, repository, bob)
    with pg() as uow:
        uow.chunks.replace(
            document.id, _chunks(document.id, "Die Verträge Rahmenvertrag 2024-117 gelten.")
        )
        uow.commit()

    with clean_postgres.connect() as connection:
        row = connection.execute(
            text(
                "SELECT tsv @@ to_tsquery('german', 'vertrag') AS stemmed,"
                " tsv_simple @@ plainto_tsquery('simple', '2024-117') AS identifier,"
                " text_search_config FROM chunks"
            )
        ).one()
    assert row.stemmed
    assert row.identifier
    assert row.text_search_config == "german"


@pytest.mark.postgres
def test_embeddings_are_searchable_by_cosine_distance_through_the_hnsw_index(
    pg: UnitOfWorkFactory, clean_postgres: Engine
) -> None:
    """ADR-0009: ``embedding vector(1024)`` with an HNSW cosine index; reprocessing replaces the
    vectors, so a document never has two sets of them (REQ-ING-4)."""
    bob = make_user("bob")
    add_users(pg, bob)
    repository = Repository(id=uuid4(), name=RepositoryName("Legal"))
    with pg() as uow:
        uow.repositories.add(repository)
        uow.commit()
    document = _add(pg, repository, bob)
    for texts in (("alt", "älter"), ("Vertrag", "Kündigung", "Laufzeit")):
        with pg() as uow:
            uow.chunks.replace(document.id, _chunks(document.id, *texts))
            uow.commit()

    query = "[" + ",".join(str(x) for x in hash_vector("Kündigung")) + "]"
    with clean_postgres.connect() as connection:
        connection.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(
            connection.execute(
                text(
                    "EXPLAIN SELECT text FROM chunks"
                    " ORDER BY embedding <=> CAST(:q AS vector) LIMIT 1"
                ),
                {"q": query},
            ).scalars()
        )
        nearest = connection.execute(
            text(
                "SELECT text, 1 - (embedding <=> CAST(:q AS vector)) AS similarity, embedding_model"
                " FROM chunks ORDER BY embedding <=> CAST(:q AS vector) LIMIT 1"
            ),
            {"q": query},
        ).one()
        count = connection.execute(text("SELECT count(*) FROM chunks")).scalar_one()
    assert "ix_chunks_embedding" in plan
    assert (nearest.text, nearest.embedding_model) == ("Kündigung", "test/model")
    assert nearest.similarity == pytest.approx(1.0, abs=1e-5)
    assert count == 3


@pytest.mark.postgres
def test_an_embedding_without_its_model_is_rejected(
    pg: UnitOfWorkFactory, clean_postgres: Engine
) -> None:
    bob = make_user("bob")
    add_users(pg, bob)
    repository = Repository(id=uuid4(), name=RepositoryName("Legal"))
    with pg() as uow:
        uow.repositories.add(repository)
        uow.commit()
    document = _add(pg, repository, bob)
    with pg() as uow:
        uow.chunks.replace(document.id, _chunks(document.id, "Vertrag"))
        uow.commit()

    with clean_postgres.connect() as connection, pytest.raises(IntegrityError):
        connection.execute(text("UPDATE chunks SET embedding_model = NULL"))


@pytest.mark.postgres
def test_statement_limit_turns_lock_waits_into_statement_timeouts(
    pg: UnitOfWorkFactory,
) -> None:
    """The indexing transaction fails with StatementTimedOut instead of waiting (ADR-0008)."""
    bob = make_user("bob")
    add_users(pg, bob)
    repository = Repository(id=uuid4(), name=RepositoryName("Legal"))
    with pg() as uow:
        uow.repositories.add(repository)
        uow.commit()
    document = _add(pg, repository, bob)
    with pg() as uow:
        uow.chunks.replace(document.id, _chunks(document.id, "a"))
        uow.commit()

    with pg() as holder:
        holder.documents.get(document.id, for_update=True)
        holder.chunks.replace(document.id, _chunks(document.id, "b"))  # locks the chunk rows
        with pg() as waiting:
            waiting.limit_statements(0.2)
            with pytest.raises(StatementTimedOut):
                waiting.documents.get(document.id, for_update=True)
        with pg() as waiting:
            waiting.limit_statements(0.2)
            with pytest.raises(StatementTimedOut):
                waiting.chunks.replace(document.id, [])
