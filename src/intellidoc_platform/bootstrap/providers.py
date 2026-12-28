"""The configured model connections per purpose, for the API and the worker (ADR-0010,
ADR-0021). A provider without a configured connection is missing from both mappings."""

from enum import StrEnum
from urllib.parse import urlsplit

from intellidoc_platform.adapters.outbound.answer.openai_chat import OpenAiChatModel
from intellidoc_platform.application.providers import ProviderConnection
from intellidoc_platform.bootstrap.config import ModelProviderSettings
from intellidoc_platform.domain.providers import ModelProvider


class Purpose(StrEnum):
    ANSWERS = "answers"
    EXTRACTION = "extraction"


def _endpoints(
    settings: ModelProviderSettings, purpose: Purpose
) -> dict[ModelProvider, tuple[str, str]]:
    """Base URL and model per provider with a configured connection."""
    endpoints: dict[ModelProvider, tuple[str, str]] = {}
    if settings.answer_model_url:
        endpoints[ModelProvider.LOCAL] = (settings.answer_model_url, settings.answer_model)
    external = settings.external_models()
    if external is not None and settings.external_answer_url:
        answer_model, extraction_model = external
        model = answer_model if purpose is Purpose.ANSWERS else extraction_model
        endpoints[ModelProvider.EXTERNAL] = (settings.external_answer_url, model)
    return endpoints


def connections(
    settings: ModelProviderSettings, purpose: Purpose
) -> dict[ModelProvider, ProviderConnection]:
    """What a Global Admin may see of each connection: the model and the host, no path or key."""
    return {
        provider: ProviderConnection(model=model, host=urlsplit(url).hostname or "")
        for provider, (url, model) in _endpoints(settings, purpose).items()
    }


def models(
    settings: ModelProviderSettings, purpose: Purpose
) -> dict[ModelProvider, OpenAiChatModel]:
    """One client per provider with a configured connection; the caller closes them."""
    return {
        provider: OpenAiChatModel(
            url,
            model=model,
            api_key=settings.external_answer_api_key
            if provider is ModelProvider.EXTERNAL
            else None,
        )
        for provider, (url, model) in _endpoints(settings, purpose).items()
    }
