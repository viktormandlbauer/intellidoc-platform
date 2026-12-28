"""Metadata store in PostgreSQL (ADR-0009), via SQLAlchemy Core."""

import logging
from collections.abc import Collection
from types import TracebackType
from typing import Self
from uuid import UUID

from sqlalchemy import (
    Connection,
    Engine,
    Insert,
    Row,
    Update,
    create_engine,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError, SQLAlchemyError

from intellidoc_platform.adapters.outbound.postgres.documents import (
    PostgresChunkRepository,
    PostgresContextRepository,
    PostgresDocumentRepository,
    PostgresMembershipRepository,
    PostgresOutboxRepository,
    PostgresRepositoryCatalog,
)
from intellidoc_platform.adapters.outbound.postgres.extraction import (
    PostgresExtractionRepository,
    PostgresTemplateRepository,
)
from intellidoc_platform.adapters.outbound.postgres.tables import USERNAME_UNIQUE_INDEX, users
from intellidoc_platform.application.ports import CommitOutcomeUnknown
from intellidoc_platform.domain.errors import UsernameTaken
from intellidoc_platform.domain.users import User, Username

# Key of the transaction-level advisory lock that serializes changes to the set of Global Admins.
GLOBAL_ADMIN_LOCK_KEY = 0x1D0C_0001


logger = logging.getLogger(__name__)

# Seconds to wait for a new database connection, so an unreachable database fails requests and
# the health check quickly instead of hanging.
CONNECT_TIMEOUT_SECONDS = 3


def create_database_engine(url: str) -> Engine:
    return create_engine(
        url, pool_pre_ping=True, connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS}
    )


class PostgresHealthProbe:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def check(self) -> bool:
        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError as error:
            # Only the error type: messages can contain connection details.
            logger.warning("Database health check failed: %s", type(error).__name__)
            return False
        return True


def _to_user(row: Row[UUID, str, str, bool, bool, int]) -> User:
    return User(
        id=row.id,
        username=Username(row.username),
        password_hash=row.password_hash,
        active=row.active,
        is_global_admin=row.is_global_admin,
        token_version=row.token_version,
    )


def _values(user: User) -> dict[str, object]:
    return {
        "username": user.username.value,
        "password_hash": user.password_hash,
        "active": user.active,
        "is_global_admin": user.is_global_admin,
        "token_version": user.token_version,
    }


_COLUMNS = (
    users.c.id,
    users.c.username,
    users.c.password_hash,
    users.c.active,
    users.c.is_global_admin,
    users.c.token_version,
)


class PostgresUserRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def get(self, user_id: UUID) -> User | None:
        row = self._connection.execute(select(*_COLUMNS).where(users.c.id == user_id)).one_or_none()
        return _to_user(row) if row else None

    def get_by_username(self, username: Username) -> User | None:
        query = select(*_COLUMNS).where(func.lower(users.c.username) == username.normalized)
        row = self._connection.execute(query).one_or_none()
        return _to_user(row) if row else None

    def list_page(self, *, offset: int, limit: int) -> list[User]:
        query = select(*_COLUMNS).order_by(func.lower(users.c.username)).offset(offset).limit(limit)
        return [_to_user(row) for row in self._connection.execute(query)]

    def count(self) -> int:
        return self._connection.execute(select(func.count()).select_from(users)).scalar_one()

    def get_usernames(self, user_ids: Collection[UUID]) -> dict[UUID, str]:
        if not user_ids:
            return {}
        query = select(users.c.id, users.c.username).where(users.c.id.in_(list(user_ids)))
        return {row.id: row.username for row in self._connection.execute(query)}

    def add(self, user: User) -> None:
        self._write(insert(users).values(id=user.id, **_values(user)))

    def update(self, user: User) -> None:
        self._write(update(users).where(users.c.id == user.id).values(**_values(user)))

    def lock_global_admins(self) -> int:
        self._connection.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": GLOBAL_ADMIN_LOCK_KEY}
        )
        query = (
            select(func.count())
            .select_from(users)
            .where(users.c.active.is_(True), users.c.is_global_admin.is_(True))
        )
        return self._connection.execute(query).scalar_one()

    def _write(self, statement: Insert | Update) -> None:
        try:
            # A savepoint keeps the transaction usable after a unique violation.
            with self._connection.begin_nested():
                self._connection.execute(statement)
        except IntegrityError as error:
            if USERNAME_UNIQUE_INDEX in str(error.orig):
                raise UsernameTaken() from None
            raise


