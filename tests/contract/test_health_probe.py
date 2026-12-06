"""Contract of the HealthProbe port."""

import time

import pytest
from sqlalchemy import Engine

from intellidoc_platform.adapters.outbound.memory.health import InMemoryHealthProbe
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import (
    CONNECT_TIMEOUT_SECONDS,
    PostgresHealthProbe,
    create_database_engine,
)
from intellidoc_platform.application.ports import HealthProbe


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.postgres)])
def reachable(request: pytest.FixtureRequest) -> HealthProbe:
    if request.param == "memory":
        return InMemoryHealthProbe()
    engine: Engine = request.getfixturevalue("postgres_engine")
    return PostgresHealthProbe(engine)


def test_reachable_store_is_healthy(reachable: HealthProbe) -> None:
    assert reachable.check()


def test_unreachable_store_is_unhealthy_without_raising() -> None:
    assert not InMemoryHealthProbe(healthy=False).check()

    # Nothing listens on port 1; the check must fail within the connect timeout.
    engine = create_database_engine("postgresql+psycopg://nobody:none@127.0.0.1:1/none")
    started = time.monotonic()
    try:
        assert not PostgresHealthProbe(engine).check()
    finally:
        engine.dispose()
    assert time.monotonic() - started < CONNECT_TIMEOUT_SECONDS + 2
