"""``SearchIndex`` in PostgreSQL: full-text search, ``pg_trgm`` and pgvector (ADR-0009).

One statement with up to three capped sub-queries, each filtered by the repository scope, active
document, status ``indexed``, active repository and the ``SearchFilter`` before ranking
(ADR-0005, rule 4, ADR-0017); only the sub-queries of the filter's match kinds run:

* ``lang``: the chunk's language ``tsvector`` against the query parsed in the chunk's own
  configuration, written with literal configurations so the GIN index is used; ranked by
  ``ts_rank_cd``;
* ``exact``: the query as a phrase of the ``simple`` configuration, which keeps identifiers such
  as "2024-117" intact, or, for short queries, a trigram ``word_similarity`` match; phrase matches
  first;
* ``vec``: the nearest field vectors for documents or text vectors for passages, ranked by
  cosine distance within the configured embedding model (HNSW with
  iterative scans, so a restrictive scope does not starve it), then those below the minimum
  similarity are dropped.

With a boolean filter (AND, OR, NOT over terms), a ``matched`` CTE holds the permitted documents
it selects, evaluated per document with one ``EXISTS`` per term; every sub-query is restricted to
them, and a fourth one, ``flt``, adds the best chunk of each by its number of positive terms, so
that a filter alone finds documents. Terms are bound parameters, never part of the statement.

The candidates are fused with weighted Reciprocal Rank Fusion. ``search`` collapses them to the
best chunk per document, counts the documents and their facets; ``passages`` returns the top
chunks. ``embedded_passages`` reads the vectors of the same chunks for the passage map, without
ranking (ADR-0018). Parameters are registered while the statement is built, so it binds exactly
the ones it uses.
"""

import logging
import re
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    Connection,
    Date,
    DateTime,
    Engine,
    Float,
    Integer,
    Numeric,
    Text,
    bindparam,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import OperationalError
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.selectable import TextualSelect

from intellidoc_platform.domain.access import RepositoryScope
from intellidoc_platform.domain.documents import EMBEDDING_DIMENSIONS, TextSearchConfig
from intellidoc_platform.domain.errors import ServiceUnavailable
from intellidoc_platform.domain.fields import FieldType
from intellidoc_platform.domain.maps import EmbeddedPassage, EmbeddedPassages, MapPassage
from intellidoc_platform.domain.search import (
    FIELD_FACET_VALUES,
    NO_FILTER,
    NO_OPTIONS,
    AllOf,
    AnyOf,
    Facets,
    FacetValue,
    FieldCondition,
    FieldFacet,
    FieldFacetValue,
    FieldOperator,
    FieldRef,
    Filter,
    HitField,
    HitPage,
    MatchKind,
    Not,
    Passage,
    Ranking,
    ResultOptions,
    SearchFilter,
    SearchHit,
    SearchQuery,
    Term,
    excerpt,
)

DEFAULT_BROWSE_LIMIT = 1000
"""Documents of a search without text or positive term (ADR-0019, rule 8)."""

_COLUMN = {
    FieldType.TEXT: "value_text",
    FieldType.CHOICE: "value_text",
    FieldType.NUMBER: "value_number",
    FieldType.DATE: "value_date",
}
_SQL_TYPE: dict[FieldType, Any] = {
    FieldType.TEXT: Text,
    FieldType.CHOICE: Text,
    FieldType.NUMBER: Numeric,
    FieldType.DATE: Date,
}

logger = logging.getLogger(__name__)

_UUIDS = ARRAY(PG_UUID(as_uuid=True))


class _Params:
    """The bind parameters of one statement, registered while it is built.

    A parameter registered for a part the statement leaves out (e.g. the query text when only
    the vector sub-query runs) is not bound.
    """

    def __init__(self) -> None:
        self._types: dict[str, Any] = {}
        self.values: dict[str, Any] = {}

    def __call__(self, name: str, value: Any, type_: Any) -> str:
        self._types[name] = type_
        self.values[name] = value
        return f":{name}"

    def bind(self, sql: str) -> tuple[TextClause, dict[str, Any]]:
        used = {name for name in self._types if re.search(rf"(?<![:\w]):{name}\b", sql)}
        statement = text(sql).bindparams(
            *(bindparam(name, type_=self._types[name]) for name in sorted(used))
        )
        return statement, {name: self.values[name] for name in used}


