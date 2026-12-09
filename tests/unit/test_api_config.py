"""Configuration of the model connections (US-16, US-25, ADR-0010, ADR-0021, NFR-4)."""

import pytest

from intellidoc_platform.bootstrap.config import ApiSettings, WorkerSettings
from intellidoc_platform.bootstrap.providers import Purpose, connections, models
from intellidoc_platform.domain.providers import ModelProvider

API_KEY = "scw-secret-key-0123456789"
REQUIRED = {
    "DATABASE_URL": "postgresql+psycopg://u:p@db/x",
    "S3_ENDPOINT_URL": "http://rustfs:9000",
    "S3_ACCESS_KEY_ID": "key",
    "S3_SECRET_ACCESS_KEY": "secret",
    "RABBITMQ_URL": "amqp://u:p@mq/",
    "JWT_SECRET": "s" * 32,
    "EMBEDDING_URL": "http://embedding:80",
}


def _settings(monkeypatch: pytest.MonkeyPatch, **values: str) -> ApiSettings:
    for name, value in {**REQUIRED, **values}.items():
        monkeypatch.setenv(f"INTELLIDOC_{name}", value)
    return ApiSettings()  # type: ignore[call-arg]  # values come from the environment


def test_without_external_variables_no_external_provider_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch)

    assert settings.external_answer_url is None
    assert settings.external_answer_model is None
    assert settings.external_answer_api_key is None


def test_empty_variables_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """compose.yaml passes unset variables as empty strings."""
    settings = _settings(
        monkeypatch,
        ANSWER_MODEL_URL="",
        EXTERNAL_ANSWER_URL="",
        EXTERNAL_ANSWER_MODEL="",
        EXTERNAL_ANSWER_API_KEY="",
    )

    assert settings.answer_model_url is None
    assert settings.external_answer_url is None
    assert settings.external_answer_api_key is None


def test_a_complete_connection_keeps_the_api_key_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        monkeypatch,
        EXTERNAL_ANSWER_URL="https://api.scaleway.ai/v1",
        EXTERNAL_ANSWER_MODEL="mistral-small-3.2-24b-instruct-2506",
        EXTERNAL_ANSWER_API_KEY=API_KEY,
    )

    assert settings.external_answer_api_key is not None
    assert settings.external_answer_api_key.get_secret_value() == API_KEY
    assert API_KEY not in repr(settings)
    assert API_KEY not in str(settings.model_dump())


@pytest.mark.parametrize(
    "values",
    [
        {"EXTERNAL_ANSWER_URL": "https://api.scaleway.ai/v1"},
        {"EXTERNAL_ANSWER_MODEL": "mistral-small-3.2-24b-instruct-2506"},
    ],
)
def test_url_and_model_are_set_together(
    monkeypatch: pytest.MonkeyPatch, values: dict[str, str]
) -> None:
    with pytest.raises(ValueError, match="both"):
        _settings(monkeypatch, **values)


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://api.scaleway.ai/v1", "https"),
        ("api.scaleway.ai/v1", "https"),
        ("https://user:pass@api.scaleway.ai/v1", "credentials"),
    ],
)
def test_the_url_is_https_without_credentials(
    monkeypatch: pytest.MonkeyPatch, url: str, message: str
) -> None:
    """Passages leave the server only over TLS; the key belongs in its own secret variable."""
    with pytest.raises(ValueError, match=message):
        _settings(monkeypatch, EXTERNAL_ANSWER_URL=url, EXTERNAL_ANSWER_MODEL="m")


def test_an_api_key_without_a_url_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="without INTELLIDOC_EXTERNAL_ANSWER_URL"):
        _settings(monkeypatch, EXTERNAL_ANSWER_API_KEY=API_KEY)


def test_a_global_admin_sees_only_model_and_host_of_a_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(
        monkeypatch,
        ANSWER_MODEL_URL="http://answer-model:8080/v1",
        EXTERNAL_ANSWER_URL="https://api.deepinfra.com/v1/openai",
        EXTERNAL_ANSWER_MODEL="mistralai/Mistral-Small-3.2-24B-Instruct-2506",
        EXTERNAL_ANSWER_API_KEY=API_KEY,
    )

    shown = connections(settings, Purpose.ANSWERS)

    assert shown[ModelProvider.EXTERNAL].host == "api.deepinfra.com"
    assert shown[ModelProvider.EXTERNAL].model == "mistralai/Mistral-Small-3.2-24B-Instruct-2506"
    assert shown[ModelProvider.LOCAL].host == "answer-model"
    assert API_KEY not in repr(shown)


def test_extraction_uses_the_answer_model_unless_it_has_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    external = {
        "EXTERNAL_ANSWER_URL": "https://api.deepinfra.com/v1/openai",
        "EXTERNAL_ANSWER_MODEL": "mistral-small",
    }
    same = _settings(monkeypatch, **external)
    own = _settings(monkeypatch, **external, EXTERNAL_EXTRACTION_MODEL="qwen3-235b")

    assert connections(same, Purpose.EXTRACTION)[ModelProvider.EXTERNAL].model == "mistral-small"
    assert connections(own, Purpose.EXTRACTION)[ModelProvider.EXTERNAL].model == "qwen3-235b"
    assert connections(own, Purpose.ANSWERS)[ModelProvider.EXTERNAL].model == "mistral-small"


def test_an_extraction_model_without_a_url_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="INTELLIDOC_EXTERNAL_EXTRACTION_MODEL"):
        _settings(monkeypatch, EXTERNAL_EXTRACTION_MODEL="qwen3-235b")


def test_the_worker_gets_the_same_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker extracts, so it reads the same variables as the API (ADR-0021)."""
    for name, value in {
        **REQUIRED,
        "EXTERNAL_ANSWER_URL": "https://api.deepinfra.com/v1/openai",
        "EXTERNAL_ANSWER_MODEL": "mistral-small",
        "EXTERNAL_ANSWER_API_KEY": API_KEY,
    }.items():
        monkeypatch.setenv(f"INTELLIDOC_{name}", value)
    settings = WorkerSettings()  # type: ignore[call-arg]  # values come from the environment

    clients = models(settings, Purpose.EXTRACTION)
    try:
        assert set(clients) == {ModelProvider.EXTERNAL}
    finally:
        for client in clients.values():
            client.close()
