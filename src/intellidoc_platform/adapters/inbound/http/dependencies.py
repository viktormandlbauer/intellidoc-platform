"""Services the routers use, and authentication of the request (REQ-AUT-2)."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer

from intellidoc_platform.application.auth import Login
from intellidoc_platform.application.ports import Authenticator, Clock
from intellidoc_platform.application.users import UserManagement
from intellidoc_platform.domain.errors import AuthenticationFailed
from intellidoc_platform.domain.users import Principal


@dataclass(frozen=True)
class ApiServices:
    """The use cases and ports the HTTP adapter needs; wired in ``bootstrap.api``."""

    authenticator: Authenticator
    clock: Clock
    login: Login
    users: UserManagement


def get_services(request: Request) -> ApiServices:
    services: ApiServices = request.app.state.services
    return services


Services = Annotated[ApiServices, Depends(get_services)]

# Relative token URL, so Swagger UI's "Authorize" also works behind a path prefix.
_bearer = OAuth2PasswordBearer(tokenUrl="auth/token", auto_error=False)


def get_principal(services: Services, token: Annotated[str | None, Depends(_bearer)]) -> Principal:
    if not token:
        raise AuthenticationFailed()
    return services.authenticator.authenticate(token)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
