"""Request and response bodies. Never include password hashes or token versions."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from intellidoc_platform.domain.users import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    USERNAME_MAX_LENGTH,
    USERNAME_MIN_LENGTH,
    User,
)

_USERNAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
_USERNAME_DESCRIPTION = (
    "ASCII letters, digits, '.', '_' and '-', starting with a letter or digit; "
    "unique case-insensitively"
)


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105  # not a secret
    expires_in: int = Field(description="Seconds until the token expires")


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(
        min_length=USERNAME_MIN_LENGTH,
        max_length=USERNAME_MAX_LENGTH,
        pattern=_USERNAME_PATTERN,
        description=_USERNAME_DESCRIPTION,
        examples=["frank"],
    )
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    is_global_admin: bool = False


class UserUpdate(BaseModel):
    """Fields that are left out stay unchanged."""

    model_config = ConfigDict(extra="forbid")

    username: str | None = Field(
        default=None,
        min_length=USERNAME_MIN_LENGTH,
        max_length=USERNAME_MAX_LENGTH,
        pattern=_USERNAME_PATTERN,
        description=_USERNAME_DESCRIPTION,
    )
    is_global_admin: bool | None = None


class UserResponse(BaseModel):
    id: UUID
    username: str
    active: bool
    is_global_admin: bool

    @classmethod
    def from_user(cls, user: User) -> "UserResponse":
        return cls(
            id=user.id,
            username=user.username.value,
            active=user.active,
            is_global_admin=user.is_global_admin,
        )


class UserListResponse(BaseModel):
    items: list[UserResponse]
    total: int = Field(description="Number of users in all pages")
    offset: int
    limit: int
