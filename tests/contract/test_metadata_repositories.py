"""Contract of the repository, membership, document and outbox ports of the UnitOfWork.

Runs against the in-memory and the PostgreSQL adapter.
"""

import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from intellidoc_platform.application.ports import UnitOfWorkFactory
from intellidoc_platform.domain.documents import Document, OutboxJob, ProcessingStatus
from intellidoc_platform.domain.errors import RepositoryNameTaken
from intellidoc_platform.domain.repositories import Member, Repository, RepositoryName, Role
from intellidoc_platform.domain.users import User
from tests.helpers import add_users, make_user

T0 = datetime(2026, 12, 1, 9, 30, 15, 123456, tzinfo=UTC)


def _repository(name: str, *, active: bool = True) -> Repository:
    return Repository(id=uuid4(), name=RepositoryName(name), active=active)


def _add_repositories(unit_of_work: UnitOfWorkFactory, *repositories: Repository) -> None:
    with unit_of_work() as uow:
        for repository in repositories:
            uow.repositories.add(repository)
        uow.commit()


def _document(repository: Repository, uploader: User, **changes: object) -> Document:
    document = Document(
        id=uuid4(),
        repository_id=repository.id,
        uploader_id=uploader.id,
        name="Vertrag.pdf",
        size_bytes=1234,
        sha256="ab" * 32,
        uploaded_at=T0,
    )
    return replace(document, **changes)  # type: ignore[arg-type]  # test overrides


@pytest.fixture
def bob(unit_of_work: UnitOfWorkFactory) -> User:
    user = make_user("bob")
    add_users(unit_of_work, user)
    return user


# --- Repositories ---------------------------------------------------------------------------


def test_added_repository_can_be_read(unit_of_work: UnitOfWorkFactory) -> None:
    legal = _repository("Legal")
    _add_repositories(unit_of_work, legal)

    with unit_of_work() as uow:
        assert uow.repositories.get(legal.id) == legal
        assert uow.repositories.get(uuid4()) is None


def test_active_repository_names_are_unique_case_insensitively(
    unit_of_work: UnitOfWorkFactory,
) -> None:
    _add_repositories(unit_of_work, _repository("Legal"))

    with unit_of_work() as uow, pytest.raises(RepositoryNameTaken):
        uow.repositories.add(_repository("LEGAL"))


def test_name_of_an_inactive_repository_can_be_reused(unit_of_work: UnitOfWorkFactory) -> None:
    _add_repositories(unit_of_work, _repository("Legal", active=False))

    _add_repositories(unit_of_work, _repository("legal"))


def test_rename_to_a_taken_name_fails_and_keeps_the_transaction_usable(
    unit_of_work: UnitOfWorkFactory,
) -> None:
    legal, hr = _repository("Legal"), _repository("HR")
    _add_repositories(unit_of_work, legal, hr)

    with unit_of_work() as uow:
        with pytest.raises(RepositoryNameTaken):
            uow.repositories.update(replace(hr, name=RepositoryName("legal")))
        uow.repositories.update(replace(hr, name=RepositoryName("People")))
        uow.commit()

    with unit_of_work() as uow:
        stored = uow.repositories.get(hr.id)
    assert stored is not None
    assert stored.name.value == "People"


def test_list_visible_returns_repositories_with_a_role_ordered_by_name(
    unit_of_work: UnitOfWorkFactory, bob: User
) -> None:
    legal, hr, finance = _repository("legal"), _repository("HR"), _repository("Finance")
    archive = _repository("Archive", active=False)
    _add_repositories(unit_of_work, legal, hr, finance, archive)
    with unit_of_work() as uow:
        uow.memberships.set_role(legal.id, bob.id, Role.READER)
        uow.memberships.set_role(hr.id, bob.id, Role.CONTRIBUTOR)
        uow.memberships.set_role(archive.id, bob.id, Role.READER)
        uow.commit()

    with unit_of_work() as uow:
        own = uow.repositories.list_visible(bob.id, all_active=False, offset=0, limit=10)
        own_total = uow.repositories.count_visible(bob.id, all_active=False)
        every = uow.repositories.list_visible(bob.id, all_active=True, offset=0, limit=10)
        every_total = uow.repositories.count_visible(bob.id, all_active=True)
        second_page = uow.repositories.list_visible(bob.id, all_active=True, offset=1, limit=1)

    assert [(r.name.value, role) for r, role in own] == [
        ("HR", Role.CONTRIBUTOR),
        ("legal", Role.READER),
    ]
    assert own_total == 2
    assert [(r.name.value, role) for r, role in every] == [
        ("Finance", None),
        ("HR", Role.CONTRIBUTOR),
        ("legal", Role.READER),
    ]
    assert every_total == 3
    assert [r.name.value for r, _ in second_page] == ["HR"]


def test_get_for_update_serializes_changes_to_one_repository(
    unit_of_work: UnitOfWorkFactory,
) -> None:
    legal = _repository("Legal")
    _add_repositories(unit_of_work, legal)
    first_holds_lock = threading.Event()
    order: list[str] = []

    def rename_slowly() -> None:
        with unit_of_work() as uow:
            repository = uow.repositories.get(legal.id, for_update=True)
            assert repository is not None
            first_holds_lock.set()
            threading.Event().wait(0.3)
            uow.repositories.update(replace(repository, name=RepositoryName("First")))
            # Recorded while the lock is held: after the commit, the main thread may run first.
            order.append("first")
            uow.commit()

    thread = threading.Thread(target=rename_slowly)
    thread.start()
    assert first_holds_lock.wait(5)
    with unit_of_work() as uow:
        repository = uow.repositories.get(legal.id, for_update=True)
        order.append("second")
    thread.join(5)

    assert order == ["first", "second"]
    assert repository is not None
    assert repository.name.value == "First"


