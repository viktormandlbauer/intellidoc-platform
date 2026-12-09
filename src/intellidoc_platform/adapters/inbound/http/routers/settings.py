"""System-wide settings by a Global Admin: the providers of answers and extraction (US-16,
US-25, REQ-ANS-5, REQ-EXT-10, ADR-0010, ADR-0021)."""

from fastapi import APIRouter

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import ProviderResponse, ProviderUpdate

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get(
    "/answer-provider",
    summary="Read the answer provider (Global Admin)",
    responses=error_responses(401, 403, 503),
)
def read_answer_provider(principal: CurrentPrincipal, services: Services) -> ProviderResponse:
    """The provider that generates answers, who changed it last and when, and which providers
    have a connection configured by the operator. Never shows the API key."""
    return ProviderResponse.from_state(services.answer_provider.read(principal))


@router.put(
    "/answer-provider",
    summary="Enable or disable the external provider for answers (Global Admin)",
    responses=error_responses(401, 403, 409, 422, 503),
)
def change_answer_provider(
    body: ProviderUpdate, principal: CurrentPrincipal, services: Services
) -> ProviderResponse:
    """REQ-ANS-5. Takes effect with the next answer request. While `external` is set, the
    question, earlier turns of a follow-up and the selected passages of each answer are sent to
    the external provider. Returns 409 if `external` is requested but the operator has
    configured no connection to it. Setting `local` is always possible."""
    return ProviderResponse.from_state(services.answer_provider.change(principal, body.provider))


@router.get(
    "/extraction-provider",
    summary="Read the extraction provider (Global Admin)",
    responses=error_responses(401, 403, 503),
)
def read_extraction_provider(principal: CurrentPrincipal, services: Services) -> ProviderResponse:
    """The provider that extracts template fields, who changed it last and when, and which
    providers have a connection configured by the operator. Never shows the API key."""
    return ProviderResponse.from_state(services.extraction_provider.read(principal))


@router.put(
    "/extraction-provider",
    summary="Enable or disable the external provider for extraction (Global Admin)",
    responses=error_responses(401, 403, 409, 422, 503),
)
def change_extraction_provider(
    body: ProviderUpdate, principal: CurrentPrincipal, services: Services
) -> ProviderResponse:
    """REQ-EXT-10. Takes effect with the next extraction job. While `external` is set, the
    template's fields and the first pages of every extracted document (up to the extraction
    text budget) are sent to the external provider. Returns 409 if `external` is requested but
    the operator has configured no connection for extraction. Setting `local` is always
    possible."""
    state = services.extraction_provider.change(principal, body.provider)
    return ProviderResponse.from_state(state)
