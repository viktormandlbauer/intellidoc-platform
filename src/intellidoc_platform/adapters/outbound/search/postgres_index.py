"""``SearchIndex`` in PostgreSQL: full-text search, ``pg_trgm`` and pgvector (ADR-0009).

One statement with three capped sub-queries, each filtered by the repository scope, active
document, status ``indexed`` and active repository before ranking (ADR-0005, rule 4):

* ``lang``: the chunk's language ``tsvector`` against the query parsed in the chunk's own
  configuration, written with literal configurations so the GIN index is used; ranked by
  ``ts_rank_cd``;
* ``exact``: the query as a phrase of the ``simple`` configuration, which keeps identifiers such
  as "2024-117" intact, or, for short queries, a trigram ``word_similarity`` match; phrase matches
  first;
* ``vec``: the nearest chunks of the configured embedding model by cosine distance (HNSW with
  iterative scans, so a restrictive scope does not starve it), then those below the minimum
  similarity are dropped.

With a boolean filter (AND, OR, NOT over terms), a ``matched`` CTE holds the permitted documents
it selects, evaluated per document with one ``EXISTS`` per term; every sub-query is restricted to
them, and a fourth one, ``flt``, adds the best chunk of each by its number of positive terms, so
that a filter alone finds documents. Terms are bound parameters, never part of the statement.

The candidates are fused with weighted Reciprocal Rank Fusion. ``search`` collapses them to the
best chunk per document and counts the documents; ``passages`` returns the top chunks.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import BindParameter, Connection, Engine, Float, Integer, Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import OperationalError
from sqlalchemy.sql.elements import TextClause

from intellidoc_platform.domain.access import RepositoryScope
from intellidoc_platform.domain.documents import EMBEDDING_DIMENSIONS
from intellidoc_platform.domain.errors import ServiceUnavailable
from intellidoc_platform.domain.search import (
    AllOf,
    AnyOf,
    Filter,
    HitPage,
    Not,
    Passage,
    Ranking,
    SearchHit,
    SearchQuery,
    Term,
    excerpt,
)

logger = logging.getLogger(__name__)

# The filter of every sub-query (ADR-0005, ADR-0009).
_PERMITTED = """
    FROM chunks c
    JOIN documents d ON d.id = c.document_id
    JOIN repositories r ON r.id = d.repository_id
    WHERE d.repository_id = ANY(:scope)
      AND d.active AND d.processing_status = 'indexed' AND r.active
"""

# With a boolean filter, every sub-query is also restricted to the documents it selects.
_SELECTED = "      AND d.id IN (SELECT id FROM matched)\n"


def _permitted(filtered: bool) -> str:
    return _PERMITTED + (_SELECTED if filtered else "")


def _language(filtered: bool) -> str:
    return f"""
lang AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY rank DESC, id) AS rn
    FROM (
        SELECT c.id, ts_rank_cd(c.tsv, websearch_to_tsquery(
            CAST(c.text_search_config AS regconfig), :q)) AS rank
        {_permitted(filtered)}
          AND ((c.text_search_config = 'german'
                AND c.tsv @@ websearch_to_tsquery('german', :q))
            OR (c.text_search_config = 'english'
                AND c.tsv @@ websearch_to_tsquery('english', :q))
            OR (c.text_search_config = 'simple'
                AND c.tsv @@ websearch_to_tsquery('simple', :q)))
        ORDER BY rank DESC, c.id
        LIMIT :candidates
    ) AS matches
)"""


def _exact(trigram: bool, filtered: bool) -> str:
    match = "c.tsv_simple @@ phraseto_tsquery('simple', :q)"
    if trigram:
        # ``<%`` uses pg_trgm.word_similarity_threshold and the trigram GIN index.
        match = f"({match} OR :q <% c.text)"
    similarity = "word_similarity(:q, c.text)" if trigram else "0"
    return f"""
exact AS (
    SELECT id, phrase, ROW_NUMBER() OVER (ORDER BY phrase DESC, similarity DESC, id) AS rn
    FROM (
        SELECT c.id, c.tsv_simple @@ phraseto_tsquery('simple', :q) AS phrase,
               {similarity} AS similarity
        {_permitted(filtered)}
          AND {match}
        ORDER BY phrase DESC, similarity DESC, c.id
        LIMIT :candidates
    ) AS matches
)"""


def _vector(filtered: bool) -> str:
    return f"""
