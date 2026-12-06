from fastapi import APIRouter

from intellidoc_platform.adapters.inbound.http.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", summary="Health check (no authentication)")
def health() -> HealthResponse:
    """Liveness of the API process; needs no authentication (REQ-AUT-2)."""
    return HealthResponse()
