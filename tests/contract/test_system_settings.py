"""Contract of the SystemSettings port (diagrams/erd.md, ADR-0010): in memory and PostgreSQL."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from intellidoc_platform.adapters.outbound.memory.answers import InMemorySystemSettings
from intellidoc_platform.adapters.outbound.postgres.settings import PostgresSystemSettings
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import create_database_engine
from intellidoc_platform.application.ports import SystemSettings


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.postgres)])
def settings(request: pytest.FixtureRequest) -> SystemSettings:
    if request.param == "memory":
        return InMemorySystemSettings()
    engine: Engine = request.getfixturevalue("clean_postgres")
    return PostgresSystemSettings(engine)


def test_answers_use_the_local_model_after_installation(settings: SystemSettings) -> None:
    assert settings.get("answer_provider") == "local"


def test_an_unknown_setting_is_none(settings: SystemSettings) -> None:
    assert settings.get("no_such_setting") is None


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
def test_the_answer_provider_is_local_or_external(clean_postgres: Engine) -> None:
    with pytest.raises(IntegrityError), clean_postgres.begin() as connection:
        connection.execute(
            text("UPDATE system_settings SET value = 'other' WHERE name = 'answer_provider'")
        )


def test_an_unreachable_database_raises() -> None:
    # A closed port on the loopback interface: connecting fails at once.
    engine = create_database_engine("postgresql+psycopg://intellidoc:x@127.0.0.1:9/none")
    try:
        with pytest.raises(Exception):  # noqa: B017, PT011  # any error; the use case fails closed
            PostgresSystemSettings(engine).get("answer_provider")
    finally:
        engine.dispose()
