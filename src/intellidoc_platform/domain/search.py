"""Search queries, filters, hits and passages (US-7, REQ-SRCH-1..4, ADR-0009).

The ranking itself happens in the ``SearchIndex`` adapter; this module holds what every adapter
shares: the query, the boolean filter, the result types, the ranking parameters and the excerpt
of a hit.
"""

import re
from dataclasses import dataclass
from uuid import UUID

from intellidoc_platform.domain.documents import Embedding
from intellidoc_platform.domain.errors import InvalidValue

QUERY_MAX_LENGTH = 500
TERM_MAX_LENGTH = 200
FILTER_MAX_TERMS = 20
FILTER_MAX_DEPTH = 6
EXCERPT_MAX_CHARS = 300
_ELLIPSIS = "…"


def search_text(value: str) -> str:
    """A query of 1-500 characters after removing surrounding whitespace (REQ-SRCH-1)."""
    stripped = value.strip()
    if not 1 <= len(stripped) <= QUERY_MAX_LENGTH:
        raise InvalidValue(f"A search query has 1 to {QUERY_MAX_LENGTH} characters.")
    return stripped


# --- Boolean filter ---------------------------------------------------------------------------
#
# A tree of terms combined with AND, OR and NOT that selects documents; the free-text query, if
# any, only ranks them. The tree is evaluated per document: ``AllOf(a, b)`` holds for a document
# with ``a`` on one page and ``b`` on another.


@dataclass(frozen=True)
class Term:
    """Holds for a document with a chunk that contains ``text`` as a phrase.

    A phrase in the chunk's own language (with stemming) or, word for word, in the ``simple``
    text-search configuration, which keeps identifiers such as "2024-117" intact.
    """

    text: str


@dataclass(frozen=True)
class AllOf:
    """AND: holds if every operand holds."""

    operands: "tuple[Filter, ...]"


@dataclass(frozen=True)
class AnyOf:
    """OR: holds if at least one operand holds."""

    operands: "tuple[Filter, ...]"


@dataclass(frozen=True)
class Not:
    """NOT: holds if the operand does not hold."""

    operand: "Filter"


Filter = Term | AllOf | AnyOf | Not


def search_filter(node: Filter) -> Filter:
    """The filter with stripped terms, checked against the limits (US-7 extension).

    At most ``FILTER_MAX_TERMS`` terms of 1 to ``TERM_MAX_LENGTH`` characters, groups with at
    least one operand, and at most ``FILTER_MAX_DEPTH`` levels; these keep the generated query
    small.
    """
    terms = 0

    def check(node: Filter, depth: int) -> Filter:
        nonlocal terms
        if depth > FILTER_MAX_DEPTH:
            raise InvalidValue(f"A search filter has at most {FILTER_MAX_DEPTH} levels.")
        match node:
            case Term(text):
                terms += 1
                if terms > FILTER_MAX_TERMS:
                    raise InvalidValue(f"A search filter has at most {FILTER_MAX_TERMS} terms.")
                stripped = text.strip()
                if not 1 <= len(stripped) <= TERM_MAX_LENGTH:
                    raise InvalidValue(
                        f"A search filter term has 1 to {TERM_MAX_LENGTH} characters."
                    )
                return Term(stripped)
            case AllOf(operands) | AnyOf(operands):
                if not operands:
                    raise InvalidValue("An AND or OR group of a search filter is not empty.")
                checked = tuple(check(operand, depth + 1) for operand in operands)
                return AllOf(checked) if isinstance(node, AllOf) else AnyOf(checked)
            case Not(operand):
                return Not(check(operand, depth + 1))

    return check(node, 1)


def positive_terms(node: Filter) -> list[str]:
    """The texts of the terms under an even number of NOTs, without duplicates, in order.

    These are the terms a matching document is looked for by, and around which excerpts are
    taken; a term under NOT only excludes documents.
    """

    def walk(node: Filter, negated: bool) -> list[str]:
        match node:
            case Term(text):
                return [] if negated else [text]
            case AllOf(operands) | AnyOf(operands):
                return [text for operand in operands for text in walk(operand, negated)]
            case Not(operand):
                return walk(operand, not negated)

    return list(dict.fromkeys(walk(node, False)))


@dataclass(frozen=True)
class SearchQuery:
    """The query text, its vector and the boolean filter (ADR-0009).

    * ``text``: ranks the hits; ``None`` if only the filter was given.
    * ``vector``: the embedded text, if the embedding service answered. Without it the index runs
      only the lexical and exact-term sub-queries.
    * ``search_filter``: only documents for which it holds are hits. Every document it selects
      by one of its positive terms is a candidate, whether or not it matches ``text``.
    """

    text: str | None
    vector: Embedding | None = None
    search_filter: Filter | None = None

    def __post_init__(self) -> None:
        if self.text is None and not self.positive_terms:
            raise ValueError("A search query needs a text or a filter with a positive term.")
        if self.text is None and self.vector is not None:
            raise ValueError("A query vector needs a query text.")

    @property
    def positive_terms(self) -> list[str]:
        return [] if self.search_filter is None else positive_terms(self.search_filter)

    @property
    def anchor(self) -> str:
        """The text excerpts are taken around: the query text, else the positive terms."""
        return self.text if self.text is not None else " ".join(self.positive_terms)


@dataclass(frozen=True)
class Ranking:
    """Parameters of the hybrid query (ADR-0009); provisional until the NFR-3 evaluation.

    * ``candidates``: at most this many chunks per sub-query.
    * ``min_similarity``: vector candidates below this cosine similarity are dropped.
    * ``rrf_k`` and the weights: Reciprocal Rank Fusion, a chunk scores
      ``weight / (rrf_k + rank)`` in every sub-query it appears in; exact-term matches are boosted.
      ``filter_weight`` is for the filter sub-query: the best chunk of each document the filter
      selects, ranked by how many positive terms it contains.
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
    filter_weight: float = 1.0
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


@dataclass(frozen=True)
class HitPage:
    hits: list[SearchHit]
    total: int
    """Number of documents in the whole (capped) result list, not only on this page."""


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
