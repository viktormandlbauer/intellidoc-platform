import os
from collections.abc import Iterator

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text

from intellidoc_platform.adapters.outbound.postgres import migrations_runner
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import create_database_engine


@pytest.fixture(scope="session")
def postgres_url() -> str:
    """URL of a throwaway test database; its schema is dropped and recreated.

    Tests that need it are skipped if INTELLIDOC_TEST_DATABASE_URL is unset, except in CI, where
    skipping would hide that the real adapter was never tested.
    """
    url = os.environ.get("INTELLIDOC_TEST_DATABASE_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("INTELLIDOC_TEST_DATABASE_URL must be set in CI")
        pytest.skip("INTELLIDOC_TEST_DATABASE_URL is not set")
    return url


@pytest.fixture(scope="session")
def postgres_engine(postgres_url: str) -> Iterator[Engine]:
    engine = create_database_engine(postgres_url)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    migrations_runner.upgrade(postgres_url)
    yield engine
    engine.dispose()


@pytest.fixture
def clean_postgres(postgres_engine: Engine) -> Engine:
    with postgres_engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE users, repositories, repository_memberships, documents, outbox_jobs,"
                " chunks, system_settings, contexts, context_documents, context_passages,"
                " extraction_templates,"
                " repository_templates, document_extractions, field_values"
            )
        )
        # The settings as the migrations leave them (v0005, v0010).
        connection.execute(
            text(
                "INSERT INTO system_settings (name, value, updated_by, updated_at)"
                " VALUES ('answer_provider', 'local', NULL, now()),"
                " ('extraction_provider', 'local', NULL, now())"
            )
        )
    return postgres_engine


@pytest.fixture(scope="session")
def s3_settings() -> dict[str, str]:
    """Endpoint and credentials of a throwaway S3 store (RustFS) for the ObjectStore contract.

    Skipped if INTELLIDOC_TEST_S3_ENDPOINT_URL is unset, except in CI.
    """
    endpoint = os.environ.get("INTELLIDOC_TEST_S3_ENDPOINT_URL")
    if not endpoint:
        if os.environ.get("CI"):
            pytest.fail("INTELLIDOC_TEST_S3_ENDPOINT_URL must be set in CI")
        pytest.skip("INTELLIDOC_TEST_S3_ENDPOINT_URL is not set")
    return {
        "endpoint_url": endpoint,
        "access_key_id": os.environ.get("INTELLIDOC_TEST_S3_ACCESS_KEY_ID", "intellidoc-test"),
        "secret_access_key": os.environ.get(
            "INTELLIDOC_TEST_S3_SECRET_ACCESS_KEY", "intellidoc-test-secret"
        ),
    }


@pytest.fixture(scope="session")
def amqp_url() -> str:
    """URL of a throwaway RabbitMQ for the JobPublisher contract (rabbitmq-test in compose.yaml).

    Skipped if INTELLIDOC_TEST_AMQP_URL is unset, except in CI.
    """
    url = os.environ.get("INTELLIDOC_TEST_AMQP_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("INTELLIDOC_TEST_AMQP_URL must be set in CI")
        pytest.skip("INTELLIDOC_TEST_AMQP_URL is not set")
    return url


@pytest.fixture(scope="session")
def embedding_url() -> str:
    """Base URL of the embedding service for the Embedder contract (embedding-test in
    compose.yaml). Skipped if INTELLIDOC_TEST_EMBEDDING_URL is unset, except in CI. CI's checks
    job deselects these tests (marker ``embedding_service``); its integration job runs them.
    """
    url = os.environ.get("INTELLIDOC_TEST_EMBEDDING_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("INTELLIDOC_TEST_EMBEDDING_URL must be set in CI")
        pytest.skip("INTELLIDOC_TEST_EMBEDDING_URL is not set")
    return url


@pytest.fixture(scope="session")
def answer_model_url() -> str:
    """Base URL of an OpenAI-compatible answer model service for the AnswerModel contract, e.g.
    answer-model-test in compose.yaml (``http://127.0.0.1:8082/v1``). Skipped if
    INTELLIDOC_TEST_ANSWER_MODEL_URL is unset, except in CI. CI's checks job deselects these
    tests (marker ``answer_model_service``); its integration job runs them.
    """
    url = os.environ.get("INTELLIDOC_TEST_ANSWER_MODEL_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("INTELLIDOC_TEST_ANSWER_MODEL_URL must be set in CI")
        pytest.skip("INTELLIDOC_TEST_ANSWER_MODEL_URL is not set")
    return url


@pytest.fixture(scope="session")
def answer_model_name() -> str:
    """Model name for the AnswerModel contract; llama.cpp ignores it, an external provider
    (ADR-0010) needs it: INTELLIDOC_TEST_ANSWER_MODEL."""
    return os.environ.get("INTELLIDOC_TEST_ANSWER_MODEL") or "answer-model"


@pytest.fixture(scope="session")
def answer_model_api_key() -> SecretStr | None:
    """API key of an external provider for the AnswerModel contract:
    INTELLIDOC_TEST_ANSWER_MODEL_API_KEY; none for the local service."""
    key = os.environ.get("INTELLIDOC_TEST_ANSWER_MODEL_API_KEY")
    return SecretStr(key) if key else None
