"""The HTTP adapter of the embedding service against a stubbed transport (ADR-0014)."""

import json

import httpx2
import pytest

from intellidoc_platform.adapters.outbound.embedding.tei import TeiEmbedder
from intellidoc_platform.application.ports import EmbeddingFailed
from intellidoc_platform.domain.documents import EMBEDDING_DIMENSIONS


def _vector(seed: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[seed % EMBEDDING_DIMENSIONS] = 1.0
    return vector


def _embedder(handler: httpx2.MockTransport, batch_size: int = 2) -> TeiEmbedder:
    return TeiEmbedder(
        "http://embedding", model="BAAI/bge-m3", batch_size=batch_size, transport=handler
    )


def test_passages_are_sent_in_batches_and_returned_in_order() -> None:
    requests: list[dict[str, object]] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        requests.append(body)
        return httpx2.Response(200, json=[_vector(int(t)) for t in body["inputs"]])

    vectors = _embedder(httpx2.MockTransport(handle)).embed_passages(
        ["1", "2", "3", "4", "5"], timeout=10
    )

    assert [r["inputs"] for r in requests] == [["1", "2"], ["3", "4"], ["5"]]
    assert all(r["normalize"] is True and r["truncate"] is True for r in requests)
    assert [v.index(1.0) for v in vectors] == [1, 2, 3, 4, 5]


def test_a_query_is_sent_as_it_is() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/embed"
        assert json.loads(request.content)["inputs"] == ["Wie oft?"]
        return httpx2.Response(200, json=[_vector(7)])

    assert _embedder(httpx2.MockTransport(handle)).embed_query("Wie oft?", timeout=10)[7] == 1.0


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (
            httpx2.Response(413, json={"error": "batch size 40 > maximum allowed batch size 32"}),
            "responded 413: batch size 40 > maximum allowed batch size 32",
        ),
        (httpx2.Response(503, text="overloaded"), "responded 503"),
        (httpx2.Response(200, text="not json"), "invalid response"),
        (httpx2.Response(200, json=[_vector(1)]), "wrong number or size"),
        (httpx2.Response(200, json=[[0.5, 0.5], [0.5, 0.5]]), "wrong number or size"),
    ],
)
def test_bad_responses_raise_embedding_failed(response: httpx2.Response, message: str) -> None:
    embedder = _embedder(httpx2.MockTransport(lambda request: response))

    with pytest.raises(EmbeddingFailed, match=message):
        embedder.embed_passages(["a", "b"], timeout=10)


def test_a_timeout_raises_embedding_failed_with_message_timeout() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("read timed out", request=request)

    with pytest.raises(EmbeddingFailed, match=r"^timeout$"):
        _embedder(httpx2.MockTransport(handle)).embed_passages(["a"], timeout=10)


def test_the_remaining_time_bounds_each_request() -> None:
    timeouts: list[object] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        timeouts.append(request.extensions["timeout"])
        return httpx2.Response(200, json=[_vector(0)] * len(json.loads(request.content)["inputs"]))

    _embedder(httpx2.MockTransport(handle)).embed_passages(["a", "b", "c"], timeout=5)

    assert len(timeouts) == 2
    assert all(0 < t["read"] <= 5 for t in timeouts)  # type: ignore[index]
