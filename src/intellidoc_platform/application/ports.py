"""Ports: the interfaces the use cases need from infrastructure (ADR-0002).

Every port has an adapter in ``adapters/outbound`` and a contract test suite in ``tests/contract``.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from intellidoc_platform.domain.users import Principal, User, Username


class Clock(Protocol):
    def now(self) -> datetime:
        """The current time as a timezone-aware UTC datetime."""
        ...


class HealthProbe(Protocol):
    def check(self) -> bool:
        """Whether the metadata store answers a trivial query; never raises."""
        ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str:
        """A salted hash of ``password`` with a deliberately slow algorithm (NFR-4)."""
        ...

    def verify(self, password_hash: str, password: str) -> bool:
        """Whether ``password`` matches ``password_hash``; ``False`` for a malformed hash."""
        ...


@dataclass(frozen=True)
class IssuedToken:
    access_token: str
    expires_at: datetime


class TokenIssuer(Protocol):
    def issue(self, user: User) -> IssuedToken:
        """A signed access token for ``user`` that expires after the configured lifetime."""
        ...


class Authenticator(Protocol):
    def authenticate(self, credential: str) -> Principal:
        """Turn a request credential into a Principal, checking the current user record.

        Raises ``AuthenticationFailed`` if the credential is invalid or expired, or if its user
        no longer exists, is inactive or has a newer token version (ADR-0004).
        """
        ...


class UserRepository(Protocol):
    def get(self, user_id: UUID) -> User | None: ...

    def get_by_username(self, username: Username) -> User | None:
        """The user whose username equals ``username`` case-insensitively."""
        ...

    def list_page(self, *, offset: int, limit: int) -> list[User]:
        """Users ordered by username (case-insensitive)."""
        ...

    def count(self) -> int: ...

    def add(self, user: User) -> None:
        """Raises ``UsernameTaken`` if the username is taken (case-insensitive)."""
        ...

    def update(self, user: User) -> None:
        """Store all fields of ``user``. Raises ``UsernameTaken`` if the new username is taken."""
        ...

    def lock_global_admins(self) -> int:
        """Serialize changes to the set of Global Admins until the unit of work ends.

        Returns the number of active Global Admins as committed after the lock was acquired.
        Every change that could remove an active Global Admin, and the bootstrap, call this
        first, so concurrent requests cannot remove the last one (REQ-USR-3).
        """
        ...


class UnitOfWork(Protocol):
    """One transaction over the metadata store (ADR-0002's ``MetadataRepository``).

    Changes become visible to others only on ``commit``; leaving the context without committing
    rolls them back. Reads see what other units of work have committed (read committed).
    """

    @property
    def users(self) -> UserRepository: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...


type UnitOfWorkFactory = Callable[[], UnitOfWork]
