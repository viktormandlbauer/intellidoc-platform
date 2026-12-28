"""Search queries, filters, hits and passages (US-7, US-17, REQ-SRCH-1..9, ADR-0009, ADR-0017).

The ranking itself happens in the ``SearchIndex`` adapter; this module holds what every adapter
shares: the query, the boolean filter, the metadata filter, the result types, the ranking
parameters and the excerpt of a hit.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from intellidoc_platform.domain.documents import Embedding, PageBox
from intellidoc_platform.domain.errors import InvalidValue
from intellidoc_platform.domain.fields import FieldType, Value

QUERY_MAX_LENGTH = 500
TERM_MAX_LENGTH = 200
FILTER_MAX_TERMS = 20
FILTER_MAX_DEPTH = 6
EXCERPT_MAX_CHARS = 300
NAME_FILTER_MAX_LENGTH = 255
FILTER_IDS_MAX = 1000
FIELD_CONDITIONS_MAX = 10
FIELD_FACETS_MAX = 3
FIELD_FACET_VALUES = 20
ANY_OF_MAX = 50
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
        if self.text is None and self.vector is not None:
            raise ValueError("A query vector needs a query text.")

    @property
    def positive_terms(self) -> list[str]:
        return [] if self.search_filter is None else positive_terms(self.search_filter)

    @property
    def browse(self) -> bool:
        """Neither text nor a positive term: all documents the filters let through, newest
        first (REQ-SRCH-10, ADR-0019, rule 8)."""
        return self.text is None and not self.positive_terms

    @property
    def anchor(self) -> str:
        """The text excerpts are taken around: the query text, else the positive terms."""
        return self.text if self.text is not None else " ".join(self.positive_terms)


class MatchKind(StrEnum):
    """The sub-queries of the hybrid search (ADR-0009) a search may run (REQ-SRCH-8)."""

    KEYWORD = "keyword"
    """Full-text match in the chunk's language configuration."""
    EXACT = "exact"
    """The query as a phrase of the ``simple`` configuration, or a trigram match."""
    SEMANTIC = "semantic"
    """Cosine similarity of the query's embedding to the chunk's."""


ALL_MATCH_KINDS = frozenset(MatchKind)


# --- Extracted fields (US-23, REQ-SRCH-10..13, ADR-0019) ---------------------------------------


class FieldOperator(StrEnum):
    EQUALS = "equals"
    """Text and choice: case-insensitive; number and date: equal."""
    CONTAINS = "contains"
    """Text: case-insensitive substring."""
    AT_LEAST = "at_least"
    BELOW = "below"
    ANY_OF = "any_of"
    """Choice: one of the listed choices."""
    HAS_VALUE = "has_value"


OPERATORS: dict[FieldType, frozenset[FieldOperator]] = {
    FieldType.TEXT: frozenset(
        {FieldOperator.EQUALS, FieldOperator.CONTAINS, FieldOperator.HAS_VALUE}
    ),
    FieldType.NUMBER: frozenset(
        {FieldOperator.EQUALS, FieldOperator.AT_LEAST, FieldOperator.BELOW, FieldOperator.HAS_VALUE}
    ),
    FieldType.DATE: frozenset(
        {FieldOperator.EQUALS, FieldOperator.AT_LEAST, FieldOperator.BELOW, FieldOperator.HAS_VALUE}
    ),
    FieldType.CHOICE: frozenset(
        {FieldOperator.EQUALS, FieldOperator.ANY_OF, FieldOperator.HAS_VALUE}
    ),
}
"""The operators each field type supports (REQ-SRCH-10)."""


@dataclass(frozen=True)
class FieldRef:
    """A field of a template, with its type."""

    template_id: UUID
    key: str
    type: FieldType


@dataclass(frozen=True)
class FieldCondition:
    """Holds for a document whose value of ``field`` satisfies ``operator`` with ``values``:
    none for ``has_value``, one or more for ``any_of``, one otherwise. Values are converted to
    the field's type by the caller."""

    field: FieldRef
    operator: FieldOperator
    values: tuple[Value, ...] = ()

    def __post_init__(self) -> None:
        if self.operator not in OPERATORS[self.field.type]:
            raise InvalidValue(
                f"Operator '{self.operator}' does not apply to {self.field.type} fields."
            )
        if self.operator is FieldOperator.HAS_VALUE:
            expected = len(self.values) == 0
        elif self.operator is FieldOperator.ANY_OF:
            expected = 1 <= len(self.values) <= ANY_OF_MAX
        else:
            expected = len(self.values) == 1
        if not expected:
            raise InvalidValue(f"Wrong number of values for operator '{self.operator}'.")


@dataclass(frozen=True)
class FieldOrder:
    """Order hits by a field's value instead of relevance; empty values last (REQ-SRCH-12)."""

    field: FieldRef
    descending: bool = False


@dataclass(frozen=True)
class ResultOptions:
    """What a result list shows beyond hits: field facets and the order (REQ-SRCH-11, -12)."""

    facet_fields: tuple[FieldRef, ...] = ()
    order: FieldOrder | None = None

    def __post_init__(self) -> None:
        if len(self.facet_fields) > FIELD_FACETS_MAX:
            raise InvalidValue(f"A search has at most {FIELD_FACETS_MAX} field facets.")
        if any(f.type not in (FieldType.TEXT, FieldType.CHOICE) for f in self.facet_fields):
            raise InvalidValue("Only text and choice fields are facets.")


