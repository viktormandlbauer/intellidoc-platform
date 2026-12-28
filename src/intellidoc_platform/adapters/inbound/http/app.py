"""The FastAPI application; routes under ``API_PREFIX``, ``/openapi.json`` and ``/docs`` (NFR-8)."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI

from intellidoc_platform.adapters.inbound.http.dependencies import ApiServices
from intellidoc_platform.adapters.inbound.http.errors import install_error_handlers
from intellidoc_platform.adapters.inbound.http.paths import API_PREFIX
from intellidoc_platform.adapters.inbound.http.routers import (
    answers,
    auth,
    contexts,
    documents,
    extraction,
    health,
    maps,
    repositories,
    search,
    settings,
    templates,
    users,
)

API_TITLE = "IntelliDoc Platform API"


def create_app(
    services: ApiServices,
    *,
    on_startup: Callable[[], None] | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if on_startup is not None:
            on_startup()
        yield
        if on_shutdown is not None:
            on_shutdown()

    app = FastAPI(
        title=API_TITLE,
        version=version("intellidoc-platform"),
        description=(
            "Permission-filtered hybrid PDF search and sourced answers. "
            "Every error response uses the `ErrorResponse` format with `code` and `message`."
        ),
        lifespan=lifespan,
    )
    app.state.services = services
    install_error_handlers(app)
    for router in (
        health.router,
        auth.router,
        users.router,
        repositories.router,
        documents.repository_documents,
        documents.router,
        search.router,
        answers.router,
        contexts.router,
        maps.router,
        templates.router,
        templates.repository_templates,
        extraction.router,
        settings.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app
