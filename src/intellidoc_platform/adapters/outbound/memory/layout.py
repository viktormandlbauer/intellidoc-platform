"""In-memory ``PassageLayout`` for unit tests (ADR-0018).

Deterministic and dependency-free: a vector's point is its first two components, a query's point
likewise; neighbours by dot product of unit vectors, most similar first, ties by position.
``calls`` counts layouts.
"""

from collections.abc import Sequence

from intellidoc_platform.domain.documents import Embedding
from intellidoc_platform.domain.maps import Layout, Neighbour, Point, QueryPlacement


class InMemoryLayout:
    def __init__(self) -> None:
        self.calls = 0

    def layout(
        self, vectors: Sequence[Embedding], query: Embedding | None, *, neighbours: int
    ) -> Layout:
        self.calls += 1
        points = [_point(v) for v in vectors]
        if query is None or not vectors:
            return Layout(points=points, query=None)
        similarities = [sum(a * b for a, b in zip(v, query, strict=True)) for v in vectors]
        order = sorted(range(len(vectors)), key=lambda i: (-similarities[i], i))[:neighbours]
        nearest = [Neighbour(index=i, similarity=similarities[i]) for i in order]
        return Layout(points=points, query=QueryPlacement(point=_point(query), nearest=nearest))


def _point(vector: Embedding) -> Point:
    return Point(vector[0], vector[1] if len(vector) > 1 else 0.0)
