"""TEMPORARY no-op ``Embedder``, used until the embedding model is chosen (constraint C-2).

It returns an empty vector for every text and names no model, so the pipeline runs its ``embed``
step end to end but stores no vectors: the chunks table has no embedding column yet (ADR-0009).
Replace it with the HTTP client of the embedding service, together with the migration that adds
``embedding vector(n)`` and ``embedding_model``. Until then, search can only be lexical.
"""

from collections.abc import Sequence

from intellidoc_platform.application.ports import Embedding


class NoOpEmbedder:
    @property
    def model(self) -> str | None:
        return None

    def embed_passages(self, texts: Sequence[str], *, timeout: float) -> list[Embedding]:
        return [() for _ in texts]

    def embed_query(self, text: str, *, timeout: float) -> Embedding:
        return ()
