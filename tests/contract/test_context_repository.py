"""Contract of the ContextRepository port (ADR-0017), for the in-memory and the PostgreSQL adapter.

A context stores document IDs only; the repository returns selected documents whatever their
state, and the use case decides which are available.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from intellidoc_platform.application.ports import UnitOfWorkFactory
from intellidoc_platform.domain.contexts import Context
from intellidoc_platform.domain.documents import Document, ProcessingStatus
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
