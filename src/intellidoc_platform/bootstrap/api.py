"""Composition root of the API process.

Run with ``uvicorn --factory intellidoc_platform.bootstrap.api:create_app``. Besides the HTTP API,
every API instance runs the outbox relay in background threads (ADR-0007).
"""

import threading
from datetime import timedelta

from fastapi import FastAPI

from intellidoc_platform.adapters.inbound.http.app import create_app as create_http_app
from intellidoc_platform.adapters.inbound.http.dependencies import ApiServices
from intellidoc_platform.adapters.outbound.auth.argon2_hasher import Argon2PasswordHasher
from intellidoc_platform.adapters.outbound.auth.jwt_tokens import JwtTokens
from intellidoc_platform.adapters.outbound.embedding.tei import TeiEmbedder
from intellidoc_platform.adapters.outbound.layout.umap_layout import UmapLayout
from intellidoc_platform.adapters.outbound.pdf.pdfium_validator import PdfiumValidator
from intellidoc_platform.adapters.outbound.postgres.documents import PostgresTransactionStatus
from intellidoc_platform.adapters.outbound.postgres.settings import PostgresSystemSettings
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import (
    PostgresHealthProbe,
    PostgresUnitOfWork,
    create_database_engine,
)
from intellidoc_platform.adapters.outbound.queue.rabbitmq import RabbitMqJobPublisher
from intellidoc_platform.adapters.outbound.search.postgres_index import PostgresSearchIndex
from intellidoc_platform.adapters.outbound.search.reranker import LocalReranker
from intellidoc_platform.adapters.outbound.system.clock import SystemClock
from intellidoc_platform.application.answers import QuestionAnswering
from intellidoc_platform.application.auth import Login
from intellidoc_platform.application.contexts import ContextManagement
from intellidoc_platform.application.documents import DocumentManagement
from intellidoc_platform.application.extraction import DocumentFields
from intellidoc_platform.application.maps import MapThresholds, PassageMapping
from intellidoc_platform.application.processing import OutboxRelay
from intellidoc_platform.application.providers import ProviderSettings
from intellidoc_platform.application.repositories import RepositoryManagement
from intellidoc_platform.application.search import DocumentSearch
from intellidoc_platform.application.templates import TemplateManagement
from intellidoc_platform.application.users import UserManagement
from intellidoc_platform.bootstrap.background import PeriodicTask
from intellidoc_platform.bootstrap.config import ApiSettings, broker, object_store
from intellidoc_platform.bootstrap.logs import configure_logging
from intellidoc_platform.bootstrap.providers import Purpose, connections, models
from intellidoc_platform.domain.providers import (
    ANSWER_PROVIDER_SETTING,
    EXTRACTION_PROVIDER_SETTING,
    ModelProvider,
)

# Seconds between deletions of published outbox rows older than the retention period.
OUTBOX_CLEANUP_SECONDS = 60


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
    embedder = TeiEmbedder(settings.embedding_url, model=settings.embedding_model)
    index = PostgresSearchIndex(
        engine, embedding_model=settings.embedding_model, ranking=settings.ranking()
    )
    search = DocumentSearch(
        unit_of_work,
        index,
        embedder,
        embedding_timeout=settings.search_embedding_timeout_seconds,
    )
    layout = UmapLayout()
    maps = PassageMapping(
        unit_of_work,
        index,
        embedder,
        layout,
        MapThresholds(search=settings.search_min_similarity, answer=settings.answer_min_similarity),
        embedding_timeout=settings.search_embedding_timeout_seconds,
        max_passages=settings.map_max_passages,
    )
    # Providers with a configured connection (ADR-0010, ADR-0021); a Global Admin chooses one per
    # purpose. The API calls only the answer models; the worker extracts.
    answer_models = models(settings, Purpose.ANSWERS)
    system_settings = PostgresSystemSettings(engine)
    answers = QuestionAnswering(
        search,
        system_settings,
        answer_models,
        settings.answer_limits(),
        reviewer=answer_models.get(ModelProvider.LOCAL) if settings.citation_review else None,
        reranker=LocalReranker(settings.reranker_path) if settings.reranker_enabled else None,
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
        search=search,
        answers=answers,
        answer_provider=ProviderSettings(
            system_settings,
            clock,
            connections(settings, Purpose.ANSWERS),
            setting=ANSWER_PROVIDER_SETTING,
            purpose="answers",
        ),
        extraction_provider=ProviderSettings(
            system_settings,
            clock,
            connections(settings, Purpose.EXTRACTION),
            setting=EXTRACTION_PROVIDER_SETTING,
            purpose="extraction",
        ),
        contexts=ContextManagement(unit_of_work, clock, answers),
        maps=maps,
        templates=TemplateManagement(unit_of_work, clock),
        fields=DocumentFields(
            unit_of_work,
            embedder,
            embedding_timeout=settings.search_embedding_timeout_seconds,
        ),
        upload_temp_dir=settings.upload_temp_dir,
    )
    publisher = RabbitMqJobPublisher(broker(settings))
    relay = OutboxRelay(
        unit_of_work,
        publisher,
        clock,
        retention=timedelta(days=settings.outbox_retention_days),
    )
    tasks = [
        PeriodicTask("outbox relay", relay.relay_once, settings.outbox_poll_seconds),
        PeriodicTask("outbox cleanup", relay.clean_up_once, OUTBOX_CLEANUP_SECONDS),
    ]

    def start() -> None:
        for task in tasks:
            task.start()
        if settings.map_warm_up:
            # Compiles umap's numba code without delaying start-up (ADR-0018, rule 5).
            threading.Thread(target=layout.warm_up, name="map warm-up", daemon=True).start()

    def stop() -> None:
        for task in tasks:
            task.stop()
        publisher.close()
        embedder.close()
        for model in answer_models.values():
            model.close()
        engine.dispose()

    return create_http_app(services, on_startup=start, on_shutdown=stop)
