from uuid import uuid4

import pytest
from sqlalchemy import Engine

from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.adapters.outbound.memory.objects import InMemoryObjectStore
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import PostgresUnitOfWork
from intellidoc_platform.adapters.outbound.storage.s3 import S3ObjectStore
from intellidoc_platform.application.ports import ObjectStore, UnitOfWork, UnitOfWorkFactory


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


@pytest.fixture(params=["memory", pytest.param("s3", marks=pytest.mark.s3)])
def object_store(request: pytest.FixtureRequest) -> ObjectStore:
    """The ObjectStore port, once per adapter; the S3 variant gets a fresh bucket."""
    if request.param == "memory":
        return InMemoryObjectStore()
    settings: dict[str, str] = request.getfixturevalue("s3_settings")
    store = S3ObjectStore(**settings, bucket=f"contract-{uuid4().hex[:16]}")
    store.ensure_bucket()
    return store