def _like_pattern(value: str) -> str:
    """``value`` as a substring pattern for ``ILIKE`` with the backslash as escape character."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _conditions(
    p: _Params, scope: RepositoryScope, filters: SearchFilter, *, chunk: bool = False
) -> list[str]:
    """What a document ``d`` of repository ``r`` must satisfy (ADR-0005, ADR-0009, ADR-0017).

    With ``chunk``, the statement has a chunk ``c`` and a context's chunk selection applies to
    it; without, to the documents that have a selected chunk.
    """
    conditions = [
        f"d.repository_id = ANY({p('scope', sorted(scope.repository_ids, key=str), _UUIDS)})",
        "d.active",
        "d.processing_status = 'indexed'",
        "r.active",
    ]
    if filters.chunk_ids is not None:
        documents = sorted(filters.document_ids or (), key=str)
        chunks = p("chunk_ids", sorted(filters.chunk_ids, key=str), _UUIDS)
        selected_chunk = (
            f"c.id = ANY({chunks})"
            if chunk
            else f"EXISTS (SELECT 1 FROM chunks sc WHERE sc.document_id = d.id"
            f" AND sc.id = ANY({chunks}))"
        )
        conditions.append(
            f"(d.id = ANY({p('document_ids', documents, _UUIDS)}) OR {selected_chunk})"
        )
    elif filters.document_ids is not None:
        ids = sorted(filters.document_ids, key=str)
        conditions.append(f"d.id = ANY({p('document_ids', ids, _UUIDS)})")
    if filters.uploader_ids is not None:
        ids = sorted(filters.uploader_ids, key=str)
        conditions.append(f"d.uploader_id = ANY({p('uploader_ids', ids, _UUIDS)})")
    if filters.name_contains is not None:
        pattern = p("name_pattern", _like_pattern(filters.name_contains), Text)
        conditions.append(f"d.name ILIKE {pattern} ESCAPE '\\'")
    if filters.uploaded_from is not None:
        start = p("uploaded_from", filters.uploaded_from, DateTime(timezone=True))
        conditions.append(f"d.uploaded_at >= {start}")
    if filters.uploaded_before is not None:
        end = p("uploaded_before", filters.uploaded_before, DateTime(timezone=True))
        conditions.append(f"d.uploaded_at < {end}")
    for i, condition in enumerate(filters.fields):
        conditions.append(_field_condition(p, i, condition))
    return conditions


def _field_condition(p: _Params, i: int, condition: FieldCondition) -> str:
    """One ``EXISTS`` on the document's value of the field (ADR-0019, rule 8)."""
    ref = condition.field
    template = p(f"field_{i}_template", ref.template_id, PG_UUID(as_uuid=True))
    key = p(f"field_{i}_key", ref.key, Text)
    column = f"fv.{_COLUMN[ref.type]}"
    sql_type = _SQL_TYPE[ref.type]
    values = condition.values
    match condition.operator:
        case FieldOperator.HAS_VALUE:
            predicate = "true"
        case FieldOperator.EQUALS if ref.type in (FieldType.TEXT, FieldType.CHOICE):
            predicate = f"lower({column}) = lower({p(f'field_{i}_value', values[0], Text)})"
        case FieldOperator.EQUALS:
            predicate = f"{column} = {p(f'field_{i}_value', values[0], sql_type)}"
        case FieldOperator.CONTAINS:
            pattern = p(f"field_{i}_value", _like_pattern(str(values[0])), Text)
            predicate = f"{column} ILIKE {pattern} ESCAPE '\\'"
        case FieldOperator.AT_LEAST:
            predicate = f"{column} >= {p(f'field_{i}_value', values[0], sql_type)}"
        case FieldOperator.BELOW:
            predicate = f"{column} < {p(f'field_{i}_value', values[0], sql_type)}"
        case FieldOperator.ANY_OF:
            lowered = [str(v).lower() for v in values]
            predicate = f"lower({column}) = ANY({p(f'field_{i}_values', lowered, ARRAY(Text))})"
    return f"""EXISTS (SELECT 1 FROM field_values fv
            WHERE fv.document_id = d.id AND fv.template_id = {template}
              AND fv.field_key = {key} AND {predicate})"""


