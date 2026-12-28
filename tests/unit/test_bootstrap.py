"""US-1: bootstrap of the first Global Admin (REQ-USR-1)."""

import pytest

from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.application.bootstrap import BootstrapCredentials, BootstrapGlobalAdmin
from intellidoc_platform.domain.errors import BootstrapNotConfigured, InvalidValue
from intellidoc_platform.domain.users import Username
from tests.helpers import add_users, fast_hasher, make_user

CREDENTIALS = BootstrapCredentials(username="admin", password="bootstrap-password-1")


@pytest.fixture
def store() -> InMemoryStore:
    return InMemoryStore()


@pytest.fixture
def bootstrap(store: InMemoryStore) -> BootstrapGlobalAdmin:
    return BootstrapGlobalAdmin(store.unit_of_work, fast_hasher())


def test_ac_1_1_empty_database_gets_one_active_global_admin(
    store: InMemoryStore, bootstrap: BootstrapGlobalAdmin
) -> None:
    assert bootstrap.run(CREDENTIALS)

    [admin] = store.users.values()
    assert admin.username == Username("admin")
    assert admin.active
    assert admin.is_global_admin
    assert fast_hasher().verify(admin.password_hash, "bootstrap-password-1")


def test_ac_1_2_second_run_creates_nothing_and_keeps_credentials(
    store: InMemoryStore, bootstrap: BootstrapGlobalAdmin
) -> None:
    bootstrap.run(CREDENTIALS)
    [before] = store.users.values()

    created = bootstrap.run(BootstrapCredentials("other-admin", "another-password-2"))

    assert not created
    assert list(store.users.values()) == [before]


def test_existing_global_admin_needs_no_credentials(
    store: InMemoryStore, bootstrap: BootstrapGlobalAdmin
) -> None:
    add_users(store.unit_of_work, make_user("root", is_global_admin=True))

    assert not bootstrap.run(None)
    assert len(store.users) == 1


def test_empty_database_without_credentials_fails(
    store: InMemoryStore, bootstrap: BootstrapGlobalAdmin
) -> None:
    with pytest.raises(BootstrapNotConfigured):
        bootstrap.run(None)
    assert not store.users


def test_invalid_bootstrap_password_is_refused(
    store: InMemoryStore, bootstrap: BootstrapGlobalAdmin
) -> None:
    with pytest.raises(InvalidValue):
        bootstrap.run(BootstrapCredentials("admin", "short"))
    assert not store.users
