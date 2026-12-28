"""Transaction behaviour that only the PostgreSQL adapter provides (ADR-0012, sequence §10).

The in-memory adapter simulates these cases with ``CommitFault`` in the unit tests.
"""

import threading
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text

from intellidoc_platform.adapters.outbound.memory.metadata import (
    InMemoryStore,
    InMemoryTransactionStatus,
)
from intellidoc_platform.adapters.outbound.postgres.documents import PostgresTransactionStatus
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import PostgresUnitOfWork
from intellidoc_platform.application.ports import (
    CommitOutcomeUnknown,
    TransactionOutcome,
    TransactionStatus,
    UnitOfWorkFactory,
)
from intellidoc_platform.domain.documents import Document
from intellidoc_platform.domain.repositories import Repository, RepositoryName
from tests.helpers import add_users, make_user


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.postgres)])
def transactions(
    request: pytest.FixtureRequest,
) -> tuple[UnitOfWorkFactory, TransactionStatus]:
    """The UnitOfWork and TransactionStatus ports of one adapter."""
    if request.param == "memory":
        store = InMemoryStore()
        return store.unit_of_work, InMemoryTransactionStatus(store)
    engine: Engine = request.getfixturevalue("clean_postgres")
    return (lambda: PostgresUnitOfWork(engine)), PostgresTransactionStatus(engine)


def test_transaction_status_reports_committed_and_aborted(
    transactions: tuple[UnitOfWorkFactory, TransactionStatus],
) -> None:
    unit_of_work, status = transactions

    with unit_of_work() as uow:
        uow.users.add(make_user("bob"))
        committed = uow.transaction_id()
        uow.commit()
    with unit_of_work() as uow:
        uow.users.add(make_user("carol"))
        aborted = uow.transaction_id()

    assert status.outcome(committed) is TransactionOutcome.COMMITTED
    assert status.outcome(aborted) is TransactionOutcome.ABORTED


def test_transaction_status_reports_a_running_transaction_as_in_progress(
    transactions: tuple[UnitOfWorkFactory, TransactionStatus],
) -> None:
    unit_of_work, status = transactions

    with unit_of_work() as uow:
        uow.users.add(make_user("bob"))
        running = uow.transaction_id()
        outcome = status.outcome(running)

    assert outcome is TransactionOutcome.IN_PROGRESS


@pytest.mark.postgres
def test_transaction_status_of_an_unreadable_id_is_unknown(clean_postgres: Engine) -> None:
    status = PostgresTransactionStatus(clean_postgres)

    assert status.outcome("not-a-transaction-id") is TransactionOutcome.UNKNOWN


@pytest.mark.postgres
def test_lost_connection_while_committing_raises_commit_outcome_unknown(
    clean_postgres: Engine,
) -> None:
    """The server ends the session before COMMIT; the outcome is then checked anew."""
    user = make_user("bob")

    with PostgresUnitOfWork(clean_postgres) as uow:
        uow.users.add(user)
        transaction_id = uow.transaction_id()
        pid = uow.users._connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        with clean_postgres.connect() as admin:
            admin.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        with pytest.raises(CommitOutcomeUnknown) as raised:
            uow.commit()

    assert raised.value.transaction_id == transaction_id
    status = PostgresTransactionStatus(clean_postgres)
    assert status.outcome(transaction_id) is TransactionOutcome.ABORTED
    with PostgresUnitOfWork(clean_postgres) as uow:
        assert uow.users.get(user.id) is None


@pytest.mark.postgres
def test_concurrent_deactivations_succeed_once(clean_postgres: Engine) -> None:
    def unit_of_work() -> PostgresUnitOfWork:
        return PostgresUnitOfWork(clean_postgres)

    bob = make_user("bob")
    add_users(unit_of_work, bob)
    repository = Repository(id=uuid4(), name=RepositoryName("Legal"))
    document = Document(
        id=uuid4(),
        repository_id=repository.id,
        uploader_id=bob.id,
        name="a.pdf",
        size_bytes=1,
        sha256="0" * 64,
        uploaded_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    with unit_of_work() as uow:
        uow.repositories.add(repository)
        uow.documents.add(document)
        uow.commit()
    barrier = threading.Barrier(2)
    results: list[bool] = []

    def deactivate() -> None:
        with unit_of_work() as uow:
            barrier.wait(5)
            result = uow.documents.deactivate(document.id)
            uow.commit()
        results.append(result)

    threads = [threading.Thread(target=deactivate) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert sorted(results) == [False, True]
