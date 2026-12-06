"""Configuration from environment variables only (CONTRIBUTING.md); documented in .env.example."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from intellidoc_platform.adapters.outbound.auth.jwt_tokens import MIN_SECRET_BYTES


class _Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTELLIDOC_", extra="ignore")

    database_url: SecretStr = Field(
        description="SQLAlchemy URL, e.g. postgresql+psycopg://user:password@host:5432/db"
    )
    log_level: str = "INFO"


class ApiSettings(_Settings):
    jwt_secret: SecretStr = Field(min_length=MIN_SECRET_BYTES)
    token_lifetime_minutes: int = Field(default=60, ge=1)


class MigrationSettings(_Settings):
    bootstrap_admin_username: str | None = None
    bootstrap_admin_password: SecretStr | None = None
