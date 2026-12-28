"""Use case of US-19: the passage map (REQ-MAP-1..3, ADR-0018).

The scope is read like for search, on every request and without a cache (ADR-0005); only the
embedded passages of that scope are laid out. A question is embedded like a search query; if
that fails, the map is returned without it and ``semantic`` is false.
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from intellidoc_platform.application.ports import (
    Embedder,
    EmbeddingFailed,
    PassageLayout,
    SearchIndex,
    UnitOfWorkFactory,
)
from intellidoc_platform.application.search import DEFAULT_EMBEDDING_TIMEOUT_SECONDS, read_scope
from intellidoc_platform.domain.documents import Embedding
from intellidoc_platform.domain.maps import (
    MAP_MAX_PASSAGES,
    MAP_NEIGHBOURS,
    MapPassage,
    Point,
    QueryPlacement,
)
from intellidoc_platform.domain.search import search_text
from intellidoc_platform.domain.users import Principal

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MapThresholds:
    """Minimum similarities of a semantic search match and of a passage for answers."""

    search: float
    answer: float


@dataclass(frozen=True)
class PlacedQuestion:
    text: str
    placement: QueryPlacement


@dataclass(frozen=True)
class PassageMap:
    passages: list[MapPassage]
    points: list[Point]
    """One per passage, in the same order."""
    total: int
    """Embedded passages in scope; more than ``len(passages)`` if the map is capped."""
    question: PlacedQuestion | None
    semantic: bool
    """``False`` if a question was asked but could not be embedded."""
    thresholds: MapThresholds


class PassageMapping:
    def __init__(
        self,
        unit_of_work: UnitOfWorkFactory,
        index: SearchIndex,
        embedder: Embedder,
        layout: PassageLayout,
        thresholds: MapThresholds,
        *,
        embedding_timeout: float = DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
        max_passages: int = MAP_MAX_PASSAGES,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._index = index
        self._embedder = embedder
        self._layout = layout
        self._thresholds = thresholds
        self._embedding_timeout = embedding_timeout
        self._max_passages = max_passages

    def map(
        self,
        principal: Principal,
        repository_ids: Collection[UUID] | None = None,
        *,
        question: str | None = None,
    ) -> PassageMap:
        """The map of the passages the Principal may search, with the question placed in it.

        REQ-MAP-1..3, REQ-ACL-5, REQ-ACL-6. A requested repository without a role gives
        ``NotFound``; an empty scope gives an empty map without querying the index.
        """
        text = None if question is None else search_text(question)
        scope = read_scope(self._unit_of_work, principal, repository_ids)
        if scope is None:
            return self._empty()
        embedded = self._index.embedded_passages(scope, limit=self._max_passages)
        if not embedded.passages:
            return self._empty()
        vector = None if text is None else self._embed(text)
        layout = self._layout.layout(
            [e.vector for e in embedded.passages], vector, neighbours=MAP_NEIGHBOURS
        )
        placed = None
        if text is not None and layout.query is not None:
            placed = PlacedQuestion(text=text, placement=layout.query)
        return PassageMap(
            passages=[e.passage for e in embedded.passages],
            points=layout.points,
            total=embedded.total,
            question=placed,
            semantic=text is None or vector is not None,
            thresholds=self._thresholds,
        )

    def _empty(self) -> PassageMap:
        # No passage to compare a question with, so it is not embedded either.
        return PassageMap(
            passages=[],
            points=[],
            total=0,
            question=None,
            semantic=True,
            thresholds=self._thresholds,
        )

    def _embed(self, text: str) -> Embedding | None:
        try:
            return self._embedder.embed_query(text, timeout=self._embedding_timeout)
        except EmbeddingFailed as error:
            # The reason only: it never contains the question (CONTRIBUTING.md, logging).
            logger.warning("Question embedding for the map failed: %s", error)
            return None
