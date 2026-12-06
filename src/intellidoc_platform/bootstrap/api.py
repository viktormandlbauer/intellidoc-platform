"""Composition root of the API process.

Run with ``uvicorn --factory intellidoc_platform.bootstrap.api:create_app``.
"""

from datetime import timedelta

from fastapi import FastAPI

from intellidoc_platform.adapters.inbound.http.app import create_app as create_http_app
from intellidoc_platform.adapters.inbound.http.dependencies import ApiServices
from intellidoc_platform.adapters.outbound.auth.argon2_hasher import Argon2PasswordHasher
from intellidoc_platform.adapters.outbound.auth.jwt_tokens import JwtTokens
from intellidoc_platform.adapters.outbound.pdf.pdfium_validator import PdfiumValidator
from intellidoc_platform.adapters.outbound.postgres.documents import PostgresTransactionStatus
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import (
    PostgresHealthProbe,
    PostgresUnitOfWork,
    create_database_engine,
)
from intellidoc_platform.adapters.outbound.system.clock import SystemClock
from intellidoc_platform.application.auth import Login
from intellidoc_platform.application.documents import DocumentManagement
from intellidoc_platform.application.repositories import RepositoryManagement
from intellidoc_platform.application.users import UserManagement
from intellidoc_platform.bootstrap.config import ApiSettings, object_store
from intellidoc_platform.bootstrap.logs import configure_logging


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    settings = settings or ApiSettings()
    configure_logging(settings.log_level)

    engine = create_database_engine(settings.database_url.get_secret_value())

    def unit_of_work() -> PostgresUnitOfWork:
        return PostgresUnitOfWork(engine)

    clock = SystemClock()
    hasher = Argon2PasswordHasher()
    tokens = JwtTokens(
        secret=settings.jwt_secret.get_secret_value(),
        lifetime=timedelta(minutes=settings.token_lifetime_minutes),
        clock=clock,
        unit_of_work=unit_of_work,
    )
    services = ApiServices(
        authenticator=tokens,
        clock=clock,
        health=PostgresHealthProbe(engine),
        login=Login(unit_of_work, hasher, tokens),
        users=UserManagement(unit_of_work, hasher),
        repositories=RepositoryManagement(unit_of_work),
        documents=DocumentManagement(
            unit_of_work,
            object_store(settings),
            PdfiumValidator(),
            PostgresTransactionStatus(engine),
            clock,
            max_upload_bytes=settings.max_upload_bytes,
        ),
        upload_temp_dir=settings.upload_temp_dir,
    )
    return create_http_app(services, on_shutdown=engine.dispose)
