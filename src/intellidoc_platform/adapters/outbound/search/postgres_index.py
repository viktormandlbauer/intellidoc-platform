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
* ``vec``: the nearest chunks of the configured embedding model by cosine distance (HNSW with
  iterative scans, so a restrictive scope does not starve it), then those below the minimum
  similarity are dropped.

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
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import Connection, DateTime, Engine, Float, Integer, Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import OperationalError
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.selectable import TextualSelect

from intellidoc_platform.domain.access import RepositoryScope
from intellidoc_platform.domain.documents import EMBEDDING_DIMENSIONS, TextSearchConfig
from intellidoc_platform.domain.errors import ServiceUnavailable
from intellidoc_platform.domain.maps import EmbeddedPassage, EmbeddedPassages, MapPassage
from intellidoc_platform.domain.search import (
    NO_FILTER,
    Facets,
    FacetValue,
    HitPage,
    MatchKind,
    Passage,
    Ranking,
    SearchFilter,
    SearchHit,
    SearchQuery,
    excerpt,
)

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


def _permitted(p: _Params, scope: RepositoryScope, filters: SearchFilter) -> str:
    """The filter of every sub-query (ADR-0005, ADR-0009, ADR-0017)."""
    conditions = [
        f"d.repository_id = ANY({p('scope', sorted(scope.repository_ids, key=str), _UUIDS)})",
        "d.active",
        "d.processing_status = 'indexed'",
        "r.active",
    ]
    if filters.document_ids is not None:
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
    SELECT id, ROW_NUMBER() OVER (ORDER BY distance, id) AS rn
    FROM (
        SELECT c.id, c.embedding <=> {vector} AS distance
        {permitted}
          AND c.embedding_model = {model}
        ORDER BY c.embedding <=> {vector}
        LIMIT {candidates}
    ) AS nearest
    WHERE 1 - distance >= {minimum}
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
    ) -> None:
        self.params = _Params()
        self._scope = scope
        self._query = query
        self._filters = filters
        self._ranking = ranking
        self._embedding_model = embedding_model

    @property
    def vector(self) -> bool:
        return self._query.vector is not None

    def vector_param(self) -> str:
        assert self._query.vector is not None  # noqa: S101  # only called with a vector
        return self.params("vector", list(self._query.vector), VECTOR(EMBEDDING_DIMENSIONS))

    def model_param(self) -> str:
        return self.params("model", self._embedding_model, Text)

    def with_clause(self) -> str | None:
        """``None`` if no sub-query can run: no match kind, or only semantic without a vector."""
        p, ranking, match = self.params, self._ranking, self._filters.match
        permitted = _permitted(p, self._scope, self._filters)
        q = p("q", self._query.text, Text)
        candidates = p("candidates", ranking.candidates, Integer)
        rrf_k = p("rrf_k", ranking.rrf_k, Integer)
        ctes: list[str] = []
        parts: list[str] = []
        if MatchKind.KEYWORD in match:
            ctes.append(_language(permitted, q, candidates))
            weight = p("language_weight", ranking.language_weight, Float)
            parts.append(
                f"SELECT id, {weight} / ({rrf_k} + rn) AS score, false AS phrase FROM lang"
            )
        if MatchKind.EXACT in match:
            trigram = len(self._query.text) <= ranking.trigram_max_query_length
            ctes.append(_exact(permitted, q, candidates, trigram=trigram))
            weight = p("exact_weight", ranking.exact_weight, Float)
            parts.append(f"SELECT id, {weight} / ({rrf_k} + rn) AS score, phrase FROM exact")
        if MatchKind.SEMANTIC in match and self.vector:
            minimum = p(
                "min_similarity",
                self._filters.min_similarity_above(ranking.min_similarity),
                Float,
            )
            ctes.append(
                _vector(permitted, self.vector_param(), self.model_param(), candidates, minimum)
            )
            weight = p("vector_weight", ranking.vector_weight, Float)
            parts.append(f"SELECT id, {weight} / ({rrf_k} + rn) AS score, false AS phrase FROM vec")
        if not parts:
            return None
        union = "\n        UNION ALL ".join(parts)
        ctes.append(f"""
fused AS (
    SELECT id, SUM(score) AS score, bool_or(phrase) AS phrase
    FROM (
        {union}
    ) AS ranked
    GROUP BY id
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


class PostgresSearchIndex:
    def __init__(
        self, engine: Engine, *, embedding_model: str, ranking: Ranking | None = None
    ) -> None:
        self._engine = engine
        self._embedding_model = embedding_model
        self._ranking = ranking or Ranking()

    def search(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        *,
        filters: SearchFilter = NO_FILTER,
        offset: int,
        limit: int,
    ) -> HitPage:
        builder = self._builder(scope, query, filters)
        with_clause = builder.with_clause()
        if with_clause is None:
            return HitPage(hits=[], total=0)
        p = builder.params
        sql = f"""{with_clause},
best AS (
    SELECT DISTINCT ON (c.document_id) c.document_id, c.page, c.text, f.score
    FROM fused f JOIN chunks c ON c.id = f.id
    ORDER BY c.document_id, f.score DESC, c.seq
),
described AS (
    SELECT b.document_id, d.name AS document_name, d.repository_id,
           r.name AS repository_name, b.page, b.text, b.score,
           d.uploader_id, u.username AS uploader_username, d.uploaded_at
    FROM best b
    JOIN documents d ON d.id = b.document_id
    JOIN repositories r ON r.id = d.repository_id
    JOIN users u ON u.id = d.uploader_id
)
SELECT total.n AS total, facets.repositories AS repository_facets,
       facets.uploaders AS uploader_facets, hit.*
FROM (SELECT count(*) AS n FROM described) AS total
CROSS JOIN (
    SELECT {_facet("repository_id", "repository_name")} AS repositories,
           {_facet("uploader_id", "uploader_username")} AS uploaders
) AS facets
LEFT JOIN LATERAL (
    SELECT document_id, document_name, repository_id, repository_name, page, text, score,
           uploader_id, uploader_username, uploaded_at
    FROM described
    ORDER BY score DESC, document_id
    OFFSET {p("offset", offset, Integer)} LIMIT {p("limit", limit, Integer)}
) AS hit ON true
"""
        rows = self._execute(*p.bind(sql))
        if not rows:
            return HitPage(hits=[], total=0)
        hits = [
            SearchHit(
                document_id=row.document_id,
                document_name=row.document_name,
                repository_id=row.repository_id,
                repository_name=row.repository_name,
                page=row.page,
                excerpt=excerpt(row.text, query.text),
                score=float(row.score),
                uploader_id=row.uploader_id,
                uploader_username=row.uploader_username,
                uploaded_at=row.uploaded_at,
            )
            for row in rows
            if row.document_id is not None
        ]
        facets = Facets(
            repositories=_facet_values(rows[0].repository_facets),
            uploaders=_facet_values(rows[0].uploader_facets),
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
        builder = self._builder(scope, query, filters)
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
       r.name AS repository_name, c.page, c.text, f.score, f.phrase AS exact_match,
       {similarity} AS similarity
FROM fused f
JOIN chunks c ON c.id = f.id
JOIN documents d ON d.id = c.document_id
JOIN repositories r ON r.id = d.repository_id
ORDER BY f.score DESC, c.id
LIMIT {p("limit", limit, Integer)}
"""
        rows = self._execute(*p.bind(sql))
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

    def embedded_passages(self, scope: RepositoryScope, *, limit: int) -> EmbeddedPassages:
        p = _Params()
        sql = f"""
SELECT count(*) OVER () AS total, c.id AS chunk_id, c.document_id, d.name AS document_name,
       d.repository_id, r.name AS repository_name, c.page, c.text_search_config, c.text,
       c.embedding
{_permitted(p, scope, NO_FILTER)}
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
        self, scope: RepositoryScope, query: SearchQuery, filters: SearchFilter
    ) -> _Builder:
        return _Builder(scope, query, filters, self._ranking, self._embedding_model)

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
