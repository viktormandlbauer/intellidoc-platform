"""In-memory ``SearchIndex`` over the committed state of an ``InMemoryStore`` (ADR-0009).

Follows the PostgreSQL adapter's rules with simpler matching, so unit tests can rely on the
contract (scope, status filter, fusion, one hit per document) but not on linguistic details:

* language sub-query: every word of the query occurs in the chunk (no stemming, no stop words);
* exact-term sub-query: the query's words occur in the chunk as a contiguous phrase (no trigram
  match);
* vector sub-query: dot product of unit vectors, only chunks of the configured model;
* filters: as in PostgreSQL, the name filter with ``casefold`` instead of ``ILIKE``;
* embedded passages: as in PostgreSQL, newest documents first.
* filter: a term holds for a chunk if its words occur in the chunk as a contiguous phrase; the
  filter sub-query ranks the best chunk of each selected document by its number of positive
  terms.

``available = False`` simulates an unreachable index; ``calls`` counts queries.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.domain.access import RepositoryScope
from intellidoc_platform.domain.documents import Chunk, Document, Embedding, ProcessingStatus
from intellidoc_platform.domain.errors import ServiceUnavailable
from intellidoc_platform.domain.maps import EmbeddedPassage, EmbeddedPassages, MapPassage
from intellidoc_platform.domain.repositories import Repository
from intellidoc_platform.domain.search import (
    NO_FILTER,
    AllOf,
    AnyOf,
    Facets,
    FacetValue,
    Filter,
    HitPage,
    MatchKind,
    Not,
    Passage,
    Ranking,
    SearchFilter,
    SearchHit,
    SearchQuery,
    Term,
    excerpt,
)

_Candidate = tuple[Chunk, Document, Repository]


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
        self.last_filters: SearchFilter | None = None

    def search(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        *,
        filters: SearchFilter = NO_FILTER,
        offset: int,
        limit: int,
    ) -> HitPage:
        best: dict[UUID, _Fused] = {}
        for item in self._fuse(scope, query, filters):
            current = best.get(item.document.id)
            if current is None or (item.score, -item.chunk.seq) > (
                current.score,
                -current.chunk.seq,
            ):
                best[item.document.id] = item
        ordered = sorted(best.values(), key=lambda f: (-f.score, str(f.document.id)))
        with self._store.commit_lock:
            usernames = {i: u.username.value for i, u in self._store.users.items()}
        hits = [
            SearchHit(
                document_id=f.document.id,
                document_name=f.document.name,
                repository_id=f.repository.id,
                repository_name=f.repository.name.value,
                page=f.chunk.page,
                excerpt=excerpt(f.chunk.text, query.anchor),
                score=f.score,
                uploader_id=f.document.uploader_id,
                uploader_username=usernames[f.document.uploader_id],
                uploaded_at=f.document.uploaded_at,
            )
            for f in ordered[offset : offset + limit]
        ]
        facets = Facets(
            repositories=_facet((f.repository.id, f.repository.name.value) for f in ordered),
            uploaders=_facet(
                (f.document.uploader_id, usernames[f.document.uploader_id]) for f in ordered
            ),
        )
        return HitPage(hits=hits, total=len(ordered), facets=facets)

    def passages(
        self,
        scope: RepositoryScope,
        query: SearchQuery,
        *,
        filters: SearchFilter = NO_FILTER,
        limit: int,
    ) -> list[Passage]:
        ordered = sorted(
            self._fuse(scope, query, filters), key=lambda f: (-f.score, str(f.chunk.id))
        )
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

    def embedded_passages(self, scope: RepositoryScope, *, limit: int) -> EmbeddedPassages:
        self.calls += 1
        if not self.available:
            raise ServiceUnavailable("The search index cannot be reached.")
        embedded = [
            (chunk, document, repository)
            for chunk, document, repository in self._candidates(scope, NO_FILTER)
            if chunk.embedding is not None and chunk.embedding_model == self._embedding_model
        ]
        embedded.sort(
            key=lambda item: (-item[1].uploaded_at.timestamp(), str(item[1].id), item[0].seq)
        )
        passages = [
            EmbeddedPassage(
                passage=MapPassage(
                    chunk_id=chunk.id,
                    document_id=document.id,
                    document_name=document.name,
                    repository_id=repository.id,
                    repository_name=repository.name.value,
                    page=chunk.page,
                    language=chunk.text_search_config,
                    text=chunk.text,
                ),
                vector=chunk.embedding,
            )
            for chunk, document, repository in embedded[:limit]
            if chunk.embedding is not None
        ]
        return EmbeddedPassages(passages=passages, total=len(embedded))

    def _fuse(
        self, scope: RepositoryScope, query: SearchQuery, filters: SearchFilter
    ) -> list[_Fused]:
        self.calls += 1
        self.last_filters = filters
        if not self.available:
            raise ServiceUnavailable("The search index cannot be reached.")
        candidates = list(self._candidates(scope, filters))
        ranking = self._ranking
        match = filters.match
        filter_ranked: list[Chunk] = []
        if query.search_filter is not None:
            candidates, filter_ranked = _apply_filter(
                candidates, query.search_filter, query.positive_terms
            )
        words = _words(query.text or "")
        scores: dict[UUID, float] = defaultdict(float)
        exact: set[UUID] = set()

        def add(ranked: Iterable[Chunk], weight: float) -> None:
            for rank, chunk in enumerate(list(ranked)[: ranking.candidates], start=1):
                scores[chunk.id] += weight / (ranking.rrf_k + rank)

        if MatchKind.KEYWORD in match:
            language = [
                (sum(chunk_words.count(w) for w in words), chunk)
                for chunk, chunk_words in ((c, _words(c.text)) for c, _, _ in candidates)
                if words and all(w in chunk_words for w in words)
            ]
            language.sort(key=lambda item: (-item[0], str(item[1].id)))
            add((chunk for _, chunk in language), ranking.language_weight)

        if MatchKind.EXACT in match:
            phrase = [c for c, _, _ in candidates if words and _contains(_words(c.text), words)]
            exact.update(c.id for c in phrase)
            add(sorted(phrase, key=lambda c: str(c.id)), ranking.exact_weight)

        add(filter_ranked, ranking.filter_weight)

        similarities: dict[UUID, float] = {}
        minimum = filters.min_similarity_above(ranking.min_similarity)
        if query.vector is not None:
            for chunk, _, _ in candidates:
                similarity = self._similarity(chunk, query.vector)
                if similarity is not None:
                    similarities[chunk.id] = similarity
        if query.vector is not None and MatchKind.SEMANTIC in match:
            nearest = sorted(
                (c for c, _, _ in candidates if c.id in similarities),
                key=lambda c: (-similarities[c.id], str(c.id)),
            )[: ranking.candidates]
            add((c for c in nearest if similarities[c.id] >= minimum), ranking.vector_weight)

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

    def _candidates(self, scope: RepositoryScope, filters: SearchFilter) -> Iterable[_Candidate]:
        """Chunks of active, indexed documents in active repositories of the scope that satisfy
        the metadata filter."""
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
            if not _satisfies(document, filters):
                continue
            for chunk in document_chunks:
                yield chunk, document, repository

    def _similarity(self, chunk: Chunk, vector: Embedding) -> float | None:
        if chunk.embedding is None or chunk.embedding_model != self._embedding_model:
            return None
        return sum(a * b for a, b in zip(chunk.embedding, vector, strict=True))


def _satisfies(document: Document, filters: SearchFilter) -> bool:
    if filters.document_ids is not None and document.id not in filters.document_ids:
        return False
    if filters.uploader_ids is not None and document.uploader_id not in filters.uploader_ids:
        return False
    if (
        filters.name_contains is not None
        and filters.name_contains.casefold() not in document.name.casefold()
    ):
        return False
    if filters.uploaded_from is not None and document.uploaded_at < filters.uploaded_from:
        return False
    return not (
        filters.uploaded_before is not None and document.uploaded_at >= filters.uploaded_before
    )


def _facet(values: Iterable[tuple[UUID, str]]) -> list[FacetValue]:
    names: dict[UUID, str] = {}
    counts: Counter[UUID] = Counter()
    for value_id, name in values:
        names[value_id] = name
        counts[value_id] += 1
    ordered = sorted(counts, key=lambda i: (-counts[i], names[i].lower(), str(i)))
    return [FacetValue(id=i, name=names[i], count=counts[i]) for i in ordered]


def _apply_filter(
    candidates: list[_Candidate], search_filter: Filter, positive: list[str]
) -> tuple[list[_Candidate], list[Chunk]]:
    """The candidates of the documents the filter holds for, and the filter sub-query.

    The filter is evaluated per document: a term holds if any chunk of the document contains it.
    The sub-query has the best chunk of each selected document with at least one positive term,
    ranked by the number of positive terms in it, then by document ID.
    """
    by_document: dict[UUID, list[Chunk]] = defaultdict(list)
    for chunk, document, _ in candidates:
        by_document[document.id].append(chunk)
    chunk_words = {chunk.id: _words(chunk.text) for chunk, _, _ in candidates}

    def holds(node: Filter, chunks: list[Chunk]) -> bool:
        match node:
            case Term(text):
                return any(_contains(chunk_words[c.id], _words(text)) for c in chunks)
            case AllOf(operands):
                return all(holds(operand, chunks) for operand in operands)
            case AnyOf(operands):
                return any(holds(operand, chunks) for operand in operands)
            case Not(operand):
                return not holds(operand, chunks)

    selected = {
        document_id for document_id, chunks in by_document.items() if holds(search_filter, chunks)
    }
    best: list[tuple[int, UUID, Chunk]] = []
    for document_id in selected:
        counted = [
            (sum(_contains(chunk_words[c.id], _words(t)) for t in positive), c)
            for c in by_document[document_id]
        ]
        count, chunk = min(counted, key=lambda item: (-item[0], item[1].seq))
        if count > 0:
            best.append((count, document_id, chunk))
    best.sort(key=lambda item: (-item[0], str(item[1])))
    kept = [item for item in candidates if item[1].id in selected]
    return kept, [chunk for _, _, chunk in best]


def _contains(words: list[str], phrase: list[str]) -> bool:
    size = len(phrase)
    return any(words[i : i + size] == phrase for i in range(len(words) - size + 1))