class _Repositories:
    """The repositories of one unit of work, all on its connection."""

    def __init__(self, connection: Connection) -> None:
        self.users = PostgresUserRepository(connection)
        self.repositories = PostgresRepositoryCatalog(connection)
        self.memberships = PostgresMembershipRepository(connection)
        self.documents = PostgresDocumentRepository(connection)
        self.outbox = PostgresOutboxRepository(connection)
        self.chunks = PostgresChunkRepository(connection)
        self.contexts = PostgresContextRepository(connection)
        self.templates = PostgresTemplateRepository(connection)
        self.extractions = PostgresExtractionRepository(connection)


class PostgresUnitOfWork:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._connection: Connection | None = None
        self._repos: _Repositories | None = None
        self._transaction_id: str | None = None

    @property
    def users(self) -> PostgresUserRepository:
        return self._active().users

    @property
    def repositories(self) -> PostgresRepositoryCatalog:
        return self._active().repositories

    @property
    def memberships(self) -> PostgresMembershipRepository:
        return self._active().memberships

    @property
    def documents(self) -> PostgresDocumentRepository:
        return self._active().documents

    @property
    def outbox(self) -> PostgresOutboxRepository:
        return self._active().outbox

    @property
    def chunks(self) -> PostgresChunkRepository:
        return self._active().chunks

    @property
    def contexts(self) -> PostgresContextRepository:
        return self._active().contexts

    @property
    def templates(self) -> PostgresTemplateRepository:
        return self._active().templates

    @property
    def extractions(self) -> PostgresExtractionRepository:
        return self._active().extractions

    def _active(self) -> _Repositories:
        if self._repos is None:
            raise RuntimeError("The unit of work is not active.")
        return self._repos

    def __enter__(self) -> Self:
        self._connection = self._engine.connect()
        self._connection.begin()
        self._repos = _Repositories(self._connection)
        self._transaction_id = None
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._connection is not None:
            try:
                self._connection.rollback()
            finally:
                self._connection.close()
        self._connection = None
        self._repos = None

    def transaction_id(self) -> str:
        if self._connection is None:
            raise RuntimeError("The unit of work is not active.")
        if self._transaction_id is None:
            self._transaction_id = str(
                self._connection.execute(text("SELECT pg_current_xact_id()")).scalar_one()
            )
        return self._transaction_id

    def limit_statements(self, seconds: float) -> None:
        if self._connection is None:
            raise RuntimeError("The unit of work is not active.")
        milliseconds = max(1, int(seconds * 1000))
        # Local to the transaction; SET does not take bind parameters, set_config does.
        self._connection.execute(
            text("SELECT set_config('statement_timeout', :value, true)"),
            {"value": str(milliseconds)},
        )

    def commit(self) -> None:
        if self._connection is None:
            raise RuntimeError("The unit of work is not active.")
        try:
            self._connection.commit()
        except DBAPIError as error:
            # A lost connection leaves the outcome open: the server may have committed, or may
            # still commit. Errors the server reported mean the transaction rolled back.
            lost = error.connection_invalidated or isinstance(error, OperationalError)
            if self._transaction_id is not None and lost:
                logger.warning("Connection lost while committing: %s", type(error).__name__)
                raise CommitOutcomeUnknown(self._transaction_id) from None
            raise
