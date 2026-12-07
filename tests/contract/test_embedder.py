"""Contract of the Embedder port (ADR-0009, ADR-0014): in memory and the embedding service."""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pytest

from intellidoc_platform.adapters.outbound.embedding.tei import TeiEmbedder
from intellidoc_platform.adapters.outbound.memory.processing import HashingEmbedder
from intellidoc_platform.application.ports import Embedder, EmbeddingFailed
from intellidoc_platform.domain.documents import EMBEDDING_DIMENSIONS, Embedding

TIMEOUT = 120.0
# A closed port on the loopback interface: connecting fails at once.
UNREACHABLE_URL = "http://127.0.0.1:9"


@dataclass
class Subject:
    embedder: Embedder
    make_unreachable: Callable[[], Embedder]


@pytest.fixture(
    params=["memory", pytest.param("service", marks=pytest.mark.embedding_service)],
)
def subject(request: pytest.FixtureRequest) -> Iterator[Subject]:
    if request.param == "memory":

        def unreachable_memory() -> Embedder:
            embedder = HashingEmbedder()
            embedder.available = False
            return embedder

        yield Subject(HashingEmbedder(), unreachable_memory)
        return
    url: str = request.getfixturevalue("embedding_url")
    clients: list[TeiEmbedder] = []

    def make(base_url: str) -> TeiEmbedder:
        client = TeiEmbedder(base_url, model="BAAI/bge-m3", batch_size=4)
        clients.append(client)
        return client

    yield Subject(make(url), lambda: make(UNREACHABLE_URL))
    for client in clients:
        client.close()


def _is_unit(vector: Embedding) -> bool:
    return math.isclose(math.sqrt(sum(x * x for x in vector)), 1.0, abs_tol=1e-3)


def _close(a: Embedding, b: Embedding) -> bool:
    return all(math.isclose(x, y, abs_tol=1e-3) for x, y in zip(a, b, strict=True))


def test_one_unit_vector_per_passage_in_order(subject: Subject) -> None:
    texts = ["Die Pumpe wird monatlich geprüft.", "Rahmenvertrag 2024-117", "Kündigung"]

    vectors = subject.embedder.embed_passages(texts, timeout=TIMEOUT)

    assert len(vectors) == len(texts)
    assert all(len(v) == EMBEDDING_DIMENSIONS and _is_unit(v) for v in vectors)
    for text, vector in zip(texts, vectors, strict=True):
        assert _close(subject.embedder.embed_passages([text], timeout=TIMEOUT)[0], vector)


def test_more_passages_than_one_batch_keep_their_order(subject: Subject) -> None:
    texts = [f"Abschnitt {i}: Wartung der Anlage Nummer {i}" for i in range(11)]

    vectors = subject.embedder.embed_passages(texts, timeout=TIMEOUT)

    assert len(vectors) == len(texts)
    assert _close(vectors[7], subject.embedder.embed_passages([texts[7]], timeout=TIMEOUT)[0])


def test_no_passages_give_no_vectors(subject: Subject) -> None:
    assert subject.embedder.embed_passages([], timeout=TIMEOUT) == []


def test_a_query_gives_one_unit_vector(subject: Subject) -> None:
    vector = subject.embedder.embed_query("Wie oft wird die Pumpe geprüft?", timeout=TIMEOUT)

    assert len(vector) == EMBEDDING_DIMENSIONS
    assert _is_unit(vector)


def test_the_model_is_named(subject: Subject) -> None:
    assert subject.embedder.model


def test_an_unreachable_service_raises_embedding_failed(subject: Subject) -> None:
    with pytest.raises(EmbeddingFailed):
        subject.make_unreachable().embed_passages(["Text"], timeout=TIMEOUT)


def test_no_time_left_raises_embedding_failed(subject: Subject) -> None:
    with pytest.raises(EmbeddingFailed, match="timeout"):
        subject.embedder.embed_passages(["Text"], timeout=0)


@pytest.mark.embedding_service
def test_bge_m3_puts_a_german_passage_near_its_english_translation(embedding_url: str) -> None:
    """REQ-SRCH-5 depends on cross-language similarity; a sanity check of the served model."""
    embedder = TeiEmbedder(embedding_url, model="BAAI/bge-m3")
    try:
        german, english, other = embedder.embed_passages(
            [
                "Der Vertrag kann mit einer Frist von drei Monaten gekündigt werden.",
                "The contract can be terminated with three months' notice.",
                "Die Pumpe wird monatlich geprüft.",
            ],
            timeout=TIMEOUT,
        )
    finally:
        embedder.close()

    def cosine(a: Embedding, b: Embedding) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))

    assert cosine(german, english) > cosine(german, other) + 0.2
