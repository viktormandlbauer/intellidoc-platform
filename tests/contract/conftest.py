import pytest
from sqlalchemy import Engine

from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import PostgresUnitOfWork
from intellidoc_platform.application.ports import UnitOfWork, UnitOfWorkFactory


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.postgres)])
def unit_of_work(request: pytest.FixtureRequest) -> UnitOfWorkFactory:
    """The UnitOfWork port, once per adapter."""
    if request.param == "memory":
        store = InMemoryStore()
        return store.unit_of_work
    engine: Engine = request.getfixturevalue("clean_postgres")

    def factory() -> UnitOfWork:
        return PostgresUnitOfWork(engine)

    return factory
