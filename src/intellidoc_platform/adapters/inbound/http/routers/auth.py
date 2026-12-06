from typing import Annotated

from fastapi import APIRouter, Form

from intellidoc_platform.adapters.inbound.http.dependencies import Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import TokenResponse
from intellidoc_platform.domain.users import PASSWORD_MAX_LENGTH, USERNAME_MAX_LENGTH

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/token",
    summary="Log in with username and password",
    responses=error_responses(401, 422),
)
def login(
    services: Services,
    username: Annotated[str, Form(max_length=USERNAME_MAX_LENGTH)],
    password: Annotated[str, Form(max_length=PASSWORD_MAX_LENGTH)],
) -> TokenResponse:
    """Returns a bearer token (REQ-AUT-1); form fields as in the OAuth2 password flow.

    Every failed login returns the same 401 response, whether the username is unknown, the user
    is inactive or the password is wrong (ADR-0004).
    """
    issued = services.login.login(username, password)
    now = services.clock.now()
    return TokenResponse(
        access_token=issued.access_token,
        expires_in=max(0, int((issued.expires_at - now).total_seconds())),
    )
