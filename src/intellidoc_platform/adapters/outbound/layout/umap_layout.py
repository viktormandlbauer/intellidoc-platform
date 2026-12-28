"""``PassageLayout`` with UMAP (ADR-0018).

Fits UMAP with the cosine metric and a fixed seed per set of vectors and keeps the fitted model
in a small cache keyed by a hash of the vectors, so the same passages keep their points and a
question is placed with the cached model's ``transform``. One fit or transform runs at a time.
Similarities are computed on the full vectors.

Importing umap compiles numba code for about half a minute, so it is imported on first use;
``warm_up`` does that ahead of time, in a background thread of the API (ADR-0018, rule 5).
"""

import hashlib
import logging
import math
import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import Any, cast

import numpy as np
import numpy.typing as npt

from intellidoc_platform.domain.documents import Embedding
from intellidoc_platform.domain.maps import Layout, Neighbour, Point, QueryPlacement

logger = logging.getLogger(__name__)

type _Matrix = npt.NDArray[np.float32]

DEFAULT_CACHE_SIZE = 4
MIN_UMAP_POINTS = 5
"""Below this, UMAP cannot build its neighbour graph; the points are put on a circle."""


class _Fitted:
    def __init__(self, points: list[Point], reducer: Any) -> None:
        self.points = points
        self.reducer = reducer
        """``None`` for inputs too small for UMAP."""


class UmapLayout:
    def __init__(
        self,
        *,
        n_neighbors: int = 100,
        min_dist: float = 0.9,
        spread: float = 3.0,
        seed: int = 42,
        cache_size: int = DEFAULT_CACHE_SIZE,
    ) -> None:
        self._n_neighbors = n_neighbors
        self._min_dist = min_dist
        self._spread = spread
        self._seed = seed
        self._cache_size = cache_size
        self._cache: OrderedDict[bytes, _Fitted] = OrderedDict()
        self._lock = threading.Lock()
        self.fits = 0
        """Number of UMAP fits so far; tests use it to see the cache work."""

    def warm_up(self) -> None:
        """Import umap and compile its numba code with a tiny random fit."""
        try:
            rng = np.random.default_rng(self._seed)
            sample = rng.normal(size=(2 * MIN_UMAP_POINTS, 8)).astype(np.float32)
            with self._lock:
                self._reducer(len(sample)).fit(sample)
            logger.info("Passage map layout is ready.")
        except Exception as error:
            # The first map then pays the compile time; nothing else depends on it.
            logger.warning("Passage map warm-up failed: %s", type(error).__name__)

    def layout(
        self, vectors: Sequence[Embedding], query: Embedding | None, *, neighbours: int
    ) -> Layout:
        if not vectors:
            return Layout(points=[], query=None)
        matrix = _unit_rows(np.asarray(vectors, dtype=np.float32))
        key = hashlib.sha256(matrix.tobytes()).digest()
        with self._lock:
            fitted = self._fitted(key, matrix)
            placement = None
            if query is not None:
                placement = self._place(fitted, matrix, query, neighbours)
        return Layout(points=fitted.points, query=placement)

    def _fitted(self, key: bytes, matrix: _Matrix) -> _Fitted:
        fitted = self._cache.get(key)
        if fitted is not None:
            self._cache.move_to_end(key)
            return fitted
        if len(matrix) < MIN_UMAP_POINTS:
            fitted = _Fitted(_circle(len(matrix)), reducer=None)
        else:
            reducer = self._reducer(len(matrix)).fit(matrix)
            self.fits += 1
            fitted = _Fitted(_points(reducer.embedding_), reducer)
        self._cache[key] = fitted
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return fitted

    def _place(
        self, fitted: _Fitted, matrix: _Matrix, query: Embedding, neighbours: int
    ) -> QueryPlacement:
        vector = _unit_rows(np.asarray([query], dtype=np.float32))
        similarities = matrix @ vector[0]
        order = np.argsort(-similarities, kind="stable")[:neighbours]
        nearest = [Neighbour(index=int(i), similarity=float(similarities[i])) for i in order]
        if fitted.reducer is None:
            # Next to the most similar passage, so it is close to what it resembles.
            anchor = fitted.points[int(order[0])]
            point = Point(anchor.x + 0.1, anchor.y + 0.1)
        else:
            point = _points(fitted.reducer.transform(vector))[0]
        return QueryPlacement(point=point, nearest=nearest)

    def _reducer(self, count: int) -> Any:
        # Imported here: it compiles numba code on import (see the module docstring).
        import umap

        return cast(Any, umap).UMAP(
            n_neighbors=max(2, min(self._n_neighbors, count - 1)),
            min_dist=self._min_dist,
            spread=self._spread,
            metric="cosine",
            random_state=self._seed,
            # A fixed seed runs single-threaded anyway; saying so avoids a warning.
            n_jobs=1,
            # The 0.5 pipeline, pinned so an upgrade does not change the pictures unnoticed.
            compatibility_layout=True,
        )


def _unit_rows(matrix: _Matrix) -> _Matrix:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    unit: _Matrix = (matrix / np.where(norms == 0, 1, norms)).astype(np.float32)
    return unit


def _points(coordinates: Any) -> list[Point]:
    return [Point(round(float(x), 4), round(float(y), 4)) for x, y in coordinates]


def _circle(count: int) -> list[Point]:
    if count == 1:
        return [Point(0.0, 0.0)]
    step = 2 * math.pi / count
    return [Point(round(math.cos(i * step), 4), round(math.sin(i * step), 4)) for i in range(count)]
