"""Users, usernames, passwords and the authenticated Principal."""

import re
from dataclasses import dataclass, field
from uuid import UUID

from intellidoc_platform.domain.errors import InvalidValue

USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 64
# ASCII only, so that the case-insensitive comparison is the same in Python and PostgreSQL.
_USERNAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 256


@dataclass(frozen=True, eq=False)
class Username:
    """A username as entered; compared case-insensitively.

    3-64 characters: ASCII letters, digits, ``.``, ``_`` and ``-``, starting with a letter or digit.
    """

    value: str

    def __post_init__(self) -> None:
        if not USERNAME_MIN_LENGTH <= len(self.value) <= USERNAME_MAX_LENGTH:
            raise InvalidValue(
                f"A username has {USERNAME_MIN_LENGTH} to {USERNAME_MAX_LENGTH} characters."
            )
        if not _USERNAME_PATTERN.fullmatch(self.value):
            raise InvalidValue(
                "A username contains only ASCII letters, digits, '.', '_' and '-', "
                "and starts with a letter or digit."
            )

    @property
    def normalized(self) -> str:
        """The form used for uniqueness and login."""
        return self.value.lower()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Username) and self.normalized == other.normalized

    def __hash__(self) -> int:
        return hash(self.normalized)

    def __str__(self) -> str:
        return self.value


def validate_password(password: str) -> None:
    """Raise ``InvalidValue`` if the password does not meet the length rules."""
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise InvalidValue(
            f"A password has {PASSWORD_MIN_LENGTH} to {PASSWORD_MAX_LENGTH} characters."
        )


@dataclass
class User:
    """A user account. Users are never deleted, only deactivated (REQ-USR-3)."""

    id: UUID
    username: Username
    password_hash: str = field(repr=False)
    active: bool = True
    is_global_admin: bool = False
    # Incremented whenever all existing tokens of the user must become invalid (ADR-0004).
    token_version: int = 0

    @property
    def is_active_global_admin(self) -> bool:
        return self.active and self.is_global_admin

    def deactivate(self) -> None:
        """Deactivate the user and invalidate all of their tokens (REQ-USR-4)."""
        if self.active:
            self.active = False
            self.token_version += 1

    def accepts_token_version(self, version: int) -> bool:
        """Whether a token issued with ``version`` is still valid for this user (ADR-0004)."""
        return self.active and version == self.token_version


@dataclass(frozen=True)
class Principal:
    """An authenticated user, built on every request from the current user record."""

    user_id: UUID
    username: str
    is_global_admin: bool

    @classmethod
    def from_user(cls, user: User) -> "Principal":
        return cls(
            user_id=user.id, username=user.username.value, is_global_admin=user.is_global_admin
        )
