"""Services the routers use, and authentication of the request (REQ-AUT-2)."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from starlette.concurrency import run_in_threadpool

from intellidoc_platform.adapters.inbound.http.paths import API_PREFIX
from intellidoc_platform.application.answers import QuestionAnswering
from intellidoc_platform.application.auth import Login
from intellidoc_platform.application.contexts import ContextManagement
from intellidoc_platform.application.documents import DocumentManagement
from intellidoc_platform.application.extraction import DocumentFields
from intellidoc_platform.application.maps import PassageMapping
from intellidoc_platform.application.ports import Authenticator, Clock, HealthProbe
from intellidoc_platform.application.providers import ProviderSettings
from intellidoc_platform.application.repositories import RepositoryManagement
from intellidoc_platform.application.search import DocumentSearch
from intellidoc_platform.application.templates import TemplateManagement
from intellidoc_platform.application.users import UserManagement
from intellidoc_platform.domain.errors import AuthenticationFailed
from intellidoc_platform.domain.users import Principal


@dataclass(frozen=True)
class ApiServices:
    """The use cases and ports the HTTP adapter needs; wired in ``bootstrap.api``."""

    authenticator: Authenticator
    clock: Clock
    health: HealthProbe
    login: Login
    users: UserManagement
    repositories: RepositoryManagement
    documents: DocumentManagement
    search: DocumentSearch
    answers: QuestionAnswering
    answer_provider: ProviderSettings
    extraction_provider: ProviderSettings
    contexts: ContextManagement
    maps: PassageMapping
    templates: TemplateManagement
    fields: DocumentFields
    # Directory for temporary upload files; None for the system default (ADR-0012).
    upload_temp_dir: str | None = None


def get_services(request: Request) -> ApiServices:
    services: ApiServices = request.app.state.services
    return services


Services = Annotated[ApiServices, Depends(get_services)]

# Relative to Swagger UI at /docs, so "Authorize" also works behind a reverse-proxy path prefix.
_bearer = OAuth2PasswordBearer(tokenUrl=f"{API_PREFIX.lstrip('/')}/auth/token", auto_error=False)


def get_principal(services: Services, token: Annotated[str | None, Depends(_bearer)]) -> Principal:
    if not token:
        raise AuthenticationFailed()
    return services.authenticator.authenticate(token)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


async def ensure_authenticated(request: Request) -> None:
    """Raise ``AuthenticationFailed`` unless the request carries a valid credential.

    For error paths that run before the route's dependencies, so the authentication dependency
    has not run yet.
    """
    token = await _bearer(request)
    await run_in_threadpool(get_principal, get_services(request), token)
