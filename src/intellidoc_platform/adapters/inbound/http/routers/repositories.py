"""Repositories (US-3) and their members (US-4)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Request, Response, status

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.pagination import DEFAULT_PAGE_SIZE, Limit, Offset
from intellidoc_platform.adapters.inbound.http.schemas import (
    MemberListResponse,
    MemberResponse,
    MemberRoleUpdate,
    RepositoryCreate,
    RepositoryListResponse,
    RepositoryResponse,
    RepositoryUpdate,
)
from intellidoc_platform.domain.users import USERNAME_MAX_LENGTH

router = APIRouter(prefix="/repositories", tags=["repositories"])

Username = Annotated[
    str, Path(max_length=USERNAME_MAX_LENGTH, description="Matched case-insensitively")
]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a repository (Global Admin)",
    responses=error_responses(401, 403, 409, 422),
)
def create_repository(
    body: RepositoryCreate,
    principal: CurrentPrincipal,
    services: Services,
    request: Request,
    response: Response,
) -> RepositoryResponse:
    """REQ-REP-1. Returns 409 if an active repository has the name (case-insensitive)."""
    view = services.repositories.create(principal, name=body.name)
    response.headers["Location"] = request.url_for(
        "read_repository", repository_id=view.repository.id
    ).path
    return RepositoryResponse.from_view(view)


@router.get(
    "",
    summary="List the caller's repositories",
    responses=error_responses(401, 422),
)
def list_repositories(
    principal: CurrentPrincipal,
    services: Services,
    offset: Offset = 0,
    limit: Limit = DEFAULT_PAGE_SIZE,
) -> RepositoryListResponse:
    """Active repositories in which the caller holds a role; for a Global Admin all active
    repositories (REQ-REP-3). Ordered by name.
    """
    page = services.repositories.list_page(principal, offset=offset, limit=limit)
    return RepositoryListResponse(
        items=[RepositoryResponse.from_view(v) for v in page.items],
        total=page.total,
        offset=page.offset,
        limit=page.limit,
    )


@router.get(
    "/{repository_id}",
    summary="Read a repository (members)",
    responses=error_responses(401, 404, 422),
)
def read_repository(
    repository_id: UUID, principal: CurrentPrincipal, services: Services
) -> RepositoryResponse:
    """REQ-REP-2. Returns 404 if the caller holds no role in the repository (REQ-ACL-3)."""
    return RepositoryResponse.from_view(services.repositories.get(principal, repository_id))


@router.patch(
    "/{repository_id}",
    summary="Rename a repository (Repo Admin)",
    responses=error_responses(401, 403, 404, 409, 422),
)
def rename_repository(
    repository_id: UUID, body: RepositoryUpdate, principal: CurrentPrincipal, services: Services
) -> RepositoryResponse:
    """REQ-REP-2. Returns 409 if another active repository has the name."""
    view = services.repositories.rename(principal, repository_id, name=body.name)
    return RepositoryResponse.from_view(view)


@router.get(
    "/{repository_id}/members",
    summary="List the members of a repository (Repo Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def list_members(
    repository_id: UUID,
    principal: CurrentPrincipal,
    services: Services,
    offset: Offset = 0,
    limit: Limit = DEFAULT_PAGE_SIZE,
) -> MemberListResponse:
    """Each member with exactly one role, ordered by username (REQ-ACL-2, AC-4.4)."""
    page = services.repositories.list_members(principal, repository_id, offset=offset, limit=limit)
    return MemberListResponse(
        items=[MemberResponse.from_member(m) for m in page.items],
        total=page.total,
        offset=page.offset,
        limit=page.limit,
    )


@router.put(
    "/{repository_id}/members/{username}",
    summary="Grant or change a member's role (Repo Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def set_member_role(
    repository_id: UUID,
    username: Username,
    body: MemberRoleUpdate,
    principal: CurrentPrincipal,
    services: Services,
) -> MemberResponse:
    """REQ-ACL-1, REQ-ACL-2. A Repo Admin grants and changes Contributor and Reader roles; only
    a Global Admin appoints Repo Admins or changes their role (403 otherwise).
    Returns 404 for an unknown or inactive username.
    """
    member = services.repositories.set_member_role(
        principal, repository_id, username=username, role=body.role
    )
    return MemberResponse.from_member(member)


@router.delete(
    "/{repository_id}/members/{username}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a member's role (Repo Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def revoke_member(
    repository_id: UUID,
    username: Username,
    principal: CurrentPrincipal,
    services: Services,
) -> None:
    """REQ-ACL-2. Takes effect with the next request (REQ-ACL-6). Only a Global Admin revokes a
    Repo Admin's role. Returns 404 if the user holds no role in the repository.
    """
    services.repositories.revoke_member(principal, repository_id, username=username)
