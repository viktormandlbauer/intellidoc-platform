"""``Embedder`` over HTTP to Hugging Face text-embeddings-inference (ADR-0014).

The service serves BAAI/bge-m3, which uses no query or passage prefixes, so both operations send
the text as it is. Passages are sent in batches; the whole call shares one timeout, so the
``embed`` step stays within the document's deadline (ADR-0008). Error messages never contain
document text (CONTRIBUTING.md).
"""

import time
from collections.abc import Sequence
from typing import Any

import httpx2

from intellidoc_platform.application.ports import EmbeddingFailed
from intellidoc_platform.domain.documents import EMBEDDING_DIMENSIONS, Embedding

DEFAULT_BATCH_SIZE = 16
"""Texts per request; the service accepts at most 32 (``--max-client-batch-size``)."""


class TeiEmbedder:
    def __init__(
        self,
        base_url: str,
        *,
        model: str,
        batch_size: int = DEFAULT_BATCH_SIZE,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        self._model = model
        self._batch_size = batch_size
        self._client = httpx2.Client(base_url=base_url, transport=transport)

    @property
    def model(self) -> str:
        return self._model

    def embed_passages(self, texts: Sequence[str], *, timeout: float) -> list[Embedding]:
        deadline = time.monotonic() + timeout
        vectors: list[Embedding] = []
        for start in range(0, len(texts), self._batch_size):
            batch = list(texts[start : start + self._batch_size])
            vectors.extend(self._embed(batch, deadline))
        return vectors

    def embed_query(self, text: str, *, timeout: float) -> Embedding:
        return self._embed([text], time.monotonic() + timeout)[0]

    def close(self) -> None:
        self._client.close()

    def _embed(self, texts: list[str], deadline: float) -> list[Embedding]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise EmbeddingFailed("timeout")
        try:
            response = self._client.post(
                "/embed",
                json={"inputs": texts, "normalize": True, "truncate": True},
                timeout=remaining,
            )
        except httpx2.TimeoutException:
            raise EmbeddingFailed("timeout") from None
        except httpx2.HTTPError as error:
            raise EmbeddingFailed(
                f"The embedding service cannot be reached ({type(error).__name__})."
            ) from None
        if response.status_code != 200:
            raise EmbeddingFailed(
                f"The embedding service responded {response.status_code}: {_error(response)}"
            )
        return _vectors(response, len(texts))


def _vectors(response: httpx2.Response, expected: int) -> list[Embedding]:
    try:
        body: Any = response.json()
        vectors = [tuple(float(x) for x in vector) for vector in body]
    except (ValueError, TypeError):
        raise EmbeddingFailed("The embedding service sent an invalid response.") from None
    if len(vectors) != expected or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
        raise EmbeddingFailed("The embedding service sent vectors of a wrong number or size.")
    return vectors


def _error(response: httpx2.Response) -> str:
    """The service's error text, which describes the request, not its content."""
    try:
        message = response.json().get("error")
    except (ValueError, AttributeError):
        message = None
    return str(message)[:200] if message else response.reason_phrase
