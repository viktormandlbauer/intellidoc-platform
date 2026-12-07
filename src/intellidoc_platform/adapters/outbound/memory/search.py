"""In-memory ``SearchIndex`` over the committed state of an ``InMemoryStore`` (ADR-0009).

Follows the PostgreSQL adapter's rules with simpler matching, so unit tests can rely on the
contract (scope, status filter, fusion, one hit per document) but not on linguistic details:

* language sub-query: every word of the query occurs in the chunk (no stemming, no stop words);
* exact-term sub-query: the query's words occur in the chunk as a contiguous phrase (no trigram
  match);
* vector sub-query: dot product of unit vectors, only chunks of the configured model.

``available = False`` simulates an unreachable index; ``calls`` counts queries.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.domain.access import RepositoryScope
from intellidoc_platform.domain.documents import Chunk, Document, Embedding, ProcessingStatus
from intellidoc_platform.domain.errors import ServiceUnavailable
from intellidoc_platform.domain.repositories import Repository
from intellidoc_platform.domain.search import (
    HitPage,
    Passage,
    Ranking,
    SearchHit,
    SearchQuery,
    excerpt,
)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


@dataclass(frozen=True)
class _Fused:
    chunk: Chunk
    document: Document
    repository: Repository
    score: float
    exact_match: bool
    similarity: float | None


class InMemorySearchIndex:
    def __init__(
        self, store: InMemoryStore, *, embedding_model: str, ranking: Ranking | None = None
    ) -> None:
        self._store = store
        self._embedding_model = embedding_model
        self._ranking = ranking or Ranking()
        self.available = True
        self.calls = 0

    def search(
        self, scope: RepositoryScope, query: SearchQuery, *, offset: int, limit: int
    ) -> HitPage:
        best: dict[UUID, _Fused] = {}
        for item in self._fuse(scope, query):
            current = best.get(item.document.id)
            if current is None or (item.score, -item.chunk.seq) > (
                current.score,
                -current.chunk.seq,
            ):
                best[item.document.id] = item
        ordered = sorted(best.values(), key=lambda f: (-f.score, str(f.document.id)))
        hits = [
            SearchHit(
                document_id=f.document.id,
                document_name=f.document.name,
                repository_id=f.repository.id,
                repository_name=f.repository.name.value,
                page=f.chunk.page,
                excerpt=excerpt(f.chunk.text, query.text),
                score=f.score,
            )
            for f in ordered[offset : offset + limit]
        ]
        return HitPage(hits=hits, total=len(ordered))

    def passages(self, scope: RepositoryScope, query: SearchQuery, *, limit: int) -> list[Passage]:
        ordered = sorted(self._fuse(scope, query), key=lambda f: (-f.score, str(f.chunk.id)))
        return [
            Passage(
                chunk_id=f.chunk.id,
                document_id=f.document.id,
                document_name=f.document.name,
                repository_id=f.repository.id,
                repository_name=f.repository.name.value,
                page=f.chunk.page,
                text=f.chunk.text,
                score=f.score,
                exact_match=f.exact_match,
                similarity=f.similarity,
            )
            for f in ordered[:limit]
        ]

    def _fuse(self, scope: RepositoryScope, query: SearchQuery) -> list[_Fused]:
        self.calls += 1
        if not self.available:
            raise ServiceUnavailable("The search index cannot be reached.")
        candidates = list(self._candidates(scope))
        ranking = self._ranking
        words = _words(query.text)
        scores: dict[UUID, float] = defaultdict(float)
        exact: set[UUID] = set()

        def add(ranked: Iterable[Chunk], weight: float) -> None:
            for rank, chunk in enumerate(list(ranked)[: ranking.candidates], start=1):
                scores[chunk.id] += weight / (ranking.rrf_k + rank)

        language = [
            (sum(chunk_words.count(w) for w in words), chunk)
            for chunk, chunk_words in ((c, _words(c.text)) for c, _, _ in candidates)
            if words and all(w in chunk_words for w in words)
        ]
        language.sort(key=lambda item: (-item[0], str(item[1].id)))
        add((chunk for _, chunk in language), ranking.language_weight)

        phrase = [c for c, _, _ in candidates if words and _contains(_words(c.text), words)]
        exact.update(c.id for c in phrase)
        add(sorted(phrase, key=lambda c: str(c.id)), ranking.exact_weight)

        similarities: dict[UUID, float] = {}
        if query.vector is not None:
            for chunk, _, _ in candidates:
                similarity = self._similarity(chunk, query.vector)
                if similarity is not None:
                    similarities[chunk.id] = similarity
            nearest = sorted(
                (c for c, _, _ in candidates if c.id in similarities),
                key=lambda c: (-similarities[c.id], str(c.id)),
            )[: ranking.candidates]
            add(
                (c for c in nearest if similarities[c.id] >= ranking.min_similarity),
                ranking.vector_weight,
            )

        return [
            _Fused(
                chunk=chunk,
                document=document,
                repository=repository,
                score=scores[chunk.id],
                exact_match=chunk.id in exact,
                similarity=similarities.get(chunk.id),
            )
            for chunk, document, repository in candidates
            if chunk.id in scores
        ]

    def _candidates(self, scope: RepositoryScope) -> Iterable[tuple[Chunk, Document, Repository]]:
        """Chunks of active, indexed documents in active repositories of the scope."""
        with self._store.commit_lock:
            documents = dict(self._store.documents)
            repositories = dict(self._store.repositories)
            chunks = dict(self._store.chunks)
        for document_id, document_chunks in chunks.items():
            document = documents.get(document_id)
            if document is None or not document.active:
                continue
            if document.processing_status is not ProcessingStatus.INDEXED:
                continue
            repository = repositories.get(document.repository_id)
            if repository is None or not repository.active:
                continue
            if repository.id not in scope.repository_ids:
                continue
            for chunk in document_chunks:
                yield chunk, document, repository

    def _similarity(self, chunk: Chunk, vector: Embedding) -> float | None:
        if chunk.embedding is None or chunk.embedding_model != self._embedding_model:
            return None
        return sum(a * b for a, b in zip(chunk.embedding, vector, strict=True))


def _contains(words: list[str], phrase: list[str]) -> bool:
    size = len(phrase)
    return any(words[i : i + size] == phrase for i in range(len(words) - size + 1))
