"""User management by a Global Admin (US-2)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import (
    UserCreate,
    UserListResponse,
    UserResponse,
    UserUpdate,
)

router = APIRouter(prefix="/users", tags=["users"])

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a user (Global Admin)",
    responses=error_responses(401, 403, 409, 422),
)
def create_user(
    body: UserCreate,
    principal: CurrentPrincipal,
    services: Services,
    request: Request,
    response: Response,
) -> UserResponse:
    """REQ-USR-2. Returns 409 if the username is taken (case-insensitive)."""
    user = services.users.create(
        principal,
        username=body.username,
        password=body.password,
        is_global_admin=body.is_global_admin,
    )
    response.headers["Location"] = request.url_for("read_user", user_id=user.id).path
    return UserResponse.from_user(user)


@router.get(
    "",
    summary="List users (Global Admin)",
    responses=error_responses(401, 403, 422),
)
def list_users(
    principal: CurrentPrincipal,
    services: Services,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> UserListResponse:
    """All users, active and inactive, ordered by username."""
    page = services.users.list_page(principal, offset=offset, limit=limit)
    return UserListResponse(
        items=[UserResponse.from_user(u) for u in page.items],
        total=page.total,
        offset=page.offset,
        limit=page.limit,
    )


@router.get(
    "/me",
    summary="The authenticated user",
    responses=error_responses(401),
)
def read_current_user(principal: CurrentPrincipal, services: Services) -> UserResponse:
    """Any authenticated user may read their own account."""
    return UserResponse.from_user(services.users.get_own(principal))


@router.get(
    "/{user_id}",
    summary="Read a user (Global Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def read_user(user_id: UUID, principal: CurrentPrincipal, services: Services) -> UserResponse:
    return UserResponse.from_user(services.users.get(principal, user_id))


@router.patch(
    "/{user_id}",
    summary="Update a user (Global Admin)",
    responses=error_responses(401, 403, 404, 409, 422),
)
def update_user(
    user_id: UUID, body: UserUpdate, principal: CurrentPrincipal, services: Services
) -> UserResponse:
    """Rename a user or change the Global Admin flag.

    Returns 409 if the username is taken, or if the change would leave no active Global Admin.
    """
    user = services.users.update(
        principal, user_id, username=body.username, is_global_admin=body.is_global_admin
    )
    return UserResponse.from_user(user)


@router.post(
    "/{user_id}/deactivate",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Deactivate a user (Global Admin)",
    responses=error_responses(401, 403, 404, 409, 422),
)
def deactivate_user(user_id: UUID, principal: CurrentPrincipal, services: Services) -> None:
    """REQ-USR-3, REQ-USR-4. The user's tokens are rejected from the next request on.

    Returns 409 for the last active Global Admin (AC-2.4). Deactivating an inactive user
    changes nothing.
    """
    services.users.deactivate(principal, user_id)
