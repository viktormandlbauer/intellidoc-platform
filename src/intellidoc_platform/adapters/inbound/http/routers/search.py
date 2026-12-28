"""Search (US-7) over the repositories the Principal may currently search (US-8)."""

from fastapi import APIRouter

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import (
    SearchRequest,
    SearchResponse,
    search_filter,
)

router = APIRouter(prefix="/search", tags=["search"])


@router.post(
    "",
    summary="Search documents (Reader)",
    responses=error_responses(401, 404, 422, 503),
)
def search(body: SearchRequest, principal: CurrentPrincipal, services: Services) -> SearchResponse:
    """Hybrid keyword, exact-term and semantic search (REQ-SRCH-1..4).

    Searches only active, indexed documents in active repositories in which the Principal
    currently holds a role (Global Admin: all active repositories), read on every request
    (REQ-ACL-5, REQ-ACL-6). Returns one hit per document with the page and an excerpt of its best
    passage, ordered by relevance, and the number of hits per repository and per uploader
    (facets). `filters` narrows hits, total and facets by document, uploader, name, upload time
    and kind of match (REQ-SRCH-7..9). A listed repository without a role returns 404; if the
    repositories cannot be read, 503 and nothing is searched. If the embedding service does not
    answer in time, the search runs on keywords and exact terms only and `semantic` is false.

    `filter` narrows the hits with a boolean expression of terms (REQ-SRCH-6), built from nested
    `and`, `or` and `not` blocks; it is evaluated per document. With a filter the query may be
    left out. Both kinds of filter can be combined; a hit must satisfy both.

    `fields` narrows the hits by values extracted with templates (REQ-SRCH-10), `field_facets`
    counts the hits per value of a field (REQ-SRCH-11) and `order` sorts them by a field
    (REQ-SRCH-12). Every hit lists its document's template and values (REQ-SRCH-13).

    The query is sent in the body, not in the URL, so it does not end up in access logs.
    """
    result = services.search.search(
        principal,
        body.query,
        body.repository_ids,
        filters=search_filter(body.filters),
        offset=body.offset,
        limit=body.limit,
        filter_by=None if body.filter is None else body.filter.to_domain(),
        fields=body.field_request(),
    )
    return SearchResponse.from_result(result)
