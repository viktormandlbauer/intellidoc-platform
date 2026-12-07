"""In-memory adapters of the processing pipeline for unit and contract tests."""

import hashlib
import math
import struct
import threading
from collections.abc import Sequence

from intellidoc_platform.application.ports import EmbeddingFailed, PublishFailed
from intellidoc_platform.domain.documents import (
    EMBEDDING_DIMENSIONS,
    Embedding,
    ProcessingJob,
    TextSearchConfig,
)


class InMemoryJobPublisher:
    """Collects published jobs; ``available = False`` simulates an unreachable broker."""

    def __init__(self) -> None:
        self.published: list[ProcessingJob] = []
        self.available = True
        self.fail_after: int | None = None
        """If set, only this many further publishes succeed."""
        self._lock = threading.Lock()

    def publish(self, job: ProcessingJob) -> None:
        with self._lock:
            if self.fail_after is not None:
                if self.fail_after <= 0:
                    raise PublishFailed("simulated broker failure")
                self.fail_after -= 1
            if not self.available:
                raise PublishFailed("The broker cannot be reached.")
            self.published.append(job)

    def take(self) -> ProcessingJob | None:
        """The oldest published job not yet taken, as a consumer would receive it."""
        with self._lock:
            return self.published.pop(0) if self.published else None

    def close(self) -> None:
        pass


class FixedLanguageDetector:
    def __init__(self, config: TextSearchConfig = TextSearchConfig.SIMPLE) -> None:
        self.config = config

    def detect(self, text: str) -> TextSearchConfig:
        return self.config


class HashingEmbedder:
    """Deterministic unit vectors derived from the text; equal texts give equal vectors.

    Not semantic: only for tests that check where vectors go, not what they mean. A query listed
    in ``aliases`` is embedded as its alias, so a test can stand in for a semantic match.
    ``available = False`` simulates an unreachable embedding service.
    """

    model = "test/hashing-embedder"

    def __init__(self) -> None:
        self.available = True
        self.calls: list[list[str]] = []
        self.queries: list[str] = []
        self.aliases: dict[str, str] = {}

    def embed_passages(self, texts: Sequence[str], *, timeout: float) -> list[Embedding]:
        self._check(timeout)
        self.calls.append(list(texts))
        return [hash_vector(text) for text in texts]

    def embed_query(self, text: str, *, timeout: float) -> Embedding:
        self.queries.append(text)
        self._check(timeout)
        return hash_vector(self.aliases.get(text, text))

    def _check(self, timeout: float) -> None:
        if timeout <= 0:
            raise EmbeddingFailed("timeout")
        if not self.available:
            raise EmbeddingFailed("The embedding service cannot be reached.")


def hash_vector(text: str) -> Embedding:
    """The vector ``HashingEmbedder`` returns for ``text``."""
    seed = hashlib.sha256(text.encode()).digest()
    raw = [
        int.from_bytes(hashlib.sha256(seed + i.to_bytes(2, "big")).digest()[:4], "big") - 2**31
        for i in range(EMBEDDING_DIMENSIONS)
    ]
    norm = math.sqrt(sum(x * x for x in raw))
    # Rounded to single precision, as pgvector stores it, so vectors survive a round trip.
    return tuple(struct.unpack("f", struct.pack("f", x / norm))[0] for x in raw)
