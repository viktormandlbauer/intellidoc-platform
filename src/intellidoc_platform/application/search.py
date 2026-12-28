"""Use cases of US-7, US-8 and US-17: permission-filtered hybrid search (ADR-0005, ADR-0009,
ADR-0017).

The scope comes only from the access policy, computed from the repositories read in the same
request without a cache; a ``SearchFilter`` can only narrow it. The query is embedded with a
short timeout, and only if the filter asks for semantic matching; without a vector the index runs
only its lexical and exact-term sub-queries and the result is marked ``semantic = False``.

A search can also carry a boolean filter of terms (AND, OR, NOT, nested): it selects the
documents, and the free-text query, which is then optional, ranks them.
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from uuid import UUID

from intellidoc_platform.application.ports import (
    Embedder,
    EmbeddingFailed,
    SearchIndex,
    UnitOfWorkFactory,
)
from intellidoc_platform.domain.access import RepositoryScope, repository_scope
from intellidoc_platform.domain.errors import DomainError, InvalidValue, ServiceUnavailable
from intellidoc_platform.domain.extraction import Template, TemplateField, manual_value
from intellidoc_platform.domain.search import (
    NO_FILTER,
    NO_OPTIONS,
    Facets,
    FieldCondition,
    FieldOperator,
    FieldOrder,
    FieldRef,
    Filter,
    MatchKind,
    Passage,
    ResultOptions,
    SearchFilter,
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
class FieldKey:
    """A field named by a client: template and key (REQ-SRCH-10..12)."""

    template_id: UUID
    key: str


@dataclass(frozen=True)
class FieldQuery:
    """A field condition as a client sends it; values are converted to the field's type."""

    field: FieldKey
    operator: FieldOperator
    values: tuple[object, ...] = ()


@dataclass(frozen=True)
class FieldSort:
    field: FieldKey
    descending: bool = False


@dataclass(frozen=True)
class FieldRequest:
    """The field part of a search: conditions, facets and order (US-23)."""

    conditions: tuple[FieldQuery, ...] = ()
    facets: tuple[FieldKey, ...] = ()
    order: FieldSort | None = None


NO_FIELDS = FieldRequest()


def _spec(templates: dict[UUID, Template], key: FieldKey) -> TemplateField | None:
    template = templates.get(key.template_id)
    return None if template is None else template.field(key.key)


@dataclass(frozen=True)
class SearchResult:
    hits: list[SearchHit]
    total: int
    offset: int
    limit: int
    semantic: bool
    """``False`` if semantic matching was asked for but the query could not be embedded, or if
    there is no query text (a search by boolean filter only)."""
    facets: Facets = field(default_factory=Facets)


@dataclass(frozen=True)
class PassageResult:
    passages: list[Passage]
    semantic: bool