def _permitted(
    p: _Params,
    scope: RepositoryScope,
    filters: SearchFilter,
    *,
    selected: bool = False,
    text_only: bool = False,
) -> str:
    """The filter of every sub-query; ``selected`` also restricts it to the documents of the
    ``matched`` CTE of a boolean filter, ``text_only`` to text chunks (answers and the passage
    map leave out the ``fields`` chunk, ADR-0019, rule 7)."""
    conditions = _conditions(p, scope, filters, chunk=True)
    if selected:
        conditions.append("d.id IN (SELECT id FROM matched)")
    if text_only:
        conditions.append("c.kind = 'text'")
    return """
        FROM chunks c
        JOIN documents d ON d.id = c.document_id
        JOIN repositories r ON r.id = d.repository_id
        WHERE """ + "\n          AND ".join(conditions)


def _language(permitted: str, q: str, candidates: str) -> str:
    return f"""
lang AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY rank DESC, id) AS rn
    FROM (
        SELECT c.id, ts_rank_cd(c.tsv, websearch_to_tsquery(
            CAST(c.text_search_config AS regconfig), {q})) AS rank
        {permitted}
          AND ((c.text_search_config = 'german'
                AND c.tsv @@ websearch_to_tsquery('german', {q}))
            OR (c.text_search_config = 'english'
                AND c.tsv @@ websearch_to_tsquery('english', {q}))
            OR (c.text_search_config = 'simple'
                AND c.tsv @@ websearch_to_tsquery('simple', {q})))
        ORDER BY rank DESC, c.id
        LIMIT {candidates}
    ) AS matches
)"""


def _exact(permitted: str, q: str, candidates: str, *, trigram: bool) -> str:
    match = f"c.tsv_simple @@ phraseto_tsquery('simple', {q})"
    if trigram:
        # ``<%`` uses pg_trgm.word_similarity_threshold and the trigram GIN index.
        match = f"({match} OR {q} <% c.text)"
    similarity = f"word_similarity({q}, c.text)" if trigram else "0"
    return f"""
exact AS (
    SELECT id, phrase, ROW_NUMBER() OVER (ORDER BY phrase DESC, similarity DESC, id) AS rn
    FROM (
        SELECT c.id, c.tsv_simple @@ phraseto_tsquery('simple', {q}) AS phrase,
               {similarity} AS similarity
        {permitted}
          AND {match}
        ORDER BY phrase DESC, similarity DESC, c.id
        LIMIT {candidates}
    ) AS matches
)"""


def _vector(permitted: str, vector: str, model: str, candidates: str, minimum: str) -> str:
    return f"""
vec AS (
    SELECT id, document_id, ROW_NUMBER() OVER (ORDER BY distance, id) AS rn
    FROM (
        SELECT c.id, c.document_id, c.embedding <=> {vector} AS distance
        {permitted}
          AND c.embedding_model = {model}
        ORDER BY c.embedding <=> {vector}
        LIMIT {candidates}
    ) AS nearest
    WHERE 1 - distance >= {minimum}
)"""


# --- Boolean filter ---------------------------------------------------------------------------


def _term_match(chunk: str, term: str) -> str:
    """A filter term holds for a chunk: as a phrase in the chunk's language or in ``simple``."""
    return f"""({chunk}.tsv_simple @@ phraseto_tsquery('simple', {term})
            OR ({chunk}.text_search_config = 'german'
                AND {chunk}.tsv @@ phraseto_tsquery('german', {term}))
            OR ({chunk}.text_search_config = 'english'
                AND {chunk}.tsv @@ phraseto_tsquery('english', {term})))"""


@dataclass(frozen=True)
class _CompiledFilter:
    """The filter as SQL; every term is a bound parameter, never part of the statement."""

    condition: str
    """Holds for the document ``d``."""
    hits: str | None
    """Number of positive terms in the chunk ``c``; ``None`` without positive terms."""