vec AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY distance, id) AS rn
    FROM (
        SELECT c.id, c.embedding <=> :vector AS distance
        {_permitted(filtered)}
          AND c.embedding_model = :model
        ORDER BY c.embedding <=> :vector
        LIMIT :candidates
    ) AS nearest
    WHERE 1 - distance >= :min_similarity
)"""


# --- Boolean filter ---------------------------------------------------------------------------


def _term_match(chunk: str, param: str) -> str:
    """A filter term holds for a chunk: as a phrase in the chunk's language or in ``simple``."""
    return f"""({chunk}.tsv_simple @@ phraseto_tsquery('simple', :{param})
            OR ({chunk}.text_search_config = 'german'
                AND {chunk}.tsv @@ phraseto_tsquery('german', :{param}))
            OR ({chunk}.text_search_config = 'english'
                AND {chunk}.tsv @@ phraseto_tsquery('english', :{param})))"""


@dataclass(frozen=True)
class _CompiledFilter:
    """The filter as SQL; every term is a bound parameter, never part of the statement."""

    condition: str
    """Holds for the document ``d``."""
    hits: str | None
    """Number of positive terms in the chunk ``c``; ``None`` without positive terms."""
    terms: dict[str, str]
    """Parameter name to term text."""


def _compile(search_filter: Filter, positive: list[str]) -> _CompiledFilter:
    names: dict[str, str] = {}

    def name(text: str) -> str:
        return names.setdefault(text, f"term_{len(names)}")

    def condition(node: Filter) -> str:
        match node:
            case Term(text):
                return (
                    "EXISTS (SELECT 1 FROM chunks x WHERE x.document_id = d.id\n"
                    f"            AND {_term_match('x', name(text))})"
                )
            case AllOf(operands):
                return "(" + "\n        AND ".join(condition(o) for o in operands) + ")"
            case AnyOf(operands):
                return "(" + "\n        OR ".join(condition(o) for o in operands) + ")"
            case Not(operand):
                return f"NOT {condition(operand)}"

    where = condition(search_filter)
    hits = " + ".join(f"CAST({_term_match('c', name(text))} AS integer)" for text in positive)
    return _CompiledFilter(
        condition=where, hits=hits or None, terms={v: k for k, v in names.items()}
    )


def _matched(condition: str) -> str:
    """The permitted documents the filter selects, evaluated once per statement."""
    return f"""
matched AS (
    SELECT d.id
    FROM documents d
    JOIN repositories r ON r.id = d.repository_id
    WHERE d.repository_id = ANY(:scope)
      AND d.active AND d.processing_status = 'indexed' AND r.active
      AND {condition}
)"""


def _filtered(hits: str) -> str:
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
    LIMIT :candidates
)"""


def _fused(parts: list[str]) -> str:
    union = "\n        UNION ALL ".join(parts)
    return f"""
fused AS (
    SELECT id, SUM(score) AS score, bool_or(phrase) AS phrase
    FROM (
        {union}
    ) AS ranked
    GROUP BY id
)"""


def _with(query: SearchQuery, ranking: Ranking, compiled: _CompiledFilter | None) -> str:
    filtered = compiled is not None
    ctes: list[str] = []
    parts: list[str] = []
    if compiled is not None:
        ctes.append(_matched(compiled.condition))
    if query.text is not None:
        trigram = len(query.text) <= ranking.trigram_max_query_length
        ctes += [_language(filtered), _exact(trigram, filtered)]
        parts += [
            "SELECT id, :language_weight / (:rrf_k + rn) AS score, false AS phrase FROM lang",
            "SELECT id, :exact_weight / (:rrf_k + rn), phrase FROM exact",
        ]
        if query.vector is not None:
            ctes.append(_vector(filtered))
            parts.append("SELECT id, :vector_weight / (:rrf_k + rn), false FROM vec")
    if compiled is not None and compiled.hits is not None:
        ctes.append(_filtered(compiled.hits))
        parts.append("SELECT id, :filter_weight / (:rrf_k + rn) AS score, false AS phrase FROM flt")
    ctes.append(_fused(parts))
    return "WITH " + ",".join(ctes)


_SIMILARITY = """
    CASE WHEN c.embedding_model = :model THEN 1 - (c.embedding <=> :vector) END"""


def _search_statement(
    query: SearchQuery, ranking: Ranking, compiled: _CompiledFilter | None
) -> str:
    return f"""{_with(query, ranking, compiled)},
