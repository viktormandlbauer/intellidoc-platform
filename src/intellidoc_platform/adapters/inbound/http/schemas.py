"""Request and response bodies. Never include password hashes or token versions."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from intellidoc_platform.application.documents import DocumentView
from intellidoc_platform.application.repositories import RepositoryView
from intellidoc_platform.domain.documents import ProcessingStatus
from intellidoc_platform.domain.repositories import REPOSITORY_NAME_MAX_LENGTH, Member, Role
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


class RepositoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=REPOSITORY_NAME_MAX_LENGTH,
        description="Unique among active repositories, case-insensitively",
        examples=["Legal"],
    )


class RepositoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=REPOSITORY_NAME_MAX_LENGTH, examples=["Legal"])


class RepositoryResponse(BaseModel):
    id: UUID
    name: str
    role: Role = Field(
        description="The caller's role in the repository; a Global Admin acts as repo_admin"
    )

    @classmethod
    def from_view(cls, view: RepositoryView) -> "RepositoryResponse":
        return cls(id=view.repository.id, name=view.repository.name.value, role=view.role)


class RepositoryListResponse(BaseModel):
    items: list[RepositoryResponse]
    total: int = Field(description="Number of repositories in all pages")
    offset: int
    limit: int


class MemberRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role = Field(
        description="repo_admin can be assigned only by a Global Admin", examples=["reader"]
    )


class MemberResponse(BaseModel):
    user_id: UUID
    username: str
    user_active: bool = Field(description="Inactive users keep their role but cannot log in")
    role: Role

    @classmethod
    def from_member(cls, member: Member) -> "MemberResponse":
        return cls(
            user_id=member.user_id,
            username=member.username,
            user_active=member.user_active,
            role=member.role,
        )


class MemberListResponse(BaseModel):
    items: list[MemberResponse]
    total: int = Field(description="Number of members in all pages")
    offset: int
    limit: int


class UploaderResponse(BaseModel):
    id: UUID
    username: str


class DocumentResponse(BaseModel):
    id: UUID
    repository_id: UUID
    name: str = Field(description="The uploaded file name, without path components")
    size_bytes: int
    sha256: str = Field(description="SHA-256 checksum of the original, lowercase hexadecimal")
    uploader: UploaderResponse
    uploaded_at: datetime
    status: ProcessingStatus = Field(description="Processing status (REQ-ING-2)")

    @classmethod
    def from_view(cls, view: DocumentView) -> "DocumentResponse":
        document = view.document
        return cls(
            id=document.id,
            repository_id=document.repository_id,
            name=document.name,
            size_bytes=document.size_bytes,
            sha256=document.sha256,
            uploader=UploaderResponse(id=document.uploader_id, username=view.uploader_username),
            uploaded_at=document.uploaded_at,
            status=document.processing_status,
        )


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    total: int = Field(description="Number of active documents in all pages")
    offset: int
    limit: int