def _compile(p: _Params, search_filter: Filter, positive: list[str]) -> _CompiledFilter:
    names: dict[str, str] = {}

    def term(text: str) -> str:
        if text not in names:
            names[text] = p(f"term_{len(names)}", text, Text)
        return names[text]

    def condition(node: Filter) -> str:
        match node:
            case Term(text):
                return (
                    "EXISTS (SELECT 1 FROM chunks x WHERE x.document_id = d.id\n"
                    f"            AND {_term_match('x', term(text))})"
                )
            case AllOf(operands):
                return "(" + "\n        AND ".join(condition(o) for o in operands) + ")"
            case AnyOf(operands):
                return "(" + "\n        OR ".join(condition(o) for o in operands) + ")"
            case Not(operand):
                return f"NOT {condition(operand)}"

    where = condition(search_filter)
    hits = " + ".join(f"CAST({_term_match('c', term(text))} AS integer)" for text in positive)
    return _CompiledFilter(condition=where, hits=hits or None)


def _matched(conditions: list[str], condition: str) -> str:
    """The permitted documents the filter selects, evaluated once per statement."""
    where = "\n      AND ".join([*conditions, condition])
    return f"""
matched AS (
    SELECT d.id
    FROM documents d
    JOIN repositories r ON r.id = d.repository_id
    WHERE {where}
)"""


def _browse(permitted: str, limit: str) -> str:
    """The first text chunk of each permitted document, newest upload first."""
    return f"""
brw AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY uploaded_at DESC, document_id) AS rn
    FROM (
        SELECT DISTINCT ON (c.document_id) c.id, c.document_id, d.uploaded_at
        {permitted}
          AND c.kind = 'text'
        ORDER BY c.document_id, c.seq
    ) AS first
    ORDER BY uploaded_at DESC, document_id
    LIMIT {limit}
)"""


def _selection(permitted: str, candidates: str) -> str:
    """The text chunks of a chosen selection in document order (ADR-0017, rule 10)."""
    return f"""
sel AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY document_id, seq) AS rn
    FROM (
        SELECT c.id, c.document_id, c.seq
        {permitted}
          AND c.kind = 'text'
        ORDER BY c.document_id, c.seq
        LIMIT {candidates}
    ) AS chosen
)"""


def _filtered(hits: str, candidates: str) -> str:
    """The best chunk of each selected document by its number of positive terms."""
    return f"""
flt AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY hits DESC, document_id) AS rn
    FROM (
        SELECT DISTINCT ON (c.document_id) c.id, c.document_id, {hits} AS hits
        FROM chunks c
        JOIN matched m ON m.id = c.document_id
        ORDER BY c.document_id, hits DESC, c.seq
    ) AS best
    WHERE hits > 0
    ORDER BY hits DESC, document_id
    LIMIT {candidates}
)"""


