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

The candidates are fused with weighted Reciprocal Rank Fusion. ``search`` collapses them to the
best chunk per document and counts the documents; ``passages`` returns the top chunks.
"""

import logging
from collections.abc import Sequence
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
    HitPage,
    Passage,
    Ranking,
    SearchHit,
    SearchQuery,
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

_LANGUAGE = f"""
lang AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY rank DESC, id) AS rn
    FROM (
        SELECT c.id, ts_rank_cd(c.tsv, websearch_to_tsquery(
            CAST(c.text_search_config AS regconfig), :q)) AS rank
        {_PERMITTED}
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


def _exact(trigram: bool) -> str:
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
        {_PERMITTED}
          AND {match}
        ORDER BY phrase DESC, similarity DESC, c.id
        LIMIT :candidates
    ) AS matches
)"""


_VECTOR = f"""
vec AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY distance, id) AS rn
    FROM (
        SELECT c.id, c.embedding <=> :vector AS distance
        {_PERMITTED}
          AND c.embedding_model = :model
        ORDER BY c.embedding <=> :vector
        LIMIT :candidates
    ) AS nearest
    WHERE 1 - distance >= :min_similarity
)"""


def _fused(vector: bool) -> str:
    parts = [
        "SELECT id, :language_weight / (:rrf_k + rn) AS score, false AS phrase FROM lang",
        "SELECT id, :exact_weight / (:rrf_k + rn), phrase FROM exact",
    ]
    if vector:
        parts.append("SELECT id, :vector_weight / (:rrf_k + rn), false FROM vec")
    union = "\n        UNION ALL ".join(parts)
    return f"""
fused AS (
    SELECT id, SUM(score) AS score, bool_or(phrase) AS phrase
    FROM (
        {union}
    ) AS ranked
    GROUP BY id
)"""


def _with(query: SearchQuery, ranking: Ranking) -> str:
    vector = query.vector is not None
    trigram = len(query.text) <= ranking.trigram_max_query_length
    ctes = [_LANGUAGE, _exact(trigram), *([_VECTOR] if vector else []), _fused(vector)]
    return "WITH " + ",".join(ctes)


_SIMILARITY = """
    CASE WHEN c.embedding_model = :model THEN 1 - (c.embedding <=> :vector) END"""


def _search_statement(query: SearchQuery, ranking: Ranking) -> str:
    return f"""{_with(query, ranking)},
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


def _passage_statement(query: SearchQuery, ranking: Ranking) -> str:
    similarity = _SIMILARITY if query.vector is not None else "CAST(NULL AS float8)"
    return f"""{_with(query, ranking)}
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
        statement = self._bind(text(_search_statement(query, self._ranking)), query)
        rows = self._execute(statement, scope, query, {"offset": offset, "limit": limit})
        total = rows[0].total if rows else 0
        hits = [
            SearchHit(
                document_id=row.document_id,
                document_name=row.document_name,
                repository_id=row.repository_id,
                repository_name=row.repository_name,
                page=row.page,
                excerpt=excerpt(row.text, query.text),
                score=float(row.score),
            )
            for row in rows
            if row.document_id is not None
        ]
        return HitPage(hits=hits, total=total)

    def passages(self, scope: RepositoryScope, query: SearchQuery, *, limit: int) -> list[Passage]:
        statement = self._bind(text(_passage_statement(query, self._ranking)), query)
        rows = self._execute(statement, scope, query, {"limit": limit})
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

    def _bind(self, statement: TextClause, query: SearchQuery) -> TextClause:
        params: list[BindParameter[Any]] = [
            bindparam("scope", type_=ARRAY(PG_UUID(as_uuid=True))),
            bindparam("q", type_=Text),
            bindparam("candidates", type_=Integer),
            bindparam("rrf_k", type_=Integer),
            bindparam("language_weight", type_=Float),
            bindparam("exact_weight", type_=Float),
        ]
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
        extra: dict[str, Any],
    ) -> Sequence[Any]:
        ranking = self._ranking
        values: dict[str, Any] = {
            "scope": sorted(scope.repository_ids, key=str),
            "q": query.text,
            "candidates": ranking.candidates,
            "rrf_k": ranking.rrf_k,
            "language_weight": ranking.language_weight,
            "exact_weight": ranking.exact_weight,
            **extra,
        }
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
