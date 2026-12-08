"""The passage map of US-19: passages and a question laid out in two dimensions (ADR-0018)."""

from dataclasses import dataclass
from uuid import UUID

from intellidoc_platform.domain.documents import Embedding, TextSearchConfig

MAP_MAX_PASSAGES = 2000
"""Passages in one map, those of the most recently uploaded documents (REQ-MAP-2)."""

MAP_NEIGHBOURS = 10
"""Most similar passages returned for a question (REQ-MAP-3)."""


@dataclass(frozen=True)
class MapPassage:
    """A passage on the map, with what a reader needs to recognise it (REQ-MAP-1)."""

    chunk_id: UUID
    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int
    language: TextSearchConfig
    text: str


@dataclass(frozen=True)
class EmbeddedPassage:
    passage: MapPassage
    vector: Embedding


@dataclass(frozen=True)
class EmbeddedPassages:
    """The embedded passages of a scope, newest documents first, and how many there are."""

    passages: list[EmbeddedPassage]
    total: int


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True)
class Neighbour:
    index: int
    """Position of the passage in the map's passage list."""
    similarity: float
    """Cosine similarity of the full vectors, not of the positions."""


@dataclass(frozen=True)
class QueryPlacement:
    point: Point
    nearest: list[Neighbour]
    """Most similar first."""


@dataclass(frozen=True)
class Layout:
    points: list[Point]
    """One point per passage, in the order of the passages."""
    query: QueryPlacement | None


MAP_EXCERPT_LENGTH = 240
"""Characters of a passage shown on the map, from its start (REQ-MAP-1)."""


def map_excerpt(text: str) -> str:
    """The start of a passage on one line, cut at ``MAP_EXCERPT_LENGTH`` with an ellipsis."""
    flat = " ".join(text.split())
    if len(flat) <= MAP_EXCERPT_LENGTH:
        return flat
    return flat[: MAP_EXCERPT_LENGTH - 1].rstrip() + "…"
