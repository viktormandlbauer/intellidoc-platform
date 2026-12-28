"""Contract of the ContextRepository port (ADR-0017), for the in-memory and the PostgreSQL adapter.

A context stores document and chunk IDs only; the repository returns selected documents and
passages whatever their state, and the use case decides which are available. A selected passage
goes away with its chunk.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from intellidoc_platform.application.ports import UnitOfWorkFactory
from intellidoc_platform.domain.contexts import Context
from intellidoc_platform.domain.documents import (
    Chunk,
    ChunkKind,
    Document,
    ProcessingStatus,
    TextSearchConfig,
)
from intellidoc_platform.domain.repositories import Repository, RepositoryName
from intellidoc_platform.domain.users import User
from tests.helpers import add_users, make_user

T0 = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)


@pytest.fixture
def owner(unit_of_work: UnitOfWorkFactory) -> User:
    owner = make_user("carol")
    add_users(unit_of_work, owner, make_user("bob"))
    return owner


def _repository(unit_of_work: UnitOfWorkFactory, name: str, *, active: bool = True) -> Repository:
    repository = Repository(id=uuid4(), name=RepositoryName(name), active=active)
    with unit_of_work() as uow:
        uow.repositories.add(repository)
        uow.commit()
    return repository


def _document(
    unit_of_work: UnitOfWorkFactory, repository: Repository, owner: User, *, active: bool = True
) -> Document:
    document = Document(
        id=uuid4(),
        repository_id=repository.id,
        uploader_id=owner.id,
        name="Vertrag.pdf",
        size_bytes=100,
        sha256="ab" * 32,
        uploaded_at=T0,
        active=active,
        processing_status=ProcessingStatus.INDEXED,
    )
    with unit_of_work() as uow:
        uow.documents.add(document)
        uow.commit()
    return document


def _context(unit_of_work: UnitOfWorkFactory, owner: User, *, at: datetime = T0) -> Context:
    context = Context(id=uuid4(), owner_id=owner.id, name="Verträge", created_at=at, updated_at=at)
    with unit_of_work() as uow:
        uow.contexts.add(context)
        uow.commit()
    return context


def _select(unit_of_work: UnitOfWorkFactory, context: Context, *documents: UUID) -> None:
    with unit_of_work() as uow:
        for offset, document_id in enumerate(documents):
            uow.contexts.add_document(context.id, document_id, T0 + timedelta(seconds=offset))
        uow.commit()


def test_add_get_and_update(unit_of_work: UnitOfWorkFactory, owner: User) -> None:
    context = _context(unit_of_work, owner)
    renamed = replace(context, name="Neu", updated_at=T0 + timedelta(hours=1))

    with unit_of_work() as uow:
        uow.contexts.update(renamed)
        uow.commit()

    with unit_of_work() as uow:
        assert uow.contexts.get(context.id) == renamed
        assert uow.contexts.get(uuid4()) is None


def test_list_for_owner_most_recently_changed_first(
    unit_of_work: UnitOfWorkFactory, owner: User
) -> None:
    older = _context(unit_of_work, owner, at=T0)
    newer = _context(unit_of_work, owner, at=T0 + timedelta(minutes=5))
    with unit_of_work() as uow:
        other = uow.users.get_by_username(make_user("bob").username)
    assert other is not None
    _context(unit_of_work, other)

    with unit_of_work() as uow:
        assert uow.contexts.list_for_owner(owner.id, offset=0, limit=10) == [newer, older]
        assert uow.contexts.list_for_owner(owner.id, offset=1, limit=10) == [older]
        assert uow.contexts.count_for_owner(owner.id) == 2


def test_selected_documents_in_order_whatever_their_state(
    unit_of_work: UnitOfWorkFactory, owner: User
) -> None:
    legal = _repository(unit_of_work, "Legal")
    closed = _repository(unit_of_work, "Closed", active=False)
    first = _document(unit_of_work, legal, owner)
    inactive = _document(unit_of_work, legal, owner, active=False)
    elsewhere = _document(unit_of_work, closed, owner)
    context = _context(unit_of_work, owner)

    _select(unit_of_work, context, first.id, inactive.id, elsewhere.id)
    _select(unit_of_work, context, first.id)  # again: no duplicate, time unchanged

    with unit_of_work() as uow:
        selected = uow.contexts.list_documents(context.id)
        counts = uow.contexts.count_documents([context.id, uuid4()])
    assert [s.document.id for s in selected] == [first.id, inactive.id, elsewhere.id]
    assert selected[0].added_at == T0
    assert selected[0].document == first
    assert selected[1].document.active is False
    assert selected[2].repository == closed
    assert counts[context.id] == 3
    assert list(counts.values())[1] == 0


def test_remove_document_and_delete_context(unit_of_work: UnitOfWorkFactory, owner: User) -> None:
    legal = _repository(unit_of_work, "Legal")
    a = _document(unit_of_work, legal, owner)
    b = _document(unit_of_work, legal, owner)
    context = _context(unit_of_work, owner)
    _select(unit_of_work, context, a.id, b.id)

    with unit_of_work() as uow:
        uow.contexts.remove_document(context.id, a.id)
        uow.contexts.remove_document(context.id, uuid4())
        uow.commit()
    with unit_of_work() as uow:
        assert [s.document.id for s in uow.contexts.list_documents(context.id)] == [b.id]

    with unit_of_work() as uow:
        uow.contexts.delete(context.id)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.contexts.get(context.id) is None
        assert uow.contexts.list_documents(context.id) == []
        assert uow.documents.get(b.id) == b


def test_changes_are_rolled_back_without_commit(
    unit_of_work: UnitOfWorkFactory, owner: User
) -> None:
    context = Context(id=uuid4(), owner_id=owner.id, name="x", created_at=T0, updated_at=T0)

    with unit_of_work() as uow:
        uow.contexts.add(context)

    with unit_of_work() as uow:
        assert uow.contexts.get(context.id) is None


def _chunks(unit_of_work: UnitOfWorkFactory, document: Document, count: int) -> list[Chunk]:
    chunks = [
        Chunk(
            id=uuid4(),
            document_id=document.id,
            seq=seq,
            page=seq + 1,
            text=f"Seite {seq + 1}",
            headings=("Vertrag",),
            text_search_config=TextSearchConfig.GERMAN,
        )
        for seq in range(count)
    ]
    with unit_of_work() as uow:
        uow.chunks.replace(document.id, chunks)
        uow.commit()
    return chunks


def test_a_chunk_is_found_by_id(unit_of_work: UnitOfWorkFactory, owner: User) -> None:
    document = _document(unit_of_work, _repository(unit_of_work, "Legal"), owner)
    first, _ = _chunks(unit_of_work, document, 2)

    with unit_of_work() as uow:
        assert uow.chunks.get(first.id) == first
        assert uow.chunks.get(uuid4()) is None


def test_selected_passages_in_order_with_document_and_repository(
    unit_of_work: UnitOfWorkFactory, owner: User
) -> None:
    closed = _repository(unit_of_work, "Closed", active=False)
    document = _document(unit_of_work, closed, owner, active=False)
    first, second, _ = _chunks(unit_of_work, document, 3)
    context = _context(unit_of_work, owner)

    with unit_of_work() as uow:
        uow.contexts.add_passage(context.id, second.id, T0)
        uow.contexts.add_passage(context.id, first.id, T0 + timedelta(seconds=1))
        uow.contexts.add_passage(context.id, second.id, T0 + timedelta(seconds=2))  # no-op
        uow.commit()

    with unit_of_work() as uow:
        selected = uow.contexts.list_passages(context.id)
        counts = uow.contexts.count_passages([context.id, uuid4()])
    assert [s.chunk.id for s in selected] == [second.id, first.id]
    assert selected[0].added_at == T0
    assert selected[0].chunk.text == "Seite 2"
    assert selected[0].chunk.page == 2
    assert selected[0].chunk.kind is ChunkKind.TEXT
    assert selected[0].document == document
    assert selected[0].repository == closed
    assert counts[context.id] == 2
    assert list(counts.values())[1] == 0


def test_remove_passage_and_delete_context(unit_of_work: UnitOfWorkFactory, owner: User) -> None:
    document = _document(unit_of_work, _repository(unit_of_work, "Legal"), owner)
    first, second = _chunks(unit_of_work, document, 2)
    context = _context(unit_of_work, owner)
    with unit_of_work() as uow:
        uow.contexts.add_passage(context.id, first.id, T0)
        uow.contexts.add_passage(context.id, second.id, T0)
        uow.commit()

    with unit_of_work() as uow:
        uow.contexts.remove_passage(context.id, first.id)
        uow.contexts.remove_passage(context.id, uuid4())
        uow.commit()
    with unit_of_work() as uow:
        assert [s.chunk.id for s in uow.contexts.list_passages(context.id)] == [second.id]

    with unit_of_work() as uow:
        uow.contexts.delete(context.id)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.contexts.list_passages(context.id) == []
        assert uow.chunks.get(second.id) is not None


def test_a_passage_goes_away_with_its_chunk(unit_of_work: UnitOfWorkFactory, owner: User) -> None:
    document = _document(unit_of_work, _repository(unit_of_work, "Legal"), owner)
    (chunk,) = _chunks(unit_of_work, document, 1)
    context = _context(unit_of_work, owner)
    with unit_of_work() as uow:
        uow.contexts.add_passage(context.id, chunk.id, T0)
        uow.commit()

    _chunks(unit_of_work, document, 1)  # processed again: new chunk IDs

    with unit_of_work() as uow:
        assert uow.contexts.list_passages(context.id) == []
        assert uow.contexts.count_passages([context.id]) == {context.id: 0}


def test_saved_passages_block_legacy_refresh(unit_of_work: UnitOfWorkFactory, owner: User) -> None:
    document = _document(unit_of_work, _repository(unit_of_work, "Legal"), owner)
    first, _ = _chunks(unit_of_work, document, 2)
    context = _context(unit_of_work, owner)
    with unit_of_work() as uow:
        assert uow.chunks.can_refresh_passages(document.id)
        uow.contexts.add_passage(context.id, first.id, T0)
        uow.commit()
    with unit_of_work() as uow:
        assert not uow.chunks.can_refresh_passages(document.id)
