"""Contract of the SystemSettings port (diagrams/erd.md, ADR-0010): in memory and PostgreSQL."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from intellidoc_platform.adapters.outbound.memory.answers import InMemorySystemSettings
from intellidoc_platform.adapters.outbound.postgres.settings import PostgresSystemSettings
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import (
    PostgresUnitOfWork,
    create_database_engine,
)
from intellidoc_platform.application.ports import SystemSettings
from tests.helpers import add_users, fast_hasher, make_user


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.postgres)])
def settings(request: pytest.FixtureRequest) -> SystemSettings:
    if request.param == "memory":
        return InMemorySystemSettings()
    engine: Engine = request.getfixturevalue("clean_postgres")
    return PostgresSystemSettings(engine)


@pytest.fixture
def admin_id(settings: SystemSettings, request: pytest.FixtureRequest) -> UUID:
    """A Global Admin who may change settings; stored for PostgreSQL's foreign key."""
    admin = make_user("admin", is_global_admin=True, hasher=fast_hasher())
    if isinstance(settings, PostgresSystemSettings):
        engine: Engine = request.getfixturevalue("clean_postgres")
        add_users(lambda: PostgresUnitOfWork(engine), admin)
    return admin.id


@pytest.mark.parametrize("name", ["answer_provider", "extraction_provider"])
def test_every_purpose_uses_the_local_model_after_installation(
    settings: SystemSettings, name: str
) -> None:
    assert settings.get(name) == "local"


def test_an_unknown_setting_is_none(settings: SystemSettings) -> None:
    assert settings.get("no_such_setting") is None
    assert settings.read("no_such_setting") is None


def test_the_installation_default_was_set_by_nobody(settings: SystemSettings) -> None:
    stored = settings.read("answer_provider")

    assert stored is not None
    assert stored.value == "local"
    assert stored.updated_by is None
    assert stored.updated_at.tzinfo is not None


def test_a_change_records_who_made_it_and_when(settings: SystemSettings, admin_id: UUID) -> None:
    when = datetime(2026, 12, 9, 10, 30, tzinfo=UTC)

    settings.put("answer_provider", "external", updated_by=admin_id, updated_at=when)

    assert settings.get("answer_provider") == "external"
    stored = settings.read("answer_provider")
    assert stored is not None
    assert (stored.value, stored.updated_by, stored.updated_at) == ("external", admin_id, when)


def test_a_value_the_setting_does_not_allow_raises_and_changes_nothing(
    settings: SystemSettings, admin_id: UUID
) -> None:
    with pytest.raises(Exception):  # noqa: B017, PT011  # IntegrityError or ValueError
        settings.put(
            "extraction_provider", "other", updated_by=admin_id, updated_at=datetime.now(UTC)
        )

    assert settings.get("extraction_provider") == "local"


@pytest.mark.postgres
def test_a_change_is_read_without_a_cache(clean_postgres: Engine) -> None:
    settings = PostgresSystemSettings(clean_postgres)
    assert settings.get("answer_provider") == "local"

    with clean_postgres.begin() as connection:
        connection.execute(
            text("UPDATE system_settings SET value = 'external' WHERE name = 'answer_provider'")
        )

    assert settings.get("answer_provider") == "external"


@pytest.mark.postgres
@pytest.mark.parametrize("name", ["answer_provider", "extraction_provider"])
def test_a_provider_is_local_or_external(clean_postgres: Engine, name: str) -> None:
    with pytest.raises(IntegrityError), clean_postgres.begin() as connection:
        connection.execute(
            text("UPDATE system_settings SET value = 'other' WHERE name = :name"), {"name": name}
        )


def test_an_unreachable_database_raises() -> None:
    # A closed port on the loopback interface: connecting fails at once.
    engine = create_database_engine("postgresql+psycopg://intellidoc:x@127.0.0.1:9/none")
    try:
        with pytest.raises(Exception):  # noqa: B017, PT011  # any error; the use case fails closed
            PostgresSystemSettings(engine).get("answer_provider")
    finally:
        engine.dispose()