# --- Memberships ----------------------------------------------------------------------------


def test_set_role_grants_changes_and_remove_revokes(
    unit_of_work: UnitOfWorkFactory, bob: User
) -> None:
    legal = _repository("Legal")
    _add_repositories(unit_of_work, legal)

    with unit_of_work() as uow:
        assert uow.memberships.get_role(legal.id, bob.id) is None
        uow.memberships.set_role(legal.id, bob.id, Role.READER)
        uow.memberships.set_role(legal.id, bob.id, Role.CONTRIBUTOR)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.memberships.get_role(legal.id, bob.id) is Role.CONTRIBUTOR
        assert uow.memberships.count(legal.id) == 1
        uow.memberships.remove(legal.id, bob.id)
        uow.memberships.remove(legal.id, bob.id)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.memberships.get_role(legal.id, bob.id) is None


def test_members_are_listed_with_username_state_and_role(
    unit_of_work: UnitOfWorkFactory,
) -> None:
    carol, alice = make_user("carol", active=False), make_user("Alice")
    add_users(unit_of_work, carol, alice)
    legal, hr = _repository("Legal"), _repository("HR")
    _add_repositories(unit_of_work, legal, hr)
    with unit_of_work() as uow:
        uow.memberships.set_role(legal.id, carol.id, Role.READER)
        uow.memberships.set_role(legal.id, alice.id, Role.REPO_ADMIN)
        uow.memberships.set_role(hr.id, alice.id, Role.READER)
        uow.commit()

    with unit_of_work() as uow:
        members = uow.memberships.list_page(legal.id, offset=0, limit=10)
        second = uow.memberships.list_page(legal.id, offset=1, limit=10)
        total = uow.memberships.count(legal.id)

    assert members == [
        Member(user_id=alice.id, username="Alice", user_active=True, role=Role.REPO_ADMIN),
        Member(user_id=carol.id, username="carol", user_active=False, role=Role.READER),
    ]
    assert second == members[1:]
    assert total == 2


def test_get_usernames(unit_of_work: UnitOfWorkFactory, bob: User) -> None:
    with unit_of_work() as uow:
        assert uow.users.get_usernames([bob.id, uuid4()]) == {bob.id: "bob"}
        assert uow.users.get_usernames([]) == {}


# --- Documents and outbox -------------------------------------------------------------------


def test_added_document_can_be_read_with_all_fields(
    unit_of_work: UnitOfWorkFactory, bob: User
) -> None:
    legal = _repository("Legal")
    _add_repositories(unit_of_work, legal)
    document = _document(
        legal,
        bob,
        processing_status=ProcessingStatus.FAILED,
        enqueue_generation=3,
        processing_attempt=2,
        recovery_count=1,
        processing_started_at=T0 + timedelta(minutes=1),
        processing_step="extract",
        error_message="boom",
    )

    with unit_of_work() as uow:
        uow.documents.add(document)
        uow.commit()

    with unit_of_work() as uow:
        assert uow.documents.get(document.id) == document
        assert uow.documents.get(uuid4()) is None


def test_document_and_outbox_job_commit_together(
    unit_of_work: UnitOfWorkFactory, bob: User
) -> None:
    legal = _repository("Legal")
    _add_repositories(unit_of_work, legal)
    committed, rolled_back = _document(legal, bob), _document(legal, bob)

    with unit_of_work() as uow:
        uow.documents.add(committed)
        uow.outbox.add(OutboxJob(committed.id, 1))
        uow.commit()
    with unit_of_work() as uow:
        uow.documents.add(rolled_back)
        uow.outbox.add(OutboxJob(rolled_back.id, 1))

    with unit_of_work() as uow:
        assert uow.documents.get(rolled_back.id) is None
        assert uow.outbox.list_unpublished(limit=10) == [OutboxJob(committed.id, 1)]


def test_list_active_documents_newest_first(unit_of_work: UnitOfWorkFactory, bob: User) -> None:
    legal, hr = _repository("Legal"), _repository("HR")
    _add_repositories(unit_of_work, legal, hr)
    old = _document(legal, bob, uploaded_at=T0)
    new = _document(legal, bob, uploaded_at=T0 + timedelta(hours=1))
    inactive = _document(legal, bob, uploaded_at=T0 + timedelta(hours=2), active=False)
    elsewhere = _document(hr, bob)
    with unit_of_work() as uow:
        for document in (old, new, inactive, elsewhere):
            uow.documents.add(document)
        uow.commit()

    with unit_of_work() as uow:
        listed = uow.documents.list_active(legal.id, offset=0, limit=10)
        page = uow.documents.list_active(legal.id, offset=1, limit=1)
        total = uow.documents.count_active(legal.id)

    assert listed == [new, old]
    assert page == [old]
    assert total == 2


def test_deactivate_is_conditional(unit_of_work: UnitOfWorkFactory, bob: User) -> None:
    legal = _repository("Legal")
    _add_repositories(unit_of_work, legal)
    document = _document(legal, bob)
    with unit_of_work() as uow:
        uow.documents.add(document)
        uow.commit()

    with unit_of_work() as uow:
        assert uow.documents.deactivate(document.id) is True
        assert uow.documents.deactivate(document.id) is False
        uow.commit()
    with unit_of_work() as uow:
        stored = uow.documents.get(document.id)
        assert uow.documents.deactivate(uuid4()) is False

    assert stored == replace(document, active=False)
