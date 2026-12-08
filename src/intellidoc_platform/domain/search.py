"""Search queries, filters, hits and passages (US-7, US-17, REQ-SRCH-1..8, ADR-0009, ADR-0017).

The ranking itself happens in the ``SearchIndex`` adapter; this module holds what every adapter
shares: the query, the filter, the result types, the ranking parameters and the excerpt of a hit.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from intellidoc_platform.domain.documents import Embedding
from intellidoc_platform.domain.errors import InvalidValue

QUERY_MAX_LENGTH = 500
EXCERPT_MAX_CHARS = 300
NAME_FILTER_MAX_LENGTH = 255
FILTER_IDS_MAX = 1000
_ELLIPSIS = "…"


def search_text(value: str) -> str:
    """A query of 1-500 characters after removing surrounding whitespace (REQ-SRCH-1)."""
    stripped = value.strip()
    if not 1 <= len(stripped) <= QUERY_MAX_LENGTH:
        raise InvalidValue(f"A search query has 1 to {QUERY_MAX_LENGTH} characters.")
    return stripped


@dataclass(frozen=True)
class SearchQuery:
    """The query text and, if the embedding service answered, its vector (ADR-0009).

    Without a vector the index runs only the lexical and exact-term sub-queries.
    """

    text: str
    vector: Embedding | None = None


class MatchKind(StrEnum):
    """The sub-queries of the hybrid search (ADR-0009) a search may run (REQ-SRCH-7)."""

    KEYWORD = "keyword"
    """Full-text match in the chunk's language configuration."""
    EXACT = "exact"
    """The query as a phrase of the ``simple`` configuration, or a trigram match."""
    SEMANTIC = "semantic"
    """Cosine similarity of the query's embedding to the chunk's."""


ALL_MATCH_KINDS = frozenset(MatchKind)


@dataclass(frozen=True)
class SearchFilter:
    """Narrows a search inside its ``RepositoryScope``; it never widens it (ADR-0017).

    Every set condition must hold (AND); ``None`` means "no condition". An empty set of
    document or uploader IDs matches nothing. The index applies the conditions inside every
    sub-query, before ranking, counting and facets (REQ-SRCH-6).

    * ``name_contains``: case-insensitive substring of the document name.
    * ``uploaded_from`` (inclusive) and ``uploaded_before`` (exclusive): upload time range.
    * ``match``: the sub-queries to run; the vector sub-query also needs a query vector.
    * ``min_similarity``: takes effect only above the configured minimum (REQ-SRCH-7).
    """

    document_ids: frozenset[UUID] | None = None
    uploader_ids: frozenset[UUID] | None = None
    name_contains: str | None = None
    uploaded_from: datetime | None = None
    uploaded_before: datetime | None = None
    match: frozenset[MatchKind] = field(default=ALL_MATCH_KINDS)
    min_similarity: float | None = None

    def __post_init__(self) -> None:
        if not self.match:
            raise InvalidValue("A search needs at least one kind of match.")
        for ids in (self.document_ids, self.uploader_ids):
            if ids is not None and len(ids) > FILTER_IDS_MAX:
                raise InvalidValue(f"A filter lists at most {FILTER_IDS_MAX} IDs.")
        if self.name_contains is not None and not (
            1 <= len(self.name_contains) <= NAME_FILTER_MAX_LENGTH
        ):
            raise InvalidValue(f"A name filter has 1 to {NAME_FILTER_MAX_LENGTH} characters.")
        for moment in (self.uploaded_from, self.uploaded_before):
            if moment is not None and moment.tzinfo is None:
                raise InvalidValue("Upload times need a time zone.")
        if (
            self.uploaded_from is not None
            and self.uploaded_before is not None
            and self.uploaded_from >= self.uploaded_before
        ):
            raise InvalidValue("The upload time range is empty.")
        if self.min_similarity is not None and not 0.0 <= self.min_similarity <= 1.0:
            raise InvalidValue("The minimum similarity is between 0 and 1.")

    @property
    def matches_nothing(self) -> bool:
        """An empty ID list: the search has nothing to look at and the index is not queried."""
        return self.document_ids == frozenset() or self.uploader_ids == frozenset()

    def min_similarity_above(self, configured: float) -> float:
        """The requested minimum similarity if it is stricter than ``configured``."""
        if self.min_similarity is None:
            return configured
        return max(configured, self.min_similarity)