class _Builder:
    """Builds the ``WITH`` clause of the sub-queries and their fusion for one query."""

    def __init__(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        filters: SearchFilter,
        ranking: Ranking,
        embedding_model: str,
        *,
        text_only: bool = False,
        browse_limit: int = DEFAULT_BROWSE_LIMIT,
    ) -> None:
        self.params = _Params()
        self._scope = scope
        self._query = query
        self._filters = filters
        self._ranking = ranking
        self._embedding_model = embedding_model
        self._text_only = text_only
        self._browse_limit = browse_limit

    @property
    def vector(self) -> bool:
        return self._query.vector is not None

    def vector_param(self) -> str:
        assert self._query.vector is not None  # noqa: S101  # only called with a vector
        return self.params("vector", list(self._query.vector), VECTOR(EMBEDDING_DIMENSIONS))

    def model_param(self) -> str:
        return self.params("model", self._embedding_model, Text)

    def with_clause(self) -> str | None:
        """``None`` if no sub-query can run: no match kind, or only semantic without a vector,
        and no boolean filter with a positive term."""
        p, ranking, match, query = self.params, self._ranking, self._filters.match, self._query
        compiled = (
            None
            if query.search_filter is None
            else _compile(p, query.search_filter, query.positive_terms)
        )
        selected = compiled is not None
        permitted = _permitted(
            p, self._scope, self._filters, selected=selected, text_only=self._text_only
        )
        candidates = p("candidates", ranking.candidates, Integer)
        rrf_k = p("rrf_k", ranking.rrf_k, Integer)
        ctes: list[str] = []
        parts: list[str] = []
        document_bonus = ""
        vector_join = ""
        if compiled is not None:
            ctes.append(_matched(_conditions(p, self._scope, self._filters), compiled.condition))
        if query.text is not None:
            q = p("q", query.text, Text)
            if MatchKind.KEYWORD in match:
                ctes.append(_language(permitted, q, candidates))
                weight = p("language_weight", ranking.language_weight, Float)
                parts.append(
                    f"SELECT id, {weight} / ({rrf_k} + rn) AS score, false AS phrase FROM lang"
                )
            if MatchKind.EXACT in match:
                trigram = len(query.text) <= ranking.trigram_max_query_length
                ctes.append(_exact(permitted, q, candidates, trigram=trigram))
                weight = p("exact_weight", ranking.exact_weight, Float)
                parts.append(f"SELECT id, {weight} / ({rrf_k} + rn) AS score, phrase FROM exact")
            if MatchKind.SEMANTIC in match and self.vector:
                minimum = p(
                    "min_similarity",
                    self._filters.min_similarity_above(ranking.min_similarity),
                    Float,
                )
                vector_rows = permitted if self._text_only else permitted + " AND c.kind = 'fields'"
                ctes.append(
                    _vector(
                        vector_rows, self.vector_param(), self.model_param(), candidates, minimum
                    )
                )
                weight = p("vector_weight", ranking.vector_weight, Float)
                if self._text_only:
                    parts.append(
                        f"SELECT id, {weight} / ({rrf_k} + rn) AS score, false AS phrase FROM vec"
                    )
                else:
                    # Include semantic-only documents via their fields row. Award the vector
                    # score once to the document, preserving its strongest lexical excerpt.
                    parts.append("SELECT id, 0.0 AS score, false AS phrase FROM vec")
                    vector_join = (
                        "JOIN chunks c ON c.id = ranked.id LEFT JOIN vec v USING (document_id)"
                    )
                    document_bonus = f" + COALESCE({weight} / ({rrf_k} + MAX(v.rn)), 0)"
        if compiled is not None and compiled.hits is not None:
            ctes.append(_filtered(compiled.hits, candidates))
            weight = p("filter_weight", ranking.filter_weight, Float)
            parts.append(f"SELECT id, {weight} / ({rrf_k} + rn) AS score, false AS phrase FROM flt")
        if self._filters.chosen:
            ctes.append(_selection(permitted, candidates))
            weight = p("selection_weight", ranking.selection_weight, Float)
            parts.append(f"SELECT id, {weight} / ({rrf_k} + rn) AS score, false AS phrase FROM sel")
        if query.browse:
            ctes.append(_browse(permitted, p("browse_limit", self._browse_limit, Integer)))
            parts.append(f"SELECT id, 1.0 / ({rrf_k} + rn) AS score, false AS phrase FROM brw")
        if not parts:
            return None
        union = "\n        UNION ALL ".join(parts)
        ctes.append(f"""
fused AS (
    SELECT ranked.id, SUM(score){document_bonus} AS score, bool_or(phrase) AS phrase
    FROM (
        {union}
    ) AS ranked
    {vector_join}
    GROUP BY ranked.id
)""")
        return "WITH " + ",".join(ctes)


def _facet_values(values: Sequence[Sequence[Any]] | None) -> list[FacetValue]:
    return [FacetValue(id=UUID(str(v[0])), name=str(v[1]), count=int(v[2])) for v in values or []]


def _facet(id_column: str, name_column: str) -> str:
    return f"""(
        SELECT COALESCE(jsonb_agg(jsonb_build_array(id, name, n)
                ORDER BY n DESC, lower(name), id), CAST('[]' AS jsonb))
        FROM (
            SELECT {id_column} AS id, {name_column} AS name, count(*) AS n
            FROM described GROUP BY {id_column}, {name_column}
        ) AS facet
    )"""