def read_scope(
    unit_of_work: UnitOfWorkFactory, principal: Principal, repository_ids: Collection[UUID] | None
) -> RepositoryScope | None:
    """Read the accessible repositories on every request, without a cache (ADR-0005).

    ``None`` if the Principal may search no repository; ``NotFound`` for a requested repository
    without a role; ``ScopeUnavailable`` for any other error, so nothing is searched.
    """
    try:
        with unit_of_work() as uow:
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
        filters: SearchFilter = NO_FILTER,
        offset: int,
        limit: int,
        filter_by: Filter | None = None,
        fields: FieldRequest = NO_FIELDS,
    ) -> SearchResult:
        """Hits of all repositories the Principal may search, or of the requested ones, that
        satisfy ``filters``.

        REQ-SRCH-1..4, REQ-SRCH-6..9, REQ-ACL-5, REQ-ACL-6. A requested repository without a
        role gives ``NotFound``; an empty scope or a filter that matches nothing gives an empty
        result without querying the index. ``filter_by`` restricts the hits to the documents for
        which it holds; without ``query`` it needs at least one term that is not negated, to
        look the documents up by, or a field condition (REQ-SRCH-10).
        """
        text = None if query is None else search_text(query)
        checked = None if filter_by is None else search_filter(filter_by)
        if (
            text is None
            and (checked is None or not positive_terms(checked))
            and not fields.conditions
        ):
            raise InvalidValue(
                "A search needs a query, a filter with at least one term that is not negated, "
                "or a field condition."
            )
        scope = self._scope(principal, repository_ids)
        options = NO_OPTIONS
        if scope is not None:
            filters, options = self._fields(scope, filters, fields)
        if scope is None or filters.matches_nothing:
            return SearchResult(
                hits=[], total=0, offset=offset, limit=limit, semantic=text is not None
            )
        if text is None:
            search_query, semantic = SearchQuery(None, search_filter=checked), False
        else:
            embedded, semantic = self._query(text, filters)
            search_query = replace(embedded, search_filter=checked)
        page = self._index.search(
            scope, search_query, filters=filters, options=options, offset=offset, limit=limit
        )
        return SearchResult(
            hits=page.hits,
            total=page.total,
            offset=offset,
            limit=limit,
            semantic=semantic,
            facets=page.facets,
        )

    def passages(
        self,
        principal: Principal,
        query: str,
        repository_ids: Collection[UUID] | None = None,
        *,
        filters: SearchFilter = NO_FILTER,
        limit: int,
    ) -> PassageResult:
        """The top passages for a question, with the same scope and filter rules as ``search``.

        For generated answers (ADR-0010, ADR-0017), which decide relevance from the exact-term
        flag and the cosine similarity of each passage.
        """
        text = search_text(query)
        scope = self._scope(principal, repository_ids)
        if scope is None or filters.matches_nothing:
            return PassageResult(passages=[], semantic=True)
        search_query, semantic = self._query(text, filters)
        passages = self._index.passages(scope, search_query, filters=filters, limit=limit)
        return PassageResult(passages=passages, semantic=semantic)

    def neighbors(
        self, principal: Principal, seeds: list[Passage], filters: SearchFilter
    ) -> list[Passage]:
        if not seeds or filters.chosen or filters.chunk_ids is not None:
            return []
        scope = self._scope(principal, {p.repository_id for p in seeds})
        if scope is None:
            return []
        rows = self._index.neighbors(scope, seeds, filters)
        return sorted(rows, key=lambda p: (str(p.document_id), p.seq))

    def _fields(
        self, scope: RepositoryScope, filters: SearchFilter, request: FieldRequest
    ) -> tuple[SearchFilter, ResultOptions]:
        """Field conditions, facets and order checked against the templates the scope can see:
        global ones and those of its repositories (REQ-SRCH-10..12)."""
        keys = [c.field for c in request.conditions] + list(request.facets)
        if request.order is not None:
            keys.append(request.order.field)
        if not keys:
            return filters, NO_OPTIONS
        with self._unit_of_work() as uow:
            loaded = uow.templates.get_many({k.template_id for k in keys})
        templates = {
            i: t
            for i, t in loaded.items()
            if t.repository_id is None or t.repository_id in scope.repository_ids
        }
        conditions: list[FieldCondition] = []
        invisible = False
        for query in request.conditions:
            if query.field.template_id not in templates:
                invisible = True
                continue
            spec = _spec(templates, query.field)
            if spec is None:
                raise InvalidValue(f"The template has no field '{query.field.key}'.")
            ref = FieldRef(query.field.template_id, spec.key, spec.type)
            values = (
                tuple(str(v) for v in query.values)
                if query.operator is FieldOperator.CONTAINS
                else tuple(manual_value(spec, v) for v in query.values)
            )
            conditions.append(FieldCondition(ref, query.operator, values))

        def ref_of(key: FieldKey) -> FieldRef:
            spec = _spec(templates, key)
            if spec is None:
                raise InvalidValue(f"Unknown field '{key.key}' of template {key.template_id}.")
            return FieldRef(key.template_id, spec.key, spec.type)

        order = (
            None
            if request.order is None
            else FieldOrder(ref_of(request.order.field), request.order.descending)
        )
        options = ResultOptions(facet_fields=tuple(ref_of(k) for k in request.facets), order=order)
        return replace(filters, fields=tuple(conditions), fields_match_nothing=invisible), options

    def _scope(
        self, principal: Principal, repository_ids: Collection[UUID] | None
    ) -> RepositoryScope | None:
        return read_scope(self._unit_of_work, principal, repository_ids)

    def _query(self, text: str, filters: SearchFilter) -> tuple[SearchQuery, bool]:
        """The query, embedded if semantic matching is asked for, and whether that succeeded."""
        if MatchKind.SEMANTIC not in filters.match:
            return SearchQuery(text), True
        query = self._embed(text)
        return query, query.vector is not None

    def _embed(self, text: str) -> SearchQuery:
        try:
            vector = self._embedder.embed_query(text, timeout=self._embedding_timeout)
        except EmbeddingFailed as error:
            # The reason only: it never contains the query (CONTRIBUTING.md, logging).
            logger.warning("Query embedding failed, searching lexically only: %s", error)
            return SearchQuery(text)
        return SearchQuery(text, vector)
