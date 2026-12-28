"""The UMAP ``PassageLayout`` (ADR-0018): shapes, stable points, the cache and small inputs.

The first fit compiles umap's numba code, so these tests share one layout where they can.
"""

import math

import numpy as np
import pytest

from intellidoc_platform.adapters.outbound.layout.umap_layout import MIN_UMAP_POINTS, UmapLayout
from intellidoc_platform.domain.documents import Embedding


def _vectors(count: int, *, seed: int = 0, dimensions: int = 16) -> list[Embedding]:
    rng = np.random.default_rng(seed)
    matrix = rng.normal(size=(count, dimensions))
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    return [tuple(float(v) for v in row) for row in matrix]


@pytest.fixture(scope="module")
def layout() -> UmapLayout:
    return UmapLayout(n_neighbors=10)


def test_one_finite_point_per_vector(layout: UmapLayout) -> None:
    vectors = _vectors(30)

    result = layout.layout(vectors, None, neighbours=5)

    assert len(result.points) == 30
    assert all(math.isfinite(p.x) and math.isfinite(p.y) for p in result.points)
    assert result.query is None


def test_same_vectors_keep_their_points_and_are_fitted_once(layout: UmapLayout) -> None:
    vectors = _vectors(30, seed=1)
    first = layout.layout(vectors, None, neighbours=5)
    fits = layout.fits

    again = layout.layout(vectors, vectors[3], neighbours=5)

    assert again.points == first.points
    assert layout.fits == fits


def test_query_gets_a_point_and_its_most_similar_vectors(layout: UmapLayout) -> None:
    vectors = _vectors(30, seed=2)

    result = layout.layout(vectors, vectors[7], neighbours=5)

    assert result.query is not None
    nearest = result.query.nearest
    assert len(nearest) == 5
    assert nearest[0].index == 7
    assert nearest[0].similarity == pytest.approx(1.0, abs=1e-5)
    similarities = [n.similarity for n in nearest]
    assert similarities == sorted(similarities, reverse=True)
    assert math.isfinite(result.query.point.x)
    assert math.isfinite(result.query.point.y)


def test_least_recently_used_layout_is_evicted() -> None:
    layout = UmapLayout(n_neighbors=10, cache_size=1)
    first, second = _vectors(20, seed=3), _vectors(20, seed=4)

    layout.layout(first, None, neighbours=3)
    layout.layout(second, None, neighbours=3)
    layout.layout(first, None, neighbours=3)

    assert layout.fits == 3


@pytest.mark.parametrize("count", [1, 2, MIN_UMAP_POINTS - 1])
def test_too_few_vectors_for_umap_are_put_on_a_circle(layout: UmapLayout, count: int) -> None:
    fits = layout.fits
    vectors = _vectors(count, seed=5)

    result = layout.layout(vectors, vectors[0], neighbours=10)

    assert len(result.points) == count
    assert layout.fits == fits
    assert result.query is not None
    assert len(result.query.nearest) == count
    assert result.query.nearest[0].index == 0


def test_no_vectors_give_an_empty_layout(layout: UmapLayout) -> None:
    result = layout.layout([], _vectors(1)[0], neighbours=3)

    assert result.points == []
    assert result.query is None


def test_warm_up_compiles_without_raising() -> None:
    UmapLayout().warm_up()