def _field_facet(p: _Params, i: int, ref: FieldRef) -> tuple[str, str]:
    """The values and the number of hits without a value of a facet field (REQ-SRCH-11)."""
    template = p(f"facet_{i}_template", ref.template_id, PG_UUID(as_uuid=True))
    key = p(f"facet_{i}_key", ref.key, Text)
    join = (
        f"fv.document_id = x.document_id AND fv.template_id = {template} AND fv.field_key = {key}"
    )
    values = f"""(
        SELECT COALESCE(jsonb_agg(jsonb_build_array(v, n) ORDER BY n DESC, v), CAST('[]' AS jsonb))
        FROM (
            SELECT fv.value_text AS v, count(*) AS n
            FROM described x JOIN field_values fv ON {join}
            GROUP BY fv.value_text
            ORDER BY n DESC, v
            LIMIT {FIELD_FACET_VALUES}
        ) AS facet
    )"""
    missing = f"""(
        SELECT count(*) FROM described x
        WHERE NOT EXISTS (SELECT 1 FROM field_values fv WHERE {join})
    )"""
    return values, missing


class PostgresSearchIndex:
    def __init__(
        self,
        engine: Engine,
        *,
        embedding_model: str,
        ranking: Ranking | None = None,
        browse_limit: int = DEFAULT_BROWSE_LIMIT,
    ) -> None:
        self._engine = engine
        self._embedding_model = embedding_model
        self._ranking = ranking or Ranking()
        self._browse_limit = browse_limit

    def search(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        *,
        filters: SearchFilter = NO_FILTER,
        options: ResultOptions = NO_OPTIONS,
        offset: int,
        limit: int,
    ) -> HitPage:
        builder = self._builder(scope, query, filters)
        with_clause = builder.with_clause()
        if with_clause is None:
            return HitPage(hits=[], total=0)
        p = builder.params
        order = "score DESC, document_id"
        sort_join = ""
        if options.order is not None:
            ref = options.order.field
            template = p("order_template", ref.template_id, PG_UUID(as_uuid=True))
            key = p("order_key", ref.key, Text)
            column = _COLUMN[ref.type]
            sort = f"lower(o.{column})" if column == "value_text" else f"o.{column}"
            direction = "DESC" if options.order.descending else "ASC"
            sort_join = f"""
    LEFT JOIN field_values o ON o.document_id = b.document_id
        AND o.template_id = {template} AND o.field_key = {key}"""
            order = f"sort_value {direction} NULLS LAST, score DESC, document_id"
        else:
            sort = "NULL"
        facet_columns = ""
        for i, ref in enumerate(options.facet_fields):
            values, missing = _field_facet(p, i, ref)
            facet_columns += (
                f",\n           {values} AS field_facet_{i}, {missing} AS field_missing_{i}"
            )
        sql = f"""{with_clause},
best AS (
    SELECT DISTINCT ON (c.document_id) c.document_id, c.page, c.text, f.score,
           CASE WHEN c.kind = 'text' THEN c.id END AS passage_id
    FROM fused f JOIN chunks c ON c.id = f.id
    ORDER BY c.document_id, f.score DESC, c.seq
),
described AS (
    SELECT b.document_id, d.name AS document_name, d.repository_id,
           r.name AS repository_name, b.page, b.text, b.score, b.passage_id,
           d.uploader_id, u.username AS uploader_username, d.uploaded_at,
           {sort} AS sort_value
    FROM best b
    JOIN documents d ON d.id = b.document_id
    JOIN repositories r ON r.id = d.repository_id
    JOIN users u ON u.id = d.uploader_id{sort_join}
)
SELECT total.n AS total, facets.*, hit.*
FROM (SELECT count(*) AS n FROM described) AS total
CROSS JOIN (
    SELECT {_facet("repository_id", "repository_name")} AS repository_facets,
           {_facet("uploader_id", "uploader_username")} AS uploader_facets{facet_columns}
) AS facets
LEFT JOIN LATERAL (
    SELECT document_id, document_name, repository_id, repository_name, page, text, score,
           passage_id, uploader_id, uploader_username, uploaded_at
    FROM described
    ORDER BY {order}
    OFFSET {p("offset", offset, Integer)} LIMIT {p("limit", limit, Integer)}
) AS hit ON true
"""
        rows = self._execute(*p.bind(sql))
        if not rows:
            return HitPage(hits=[], total=0)
        extracted = self._hit_values([row.document_id for row in rows if row.document_id])
        hits = [
            SearchHit(
                document_id=row.document_id,
                document_name=row.document_name,
                repository_id=row.repository_id,
                repository_name=row.repository_name,
                page=row.page,
                excerpt=excerpt(row.text, query.anchor),
                score=float(row.score),
                uploader_id=row.uploader_id,
                uploader_username=row.uploader_username,
                uploaded_at=row.uploaded_at,
                template_name=extracted.get(row.document_id, (None, ()))[0],
                fields=extracted.get(row.document_id, (None, ()))[1],
                passage_id=row.passage_id,
            )
            for row in rows
            if row.document_id is not None
        ]
        first = rows[0]._mapping
        facets = Facets(
            repositories=_facet_values(first["repository_facets"]),
            uploaders=_facet_values(first["uploader_facets"]),
            fields=[
                FieldFacet(
                    field=ref,
                    values=[
                        FieldFacetValue(value=str(v[0]), count=int(v[1]))
                        for v in first[f"field_facet_{i}"] or []
                    ],
                    missing=int(first[f"field_missing_{i}"]),
                )
                for i, ref in enumerate(options.facet_fields)
            ],
        )
        return HitPage(hits=hits, total=rows[0].total, facets=facets)

    def passages(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        *,
        filters: SearchFilter = NO_FILTER,
        limit: int,
    ) -> list[Passage]:
        builder = self._builder(scope, query, filters, text_only=True)
        with_clause = builder.with_clause()
        if with_clause is None:
            return []
        p = builder.params
        similarity = (
            f"CASE WHEN c.embedding_model = {builder.model_param()}"
            f" THEN 1 - (c.embedding <=> {builder.vector_param()}) END"
            if builder.vector
            else "CAST(NULL AS float8)"
        )
        sql = f"""{with_clause}
SELECT c.id AS chunk_id, c.document_id, d.name AS document_name, d.repository_id,
       r.name AS repository_name, c.page, c.text, c.boxes, c.headings, c.seq, c.embedding_version,
       f.score, f.phrase AS exact_match,
       {similarity} AS similarity
FROM fused f
JOIN chunks c ON c.id = f.id
JOIN documents d ON d.id = c.document_id
JOIN repositories r ON r.id = d.repository_id
ORDER BY f.score DESC, c.id
LIMIT {p("limit", limit, Integer)}
"""
        rows = self._execute(*p.bind(sql))
        return self._passages(rows)

    def neighbors(
        self, scope: RepositoryScope, seeds: Sequence[Passage], filters: SearchFilter
    ) -> list[Passage]:
        p = _Params()
        ids = p("seeds", [s.chunk_id for s in seeds], _UUIDS)
        permitted = _permitted(p, scope, filters, text_only=True)
        sql = f"""
WITH anchors AS (
    SELECT c.document_id, c.seq, c.headings {permitted}
      AND c.id = ANY({ids}) AND cardinality(c.headings) > 0
)
SELECT c.id AS chunk_id, c.document_id, d.name AS document_name, d.repository_id,
       r.name AS repository_name, c.page, c.text, c.boxes, c.headings, c.seq,
       c.embedding_version, 0 AS score, false AS exact_match, NULL AS similarity
{permitted}
  AND NOT (c.id = ANY({ids}))
  AND EXISTS (SELECT 1 FROM anchors a WHERE a.document_id = c.document_id
      AND c.seq IN (a.seq - 1, a.seq + 1) AND c.headings = a.headings)
"""
        return self._passages(self._execute(*p.bind(sql)))

    @staticmethod
    def _passages(rows: Sequence[Any]) -> list[Passage]:
        return [
            Passage(
                chunk_id=row.chunk_id,
                document_id=row.document_id,
                document_name=row.document_name,
                repository_id=row.repository_id,
                repository_name=row.repository_name,
                page=row.page,
                text=row.text,
                score=float(row.score),
                exact_match=bool(row.exact_match),
                boxes=tuple(tuple(b) for b in row.boxes),
                headings=tuple(row.headings),
                seq=row.seq,
                embedding_version=row.embedding_version,
                similarity=None if row.similarity is None else float(row.similarity),
            )
            for row in rows
        ]

    def embedded_passages(self, scope: RepositoryScope, *, limit: int) -> EmbeddedPassages:
        p = _Params()
        sql = f"""
SELECT count(*) OVER () AS total, c.id AS chunk_id, c.document_id, d.name AS document_name,
       d.repository_id, r.name AS repository_name, c.page, c.text_search_config, c.text,
       c.embedding
{_permitted(p, scope, NO_FILTER, text_only=True)}
  AND c.embedding_model = {p("model", self._embedding_model, Text)}
ORDER BY d.uploaded_at DESC, d.id, c.seq
LIMIT {p("limit", limit, Integer)}
"""
        statement, values = p.bind(sql)
        rows = self._execute(statement.columns(embedding=VECTOR(EMBEDDING_DIMENSIONS)), values)
        passages = [
            EmbeddedPassage(
                passage=MapPassage(
                    chunk_id=row.chunk_id,
                    document_id=row.document_id,
                    document_name=row.document_name,
                    repository_id=row.repository_id,
                    repository_name=row.repository_name,
                    page=row.page,
                    language=TextSearchConfig(row.text_search_config),
                    text=row.text,
                ),
                vector=tuple(array("f", row.embedding)),
            )
            for row in rows
        ]
        return EmbeddedPassages(passages=passages, total=rows[0].total if rows else 0)

    def _builder(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        filters: SearchFilter,
        *,
        text_only: bool = False,
    ) -> _Builder:
        return _Builder(
            scope,
            query,
            filters,
            self._ranking,
            self._embedding_model,
            text_only=text_only,
            browse_limit=self._browse_limit,
        )

    def _hit_values(
        self, document_ids: list[UUID]
    ) -> dict[UUID, tuple[str | None, tuple[HitField, ...]]]:
        """The template name and values of the hits' documents (REQ-SRCH-13)."""
        if not document_ids:
            return {}
        p = _Params()
        sql = f"""
SELECT e.document_id, t.name AS template_name, t.fields AS template_fields,
       fv.field_key, fv.field_type, fv.value_text, fv.value_number, fv.value_date
FROM document_extractions e
JOIN extraction_templates t ON t.id = e.template_id
LEFT JOIN field_values fv ON fv.document_id = e.document_id
WHERE e.document_id = ANY({p("ids", document_ids, _UUIDS)})
"""
        rows = self._execute(*p.bind(sql))
        names: dict[UUID, str] = {}
        fields: dict[UUID, list[HitField]] = {}
        orders: dict[UUID, dict[str, tuple[int, str]]] = {}
        for row in rows:
            names[row.document_id] = row.template_name
            spec = orders.setdefault(
                row.document_id,
                {f["key"]: (i, f["label"]) for i, f in enumerate(row.template_fields)},
            )
            fields.setdefault(row.document_id, [])
            if row.field_key is None or row.field_key not in spec:
                continue
            field_type = FieldType(row.field_type)
            value = {
                FieldType.TEXT: row.value_text,
                FieldType.CHOICE: row.value_text,
                FieldType.NUMBER: row.value_number,
                FieldType.DATE: row.value_date,
            }[field_type]
            fields[row.document_id].append(
                HitField(row.field_key, spec[row.field_key][1], field_type, value)
            )
        return {
            document_id: (
                name,
                tuple(sorted(fields[document_id], key=lambda f: orders[document_id][f.key][0])),
            )
            for document_id, name in names.items()
        }

    def _execute(
        self, statement: TextClause | TextualSelect, values: dict[str, Any]
    ) -> Sequence[Any]:
        try:
            with self._engine.begin() as connection:
                self._configure(connection)
                return connection.execute(statement, values).all()
        except OperationalError as error:
            # Only the error type: messages can contain connection details.
            logger.warning("Search query failed: %s", type(error).__name__)
            raise ServiceUnavailable("The search index cannot be reached.") from None

    def _configure(self, connection: Connection) -> None:
        """Settings local to the transaction of one search."""
        ranking = self._ranking
        connection.execute(
            text(
                "SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true),"
                " set_config('hnsw.ef_search', :ef_search, true),"
                " set_config('pg_trgm.word_similarity_threshold', :trigram, true)"
            ),
            {
                # The HNSW candidate list must hold at least as many rows as the sub-query's
                # LIMIT; pgvector accepts 1 to 1000.
                "ef_search": str(min(1000, max(40, ranking.candidates))),
                "trigram": str(ranking.trigram_threshold),
            },
        )