def name_filter(value: str | None) -> str | None:
    """The name filter without surrounding whitespace; empty means no filter."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


NO_FILTER = SearchFilter()


@dataclass(frozen=True)
class Ranking:
    """Parameters of the hybrid query (ADR-0009); provisional until the NFR-3 evaluation.

    * ``candidates``: at most this many chunks per sub-query.
    * ``min_similarity``: vector candidates below this cosine similarity are dropped.
    * ``rrf_k`` and the weights: Reciprocal Rank Fusion, a chunk scores
      ``weight / (rrf_k + rank)`` in every sub-query it appears in; exact-term matches are boosted.
    * ``trigram_threshold``: minimum ``word_similarity`` of the query to a chunk for a
      trigram match in the exact-term sub-query; only for queries of at most
      ``trigram_max_query_length`` characters, the identifier-like queries it is meant for.
    """

    candidates: int = 100
    min_similarity: float = 0.5
    rrf_k: int = 60
    language_weight: float = 1.0
    exact_weight: float = 2.0
    vector_weight: float = 1.0
    trigram_threshold: float = 0.6
    trigram_max_query_length: int = 100

    def __post_init__(self) -> None:
        if self.candidates < 1:
            raise ValueError("candidates must be at least 1")
        if not -1.0 <= self.min_similarity <= 1.0:
            raise ValueError("min_similarity must be between -1 and 1")
        if self.rrf_k < 0:
            raise ValueError("rrf_k must not be negative")
        if not 0.0 <= self.trigram_threshold <= 1.0:
            raise ValueError("trigram_threshold must be between 0 and 1")


@dataclass(frozen=True)
class SearchHit:
    """One document of a result list, with page and excerpt of its best passage (REQ-SRCH-3)."""

    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int
    excerpt: str
    score: float
    """Fused score of the best passage; orders the hits of one result list."""
    uploader_id: UUID
    uploader_username: str
    uploaded_at: datetime


@dataclass(frozen=True)
class FacetValue:
    """One value of a facet and the number of hits (documents) that have it (REQ-SRCH-8)."""

    id: UUID
    name: str
    count: int


@dataclass(frozen=True)
class Facets:
    """Hits of the whole filtered result list per repository and per uploader, each ordered by
    descending count, then name (case-insensitive), then ID."""

    repositories: list[FacetValue] = field(default_factory=list)
    uploaders: list[FacetValue] = field(default_factory=list)


@dataclass(frozen=True)
class HitPage:
    hits: list[SearchHit]
    total: int
    """Number of documents in the whole (capped) result list, not only on this page."""
    facets: Facets = field(default_factory=Facets)


@dataclass(frozen=True)
class Passage:
    """A fused chunk for generated answers, not collapsed per document (ADR-0009, ADR-0010)."""

    chunk_id: UUID
    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int
    text: str
    score: float
    exact_match: bool
    """The chunk contains the query as a phrase of the ``simple`` text-search configuration."""
    similarity: float | None
    """Cosine similarity to the query vector; ``None`` without a query vector or if the chunk
    has no embedding of the configured model."""


def excerpt(text: str, query: str, max_chars: int = EXCERPT_MAX_CHARS) -> str:
    """A part of ``text`` of at most ``max_chars`` characters around the first query match.

    Whitespace is collapsed. The query as a whole is looked for first, then each of its words;
    without a match (a purely semantic hit) the excerpt starts at the beginning. Cuts are moved
    to word boundaries and marked with an ellipsis.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    budget = max_chars - 2 * len(_ELLIPSIS)
    anchor = _first_match(collapsed, query)
    start = max(0, anchor - budget // 3)
    if start > 0:
        space = collapsed.find(" ", start, anchor + 1)
        start = space + 1 if space != -1 else start
    end = min(len(collapsed), start + budget)
    if end < len(collapsed):
        space = collapsed.rfind(" ", max(start, anchor) + 1, end)
        end = space if space != -1 else end
    part = collapsed[start:end].strip()
    return (_ELLIPSIS if start > 0 else "") + part + (_ELLIPSIS if end < len(collapsed) else "")


def _first_match(text: str, query: str) -> int:
    phrase = re.search(re.escape(" ".join(query.split())), text, re.IGNORECASE)
    if phrase is not None:
        return phrase.start()
    positions = [
        match.start()
        for word in set(re.findall(r"\w{2,}", query))
        if (match := re.search(re.escape(word), text, re.IGNORECASE)) is not None
    ]
    return min(positions, default=0)