best AS (
    SELECT DISTINCT ON (c.document_id) c.document_id, c.page, c.text, f.score
    FROM fused f JOIN chunks c ON c.id = f.id
    ORDER BY c.document_id, f.score DESC, c.seq
)
SELECT total.n AS total, hit.*
FROM (SELECT count(*) AS n FROM best) AS total
LEFT JOIN LATERAL (
    SELECT b.document_id, d.name AS document_name, d.repository_id,
           r.name AS repository_name, b.page, b.text, b.score
    FROM best b
    JOIN documents d ON d.id = b.document_id
    JOIN repositories r ON r.id = d.repository_id
    ORDER BY b.score DESC, b.document_id
    OFFSET :offset LIMIT :limit
) AS hit ON true
"""


def _passage_statement(
    query: SearchQuery, ranking: Ranking, compiled: _CompiledFilter | None
) -> str:
    similarity = _SIMILARITY if query.vector is not None else "CAST(NULL AS float8)"
    return f"""{_with(query, ranking, compiled)}
SELECT c.id AS chunk_id, c.document_id, d.name AS document_name, d.repository_id,
       r.name AS repository_name, c.page, c.text, f.score, f.phrase AS exact_match,
       {similarity} AS similarity
FROM fused f
JOIN chunks c ON c.id = f.id
JOIN documents d ON d.id = c.document_id
JOIN repositories r ON r.id = d.repository_id
ORDER BY f.score DESC, c.id
LIMIT :limit
"""


def _compile_query(query: SearchQuery) -> _CompiledFilter | None:
    if query.search_filter is None:
        return None
    return _compile(query.search_filter, query.positive_terms)


class PostgresSearchIndex:
    def __init__(
        self, engine: Engine, *, embedding_model: str, ranking: Ranking | None = None
    ) -> None:
        self._engine = engine
        self._embedding_model = embedding_model
        self._ranking = ranking or Ranking()

    def search(
        self, scope: RepositoryScope, query: SearchQuery, *, offset: int, limit: int
    ) -> HitPage:
        compiled = _compile_query(query)
        statement = self._bind(
            text(_search_statement(query, self._ranking, compiled)), query, compiled
        )
        rows = self._execute(statement, scope, query, compiled, {"offset": offset, "limit": limit})
        total = rows[0].total if rows else 0
        hits = [
            SearchHit(
                document_id=row.document_id,
                document_name=row.document_name,
                repository_id=row.repository_id,
                repository_name=row.repository_name,
                page=row.page,
                excerpt=excerpt(row.text, query.anchor),
                score=float(row.score),
            )
            for row in rows
            if row.document_id is not None
        ]
        return HitPage(hits=hits, total=total)

    def passages(self, scope: RepositoryScope, query: SearchQuery, *, limit: int) -> list[Passage]:
        compiled = _compile_query(query)
        statement = self._bind(
            text(_passage_statement(query, self._ranking, compiled)), query, compiled
        )
        rows = self._execute(statement, scope, query, compiled, {"limit": limit})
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
                similarity=None if row.similarity is None else float(row.similarity),
            )
            for row in rows
        ]

    def _bind(
        self, statement: TextClause, query: SearchQuery, compiled: _CompiledFilter | None
    ) -> TextClause:
        params: list[BindParameter[Any]] = [
            bindparam("scope", type_=ARRAY(PG_UUID(as_uuid=True))),
            bindparam("candidates", type_=Integer),
            bindparam("rrf_k", type_=Integer),
        ]
        if query.text is not None:
            params += [
                bindparam("q", type_=Text),
                bindparam("language_weight", type_=Float),
                bindparam("exact_weight", type_=Float),
            ]
        if compiled is not None:
            params += [bindparam(name, type_=Text) for name in compiled.terms]
            if compiled.hits is not None:
                params.append(bindparam("filter_weight", type_=Float))
        if query.vector is not None:
            params += [
                bindparam("vector", type_=VECTOR(EMBEDDING_DIMENSIONS)),
                bindparam("model", type_=Text),
                bindparam("min_similarity", type_=Float),
                bindparam("vector_weight", type_=Float),
            ]
        return statement.bindparams(*params)

    def _execute(
        self,
        statement: TextClause,
        scope: RepositoryScope,
        query: SearchQuery,
        compiled: _CompiledFilter | None,
        extra: dict[str, Any],
    ) -> Sequence[Any]:
        ranking = self._ranking
        values: dict[str, Any] = {
            "scope": sorted(scope.repository_ids, key=str),
            "candidates": ranking.candidates,
            "rrf_k": ranking.rrf_k,
            **extra,
        }
        if query.text is not None:
            values |= {
                "q": query.text,
                "language_weight": ranking.language_weight,
                "exact_weight": ranking.exact_weight,
            }
        if compiled is not None:
            values |= compiled.terms
            if compiled.hits is not None:
                values["filter_weight"] = ranking.filter_weight
        if query.vector is not None:
            values |= {
                "vector": list(query.vector),
                "model": self._embedding_model,
                "min_similarity": ranking.min_similarity,
                "vector_weight": ranking.vector_weight,
            }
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
