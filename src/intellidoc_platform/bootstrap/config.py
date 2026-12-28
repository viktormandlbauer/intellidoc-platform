"""Configuration from environment variables only (CONTRIBUTING.md); documented in .env.example."""

from datetime import timedelta
from typing import Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from intellidoc_platform.adapters.outbound.auth.jwt_tokens import MIN_SECRET_BYTES
from intellidoc_platform.adapters.outbound.queue.rabbitmq import (
    DEFAULT_DELIVERY_LIMIT,
    QueueTopology,
    RabbitMqBroker,
)
from intellidoc_platform.adapters.outbound.storage.s3 import S3ObjectStore
from intellidoc_platform.application.answers import (
    DEFAULT_ANSWER_CONCURRENCY,
    DEFAULT_ANSWER_MIN_SIMILARITY,
    DEFAULT_ANSWER_TIMEOUT_SECONDS,
    DEFAULT_MAX_OUTPUT_TOKENS,
    AnswerLimits,
)
from intellidoc_platform.application.documents import DEFAULT_MAX_UPLOAD_BYTES
from intellidoc_platform.application.extraction import ExtractionLimits
from intellidoc_platform.application.search import DEFAULT_EMBEDDING_TIMEOUT_SECONDS
from intellidoc_platform.domain.answers import PromptLimits
from intellidoc_platform.domain.extraction import (
    DEFAULT_EXTRACTION_MAX_TOKENS,
    DEFAULT_TEXT_BUDGET,
)
from intellidoc_platform.domain.maps import MAP_MAX_PASSAGES
from intellidoc_platform.domain.search import Ranking


class _Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTELLIDOC_", extra="ignore")

    database_url: SecretStr = Field(
        description="SQLAlchemy URL, e.g. postgresql+psycopg://user:password@host:5432/db"
    )
    log_level: str = "INFO"


class _ObjectStoreSettings(_Settings):
    """The S3 API of the object store for originals (ADR-0011)."""

    s3_endpoint_url: str = Field(description="e.g. http://rustfs:9000")
    s3_access_key_id: SecretStr
    s3_secret_access_key: SecretStr
    s3_bucket: str = "intellidoc"
    s3_region: str = "us-east-1"


class _QueueSettings(_ObjectStoreSettings):
    """RabbitMQ (ADR-0007); API and worker must use the same delivery limit."""

    rabbitmq_url: SecretStr = Field(description="e.g. amqp://user:password@rabbitmq:5672/%2F")
    queue_delivery_limit: int = Field(default=DEFAULT_DELIVERY_LIMIT, ge=1)


class _EmbeddingSettings(_Settings):
    """The embedding service (ADR-0014); the worker embeds passages, the API queries."""

    embedding_url: str = Field(description="e.g. http://embedding:80")
    embedding_model: str = "BAAI/bge-m3"


