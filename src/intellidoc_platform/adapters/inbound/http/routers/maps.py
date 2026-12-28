"""The passage map (US-19) of the repositories the Principal may currently search (US-8)."""

from fastapi import APIRouter

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import MapRequest, MapResponse

router = APIRouter(prefix="/map", tags=["map"])


@router.post(
    "",
    summary="Map passages and place a question (Reader)",
    responses=error_responses(401, 404, 422, 503),
)
def passage_map(body: MapRequest, principal: CurrentPrincipal, services: Services) -> MapResponse:
    """Passages laid out in two dimensions by meaning, with a question placed among them
    (REQ-MAP-1..3, ADR-0018).

    Contains the embedded passages of active, indexed documents in active repositories in which
    the Principal currently holds a role (Global Admin: all active repositories), read on every
    request (REQ-ACL-5, REQ-ACL-6): at most 2,000, those of the most recently uploaded documents.
    Positions stay the same while these passages do. With `question`, the response places it in
    the map and lists its 10 most similar passages with their cosine similarity. Distances in
    the map are not to scale; the similarities are those of the full embeddings. A listed
    repository without a role returns 404; if the repositories cannot be read, 503. If the
    question cannot be embedded, the map comes without it and `semantic` is false.

    The question is sent in the body, not in the URL, so it does not end up in access logs.
    """
    result = services.maps.map(principal, body.repository_ids, question=body.question)
    return MapResponse.from_map(result)
