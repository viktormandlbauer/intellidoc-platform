"""The FastAPI application; publishes ``/openapi.json`` and Swagger UI at ``/docs`` (NFR-8)."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI

from intellidoc_platform.adapters.inbound.http.dependencies import ApiServices
from intellidoc_platform.adapters.inbound.http.errors import install_error_handlers
from intellidoc_platform.adapters.inbound.http.routers import auth, health, users

API_TITLE = "IntelliDoc Platform API"


def create_app(services: ApiServices, *, on_shutdown: Callable[[], None] | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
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
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    return app
