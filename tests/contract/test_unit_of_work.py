"""Contract of the UnitOfWork and UserRepository ports.

Runs against the in-memory and the PostgreSQL adapter.
"""

import threading
from dataclasses import replace
from uuid import UUID

import pytest

from intellidoc_platform.application.ports import UnitOfWorkFactory
from intellidoc_platform.application.users import UserManagement
from intellidoc_platform.domain.errors import LastGlobalAdmin, UsernameTaken
from intellidoc_platform.domain.users import Principal, Username
from tests.helpers import add_users, fast_hasher, make_user


def test_added_user_can_be_read_by_id_and_username(unit_of_work: UnitOfWorkFactory) -> None:
    user = make_user("Alice", is_global_admin=True)
    add_users(unit_of_work, user)

    with unit_of_work() as uow:
        assert uow.users.get(user.id) == user
        assert uow.users.get_by_username(Username("alice")) == user
        assert uow.users.get_by_username(Username("ALICE")) == user
        assert uow.users.get_by_username(Username("bob")) is None


def test_unknown_id_returns_none(unit_of_work: UnitOfWorkFactory) -> None:
    with unit_of_work() as uow:
        assert uow.users.get(make_user("ghost").id) is None


def test_username_is_unique_case_insensitively(unit_of_work: UnitOfWorkFactory) -> None:
    add_users(unit_of_work, make_user("alice"))

    with unit_of_work() as uow, pytest.raises(UsernameTaken):
        uow.users.add(make_user("ALICE"))


def test_renaming_to_a_taken_username_fails(unit_of_work: UnitOfWorkFactory) -> None:
    alice, bob = make_user("alice"), make_user("bob")
    add_users(unit_of_work, alice, bob)

    with unit_of_work() as uow, pytest.raises(UsernameTaken):
        uow.users.update(replace(bob, username=Username("Alice")))


def test_update_stores_all_fields(unit_of_work: UnitOfWorkFactory) -> None:
    user = make_user("bob")
    add_users(unit_of_work, user)
    changed = replace(
        user,
        username=Username("Bobby"),
        password_hash="other-hash",
        active=False,
        is_global_admin=True,
        token_version=7,
    )

    with unit_of_work() as uow:
        uow.users.update(changed)
        uow.commit()

    with unit_of_work() as uow:
        assert uow.users.get(user.id) == changed


def test_changes_without_commit_are_rolled_back(unit_of_work: UnitOfWorkFactory) -> None:
    user = make_user("bob")
    add_users(unit_of_work, user)

    with unit_of_work() as uow:
        uow.users.add(make_user("carol"))
        uow.users.update(replace(user, active=False))

    with unit_of_work() as uow:
        assert uow.users.count() == 1
        stored = uow.users.get(user.id)
        assert stored is not None
        assert stored.active


def test_list_page_is_ordered_by_username_case_insensitively(
    unit_of_work: UnitOfWorkFactory,
) -> None:
    add_users(unit_of_work, *(make_user(name) for name in ["carol", "Bob", "alice", "Dave"]))

    with unit_of_work() as uow:
        first = uow.users.list_page(offset=0, limit=2)
        second = uow.users.list_page(offset=2, limit=2)
        total = uow.users.count()

    assert [u.username.value for u in first] == ["alice", "Bob"]
    assert [u.username.value for u in second] == ["carol", "Dave"]
    assert total == 4


def test_lock_global_admins_counts_active_global_admins(unit_of_work: UnitOfWorkFactory) -> None:
    add_users(
        unit_of_work,
        make_user("admin", is_global_admin=True),
        make_user("former", is_global_admin=True, active=False),
        make_user("bob"),
    )

    with unit_of_work() as uow:
        assert uow.users.lock_global_admins() == 1
        # Calling it again in the same unit of work does not block.
        assert uow.users.lock_global_admins() == 1


def test_lock_global_admins_sees_changes_committed_while_waiting(
    unit_of_work: UnitOfWorkFactory,
) -> None:
    first = make_user("first", is_global_admin=True)
    second = make_user("second", is_global_admin=True)
    add_users(unit_of_work, first, second)
    first_holds_lock = threading.Event()
    counts: list[int] = []

    def deactivate_first() -> None:
        with unit_of_work() as uow:
            counts.append(uow.users.lock_global_admins())
            first_holds_lock.set()
            # Give the other thread time to block on the lock.
            threading.Event().wait(0.3)
            user = uow.users.get(first.id)
            assert user is not None
            user.deactivate()
            uow.users.update(user)
            uow.commit()

    thread = threading.Thread(target=deactivate_first)
    thread.start()
    assert first_holds_lock.wait(5)
    with unit_of_work() as uow:
        counts.append(uow.users.lock_global_admins())
    thread.join(5)

    assert counts == [2, 1]


def test_ac_2_4_concurrent_deactivations_keep_one_global_admin(
    unit_of_work: UnitOfWorkFactory,
) -> None:
    first = make_user("first", is_global_admin=True)
    second = make_user("second", is_global_admin=True)
    add_users(unit_of_work, first, second)
    users = UserManagement(unit_of_work, fast_hasher())
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def deactivate(target_id: UUID) -> None:
        principal = Principal(user_id=first.id, username="first", is_global_admin=True)
        barrier.wait(5)
        try:
            users.deactivate(principal, target_id)
            outcomes.append("deactivated")
        except LastGlobalAdmin:
            outcomes.append("refused")

    threads = [threading.Thread(target=deactivate, args=(u.id,)) for u in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert sorted(outcomes) == ["deactivated", "refused"]
    with unit_of_work() as uow:
        assert uow.users.lock_global_admins() == 1
