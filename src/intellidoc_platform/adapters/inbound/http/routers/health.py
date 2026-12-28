from fastapi import APIRouter

from intellidoc_platform.adapters.inbound.http.dependencies import Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import HealthResponse
from intellidoc_platform.domain.errors import ServiceUnavailable

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    summary="Health check (no authentication)",
    responses=error_responses(503),
)
def health(services: Services) -> HealthResponse:
    """200 if the API can reach the database, otherwise 503; needs no authentication (REQ-AUT-2).
    Shows the active providers of answers and extraction (ADR-0010, ADR-0021)."""
    if not services.health.check():
        raise ServiceUnavailable("The database cannot be reached.")
    return HealthResponse(
        answer_provider=services.answer_provider.current(),
        extraction_provider=services.extraction_provider.current(),
    )