NO_OPTIONS = ResultOptions()


@dataclass(frozen=True)
class SearchFilter:
    """Narrows a search inside its ``RepositoryScope``; it never widens it (ADR-0017).

    Every set condition must hold (AND); ``None`` means "no condition". An empty set of
    document or uploader IDs matches nothing. The index applies the conditions inside every
    sub-query, before ranking, counting and facets (REQ-SRCH-7).

    * ``name_contains``: case-insensitive substring of the document name.
    * ``uploaded_from`` (inclusive) and ``uploaded_before`` (exclusive): upload time range.
    * ``match``: the sub-queries to run; the vector sub-query also needs a query vector.
    * ``min_similarity``: takes effect only above the configured minimum (REQ-SRCH-8).
    * ``chunk_ids``: the selection of a context (ADR-0017, rule 9). With it, a chunk passes if
      its document is one of ``document_ids`` (if set) **or** it is one of ``chunk_ids``; every
      other condition still applies. Without it, ``document_ids`` alone restricts the documents.
    * ``chosen``: the user chose the selected documents and chunks (a context, ADR-0017,
      rule 10). Similarity then ranks the passages but excludes none: the vector sub-query has
      no minimum similarity, and answers use the passages without the relevance threshold.
    """

    document_ids: frozenset[UUID] | None = None
    chunk_ids: frozenset[UUID] | None = None
    uploader_ids: frozenset[UUID] | None = None
    name_contains: str | None = None
    uploaded_from: datetime | None = None
    uploaded_before: datetime | None = None
    match: frozenset[MatchKind] = field(default=ALL_MATCH_KINDS)
    min_similarity: float | None = None
    fields: tuple[FieldCondition, ...] = ()
    """Field conditions, combined by AND (REQ-SRCH-10)."""
    fields_match_nothing: bool = False
    """A condition names a template the Principal cannot see (REQ-SRCH-10)."""
    chosen: bool = False

    def __post_init__(self) -> None:
        if len(self.fields) > FIELD_CONDITIONS_MAX:
            raise InvalidValue(f"A search has at most {FIELD_CONDITIONS_MAX} field conditions.")
        if not self.match:
            raise InvalidValue("A search needs at least one kind of match.")
        for ids in (self.document_ids, self.uploader_ids, self.chunk_ids):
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
        return self.selection_empty or self.uploader_ids == frozenset() or self.fields_match_nothing

    @property
    def selection_empty(self) -> bool:
        """No document and no chunk is selected."""
        if self.chunk_ids is None:
            return self.document_ids == frozenset()
        return not self.chunk_ids and not self.document_ids

    def selects(self, document_id: UUID, chunk_id: UUID) -> bool:
        """Whether the document and chunk conditions let the chunk through."""
        if self.chunk_ids is None:
            return self.document_ids is None or document_id in self.document_ids
        return chunk_id in self.chunk_ids or (
            self.document_ids is not None and document_id in self.document_ids
        )

    def min_similarity_above(self, configured: float) -> float:
        """The requested minimum similarity if it is stricter than ``configured``; no minimum
        (the lowest cosine similarity) for a chosen selection."""
        if self.chosen:
            return -1.0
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
      ``filter_weight`` is for the filter sub-query: the best chunk of each document the filter
      selects, ranked by how many positive terms it contains.
      ``selection_weight`` is for the selection sub-query of a chosen selection (a context): its
      text chunks in document order, so every chosen passage is a candidate even if nothing in it
      matches the question; low, so that matching passages rank first.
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
    selection_weight: float = 0.25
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
class HitField:
    """An extracted value of a hit's document, with its field's label (REQ-SRCH-13)."""

    key: str
    label: str
    type: FieldType
    value: Value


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
    template_name: str | None = None
    fields: tuple[HitField, ...] = ()
    passage_id: UUID | None = None
    """The chunk of the best passage, which a context can select (ADR-0017, rule 9); ``None``
    if it is the ``fields`` chunk, which is never a passage."""


@dataclass(frozen=True)
class FacetValue:
    """One value of a facet and the number of hits (documents) that have it (REQ-SRCH-9)."""

    id: UUID
    name: str
    count: int


@dataclass(frozen=True)
class FieldFacetValue:
    value: str
    count: int


@dataclass(frozen=True)
class FieldFacet:
    """Hits per value of a field, at most ``FIELD_FACET_VALUES`` by descending count, then
    value; ``missing``: hits without a value (REQ-SRCH-11)."""

    field: FieldRef
    values: list[FieldFacetValue]
    missing: int


@dataclass(frozen=True)
class Facets:
    """Hits of the whole filtered result list per repository and per uploader, each ordered by
    descending count, then name (case-insensitive), then ID; and per value of requested
    fields."""

    repositories: list[FacetValue] = field(default_factory=list)
    uploaders: list[FacetValue] = field(default_factory=list)
    fields: list[FieldFacet] = field(default_factory=list)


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
    boxes: tuple[PageBox, ...] = ()
    headings: tuple[str, ...] = ()
    seq: int = -1
    embedding_version: int = 1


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
