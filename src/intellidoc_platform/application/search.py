"""Use cases of US-7 and US-8: permission-filtered hybrid search (ADR-0005, ADR-0009).

The scope comes only from the access policy, computed from the repositories read in the same
request without a cache. The query is embedded with a short timeout; without a vector the index
runs only its lexical and exact-term sub-queries and the result is marked ``semantic = False``.

A search can also carry a boolean filter of terms (AND, OR, NOT, nested): it selects the
documents, and the free-text query, which is then optional, ranks them.
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass, replace
from uuid import UUID

from intellidoc_platform.application.ports import (
    Embedder,
    EmbeddingFailed,
    SearchIndex,
    UnitOfWorkFactory,
)
from intellidoc_platform.domain.access import RepositoryScope, repository_scope
from intellidoc_platform.domain.errors import DomainError, InvalidValue, ServiceUnavailable
from intellidoc_platform.domain.search import (
    Filter,
    Passage,
    SearchHit,
    SearchQuery,
    positive_terms,
    search_filter,
    search_text,
)
from intellidoc_platform.domain.users import Principal

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 1.0


class ScopeUnavailable(ServiceUnavailable):
    """The Principal's repositories could not be read; nothing was searched (ADR-0005, rule 5)."""

    code = "scope_unavailable"

    def __init__(self) -> None:
        super().__init__("The search scope cannot be determined; try again later.")


@dataclass(frozen=True)
class SearchResult:
    hits: list[SearchHit]
    total: int
    offset: int
    limit: int
    semantic: bool
    """Whether the vector sub-query ran; ``False`` if the query could not be embedded or there
    is no query text (a search by filter only)."""


@dataclass(frozen=True)
class PassageResult:
    passages: list[Passage]
    semantic: bool


class DocumentSearch:
    def __init__(
        self,
        unit_of_work: UnitOfWorkFactory,
        index: SearchIndex,
        embedder: Embedder,
        *,
        embedding_timeout: float = DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._index = index
        self._embedder = embedder
        self._embedding_timeout = embedding_timeout

    def search(
        self,
        principal: Principal,
        query: str | None,
        repository_ids: Collection[UUID] | None = None,
        *,
        offset: int,
        limit: int,
        filter_by: Filter | None = None,
    ) -> SearchResult:
        """Hits of all repositories the Principal may search, or of the requested ones.

        REQ-SRCH-1..4, REQ-ACL-5, REQ-ACL-6. A requested repository without a role gives
        ``NotFound``; an empty scope gives an empty result without querying the index.
        ``filter_by`` restricts the hits to the documents for which it holds; without ``query``
        it needs at least one term that is not negated, to look the documents up by.
        """
        text = None if query is None else search_text(query)
        checked = None if filter_by is None else search_filter(filter_by)
        if text is None and (checked is None or not positive_terms(checked)):
            raise InvalidValue(
                "A search needs a query or a filter with at least one term that is not negated."
            )
        scope = self._scope(principal, repository_ids)
        if scope is None:
            return SearchResult(
                hits=[], total=0, offset=offset, limit=limit, semantic=text is not None
            )
        search_query = (
            SearchQuery(None, search_filter=checked)
            if text is None
            else replace(self._embed(text), search_filter=checked)
        )
        page = self._index.search(scope, search_query, offset=offset, limit=limit)
        return SearchResult(
            hits=page.hits,
            total=page.total,
            offset=offset,
            limit=limit,
            semantic=search_query.vector is not None,
        )

    def passages(
        self,
        principal: Principal,
        query: str,
        repository_ids: Collection[UUID] | None = None,
        *,
        limit: int,
    ) -> PassageResult:
        """The top passages for a question, with the same scope rules as ``search``.

        For generated answers (ADR-0010), which decide relevance from the exact-term flag and
        the cosine similarity of each passage.
        """
        text = search_text(query)
        scope = self._scope(principal, repository_ids)
        if scope is None:
            return PassageResult(passages=[], semantic=True)
        search_query = self._embed(text)
        passages = self._index.passages(scope, search_query, limit=limit)
        return PassageResult(passages=passages, semantic=search_query.vector is not None)

    def _scope(
        self, principal: Principal, repository_ids: Collection[UUID] | None
    ) -> RepositoryScope | None:
        """Read the accessible repositories on every request, without a cache (ADR-0005)."""
        try:
            with self._unit_of_work() as uow:
                accessible = uow.repositories.accessible_ids(
                    principal.user_id, all_active=principal.is_global_admin
                )
        except DomainError:
            raise
        except Exception as error:
            # Fail closed for any error: the index is never queried without a scope.
            logger.warning("Search scope lookup failed: %s", type(error).__name__)
            raise ScopeUnavailable() from None
        return repository_scope(accessible, repository_ids)

    def _embed(self, text: str) -> SearchQuery:
        try:
            vector = self._embedder.embed_query(text, timeout=self._embedding_timeout)
        except EmbeddingFailed as error:
            # The reason only: it never contains the query (CONTRIBUTING.md, logging).
            logger.warning("Query embedding failed, searching lexically only: %s", error)
            return SearchQuery(text)
        return SearchQuery(text, vector)
