"""Repositories, repository roles and memberships (requirements.md §2, US-3, US-4)."""

import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from intellidoc_platform.domain.errors import InvalidValue

REPOSITORY_NAME_MAX_LENGTH = 100


class Role(StrEnum):
    """A repository role. Roles are hierarchical: Reader ⊂ Contributor ⊂ Repo Admin."""

    READER = "reader"
    CONTRIBUTOR = "contributor"
    REPO_ADMIN = "repo_admin"

    @property
    def rank(self) -> int:
        return _RANK[self]

    def includes(self, other: "Role") -> bool:
        """Whether this role has all permissions of ``other``."""
        return self.rank >= other.rank


_RANK = {Role.READER: 1, Role.CONTRIBUTOR: 2, Role.REPO_ADMIN: 3}


@dataclass(frozen=True, eq=False)
class RepositoryName:
    """A repository name; names of active repositories are unique case-insensitively (REQ-REP-1).

    Surrounding whitespace is removed; 1-100 characters without control characters remain.
    """

    value: str

    def __post_init__(self) -> None:
        stripped = self.value.strip()
        if not 1 <= len(stripped) <= REPOSITORY_NAME_MAX_LENGTH:
            raise InvalidValue(
                f"A repository name has 1 to {REPOSITORY_NAME_MAX_LENGTH} characters."
            )
        if any(unicodedata.category(c).startswith("C") for c in stripped):
            raise InvalidValue("A repository name contains no control characters.")
        object.__setattr__(self, "value", stripped)

    @property
    def normalized(self) -> str:
        """The form used for uniqueness; matches ``lower(name)`` in PostgreSQL."""
        return self.value.lower()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, RepositoryName) and self.normalized == other.normalized

    def __hash__(self) -> int:
        return hash(self.normalized)

    def __str__(self) -> str:
        return self.value


@dataclass
class Repository:
    """A named container of documents and the unit of access control.

    Deactivation (REQ-REP-4) is a Should; until then every repository stays active.
    """

    id: UUID
    name: RepositoryName
    active: bool = True
    default_template_id: UUID | None = None
    """One of the repository's available extraction templates (REQ-EXT-3), or none."""


@dataclass(frozen=True)
class Member:
    """A user's role in one repository, with the user's current name and state."""

    user_id: UUID
    username: str
    user_active: bool
    role: Role