class ModelProviderSettings(_Settings):
    """The connections of the two model providers (ADR-0010, ADR-0021), configured by the
    operator; a Global Admin chooses one per purpose.

    The local answer model service serves answers and extraction; without its URL, a request
    or job whose setting is "local" fails. The external provider needs URL and model; without
    them it cannot be enabled. Extraction uses the same connection, with its own model if set.
    """

    answer_model_url: str | None = Field(
        default=None, description="e.g. http://answer-model:8080/v1"
    )
    answer_model: str = "qwen3-4b-instruct-2507"
    external_answer_url: str | None = Field(
        default=None, description="HTTPS base URL, e.g. https://api.deepinfra.com/v1/openai"
    )
    external_answer_model: str | None = None
    external_answer_api_key: SecretStr | None = None
    external_extraction_model: str | None = Field(
        default=None, description="Model for extraction; default: external_answer_model"
    )

    @field_validator(
        "answer_model_url",
        "external_answer_url",
        "external_answer_model",
        "external_answer_api_key",
        "external_extraction_model",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        # compose.yaml passes unset variables as empty strings.
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _external_connection_is_complete(self) -> Self:
        url, model = self.external_answer_url, self.external_answer_model
        if (url is None) != (model is None):
            raise ValueError(
                "Set both INTELLIDOC_EXTERNAL_ANSWER_URL and INTELLIDOC_EXTERNAL_ANSWER_MODEL, "
                "or neither"
            )
        if url is not None:
            parts = urlsplit(url)
            # Passages leave the server only over TLS (ADR-0010).
            if parts.scheme != "https" or not parts.hostname:
                raise ValueError("INTELLIDOC_EXTERNAL_ANSWER_URL must be an https:// URL")
            if parts.username or parts.password:
                raise ValueError(
                    "INTELLIDOC_EXTERNAL_ANSWER_URL must not contain credentials; "
                    "use INTELLIDOC_EXTERNAL_ANSWER_API_KEY"
                )
        elif self.external_answer_api_key is not None or self.external_extraction_model:
            raise ValueError(
                "INTELLIDOC_EXTERNAL_ANSWER_API_KEY or INTELLIDOC_EXTERNAL_EXTRACTION_MODEL is "
                "set without INTELLIDOC_EXTERNAL_ANSWER_URL"
            )
        return self

    def external_models(self) -> tuple[str, str] | None:
        """``(answer model, extraction model)`` of the configured connection, if any."""
        if self.external_answer_url is None or self.external_answer_model is None:
            return None
        return (
            self.external_answer_model,
            self.external_extraction_model or self.external_answer_model,
        )


class ApiSettings(_QueueSettings, _EmbeddingSettings, ModelProviderSettings):
    jwt_secret: SecretStr = Field(min_length=MIN_SECRET_BYTES)
    token_lifetime_minutes: int = Field(default=60, ge=1)
    max_upload_bytes: int = Field(default=DEFAULT_MAX_UPLOAD_BYTES, ge=1)
    upload_temp_dir: str | None = None
    outbox_poll_seconds: float = Field(default=1.0, gt=0)
    outbox_retention_days: float = Field(default=7, gt=0)
    search_embedding_timeout_seconds: float = Field(default=DEFAULT_EMBEDDING_TIMEOUT_SECONDS, gt=0)
    search_candidates: int = Field(default=Ranking().candidates, ge=1, le=1000)
    search_min_similarity: float = Field(default=Ranking().min_similarity, ge=-1, le=1)

    # Answers (ADR-0010).
    citation_review: bool = True
    reranker_enabled: bool = False
    reranker_path: str = "/opt/docling-models/bge-reranker-v2-m3"
    answer_candidates: int = Field(default=40, ge=1, le=100)
    answer_min_similarity: float = Field(default=DEFAULT_ANSWER_MIN_SIMILARITY, ge=-1, le=1)
    answer_max_passages: int = Field(default=PromptLimits().max_passages, ge=1, le=20)
    answer_token_budget: int = Field(default=PromptLimits().token_budget, ge=100, le=32000)
    answer_max_output_tokens: int = Field(default=DEFAULT_MAX_OUTPUT_TOKENS, ge=1, le=4096)
    answer_timeout_seconds: float = Field(default=DEFAULT_ANSWER_TIMEOUT_SECONDS, gt=0)
    answer_concurrency: int = Field(default=DEFAULT_ANSWER_CONCURRENCY, ge=1, le=64)

    # Passage map (ADR-0018). False skips importing umap in the background after start, so
    # the first map pays its compile time instead.
    map_max_passages: int = Field(default=MAP_MAX_PASSAGES, ge=1, le=10000)
    map_warm_up: bool = True

    @model_validator(mode="after")
    def _answer_threshold_not_below_search(self) -> Self:
        # A passage relevant for an answer must also be one search may return (ADR-0010).
        if self.answer_min_similarity < self.search_min_similarity:
            raise ValueError(
                "INTELLIDOC_ANSWER_MIN_SIMILARITY must be at least INTELLIDOC_SEARCH_MIN_SIMILARITY"
            )
        return self

    def ranking(self) -> Ranking:
        return Ranking(candidates=self.search_candidates, min_similarity=self.search_min_similarity)

    def answer_limits(self) -> AnswerLimits:
        return AnswerLimits(
            candidates=self.answer_candidates,
            min_similarity=self.answer_min_similarity,
            prompt=PromptLimits(
                max_passages=self.answer_max_passages, token_budget=self.answer_token_budget
            ),
            max_output_tokens=self.answer_max_output_tokens,
            timeout_seconds=self.answer_timeout_seconds,
            concurrency=self.answer_concurrency,
        )


class WorkerSettings(_QueueSettings, _EmbeddingSettings, ModelProviderSettings):
    processing_timeout_seconds: int = Field(default=600, ge=1)
    lease_margin_seconds: int = Field(default=60, ge=0)
    recovery_sweep_seconds: float = Field(default=60, gt=0)
    max_recoveries: int = Field(default=3, ge=0)
    parser_memory_limit_mb: int = Field(default=4096, ge=64)
    parser_max_documents: int = Field(default=50, ge=1)
    work_dir: str | None = None
    embedding_batch_size: int = Field(default=16, ge=1, le=32)
    passage_summary: bool = False
    chunk_max_tokens: int = Field(default=512, ge=64, le=8192)
    chunk_tokenizer_path: str = "/opt/docling-models/bge-m3-tokenizer"

    # Field extraction with the local model (ADR-0019) or, while a Global Admin has enabled it,
    # the external provider (ADR-0021); a job whose provider has no connection fails.
    extraction_timeout_seconds: int = Field(default=300, ge=1)
    extraction_text_budget: int = Field(default=DEFAULT_TEXT_BUDGET, ge=500, le=100_000)
    extraction_max_tokens: int = Field(default=DEFAULT_EXTRACTION_MAX_TOKENS, ge=64, le=8192)

    def extraction_limits(self) -> ExtractionLimits:
        return ExtractionLimits(
            timeout=timedelta(seconds=self.extraction_timeout_seconds),
            lease_margin=timedelta(seconds=self.lease_margin_seconds),
            max_recoveries=self.max_recoveries,
            text_budget=self.extraction_text_budget,
            max_tokens=self.extraction_max_tokens,
        )


class MigrationSettings(_ObjectStoreSettings):
    bootstrap_admin_username: str | None = None
    bootstrap_admin_password: SecretStr | None = None


def object_store(settings: _ObjectStoreSettings) -> S3ObjectStore:
    return S3ObjectStore(
        endpoint_url=settings.s3_endpoint_url,
        access_key_id=settings.s3_access_key_id.get_secret_value(),
        secret_access_key=settings.s3_secret_access_key.get_secret_value(),
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )


def broker(settings: _QueueSettings) -> RabbitMqBroker:
    return RabbitMqBroker(
        settings.rabbitmq_url.get_secret_value(),
        QueueTopology(delivery_limit=settings.queue_delivery_limit),
    )
