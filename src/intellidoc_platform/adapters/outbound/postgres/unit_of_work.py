"""Metadata store in PostgreSQL (ADR-0009), via SQLAlchemy Core."""

import logging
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
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from intellidoc_platform.adapters.outbound.postgres.tables import USERNAME_UNIQUE_INDEX, users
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


class PostgresUnitOfWork:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._connection: Connection | None = None
        self._users: PostgresUserRepository | None = None

    @property
    def users(self) -> PostgresUserRepository:
        if self._users is None:
            raise RuntimeError("The unit of work is not active.")
        return self._users

    def __enter__(self) -> Self:
        self._connection = self._engine.connect()
        self._connection.begin()
        self._users = PostgresUserRepository(self._connection)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._connection is not None:
            self._connection.rollback()
            self._connection.close()
        self._connection = None
        self._users = None

    def commit(self) -> None:
        if self._connection is None:
            raise RuntimeError("The unit of work is not active.")
        self._connection.commit()
