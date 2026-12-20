"""Contract of the SearchIndex port (ADR-0005, ADR-0009), for the in-memory and the PostgreSQL
adapter.

Vectors come from ``hash_vector``: equal texts give equal vectors (similarity 1), different
texts nearly orthogonal ones (similarity about 0), so a "concept" shared by a chunk and a query
stands in for a semantic match that shares no word. A few PostgreSQL-only tests at the end check
linguistic details the in-memory adapter does not imitate (stemming, trigrams).
"""

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine

from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.adapters.outbound.memory.processing import hash_vector
from intellidoc_platform.adapters.outbound.memory.search import InMemorySearchIndex
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import PostgresUnitOfWork
from intellidoc_platform.adapters.outbound.search.postgres_index import PostgresSearchIndex
from intellidoc_platform.application.ports import SearchIndex, UnitOfWork, UnitOfWorkFactory
from intellidoc_platform.domain.access import RepositoryScope, repository_scope
from intellidoc_platform.domain.documents import (
    FIELDS_CHUNK_SEQ,
    Chunk,
    ChunkKind,
    Document,
    ProcessingStatus,
    TextSearchConfig,
)
from intellidoc_platform.domain.extraction import (
    Extraction,
    ExtractionStatus,
    FieldValue,
    Template,
    template_field,
)
from intellidoc_platform.domain.fields import FieldType
from intellidoc_platform.domain.repositories import Repository, RepositoryName
from intellidoc_platform.domain.search import (
    NO_OPTIONS,
    AllOf,
    AnyOf,
    FieldCondition,
    FieldOperator,
    FieldOrder,
    FieldRef,
    Filter,
    HitField,
    HitPage,
    MatchKind,
    Not,
    Ranking,
    ResultOptions,
    SearchFilter,
    SearchQuery,
    Term,
)
from tests.helpers import add_users, make_user

MODEL = "test/model"
RANKING = Ranking(candidates=20, min_similarity=0.5)
T0 = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
TERM = "2024-117"
TERM_TEXT = "Rahmenvertrag 2024-117 über die Lieferung von Ersatzteilen."
FILLER = "Allgemeine Bestimmungen zur Zusammenarbeit der Vertragsparteien."


@dataclass(frozen=True)
class Text:
    """A chunk's text and, optionally, the concept its vector stands for."""

    text: str
    concept: str | None = None
    model: str | None = MODEL
    page: int | None = None


@dataclass
class Corpus:
    unit_of_work: UnitOfWorkFactory
    index: SearchIndex
    uploader_id: UUID = field(default_factory=uuid4)
    repositories: dict[str, Repository] = field(default_factory=dict)

    def repository(self, name: str, *, active: bool = True) -> Repository:
        repository = Repository(id=uuid4(), name=RepositoryName(name), active=active)
        with self.unit_of_work() as uow:
            uow.repositories.add(repository)
            uow.commit()
        self.repositories[name] = repository
        return repository

    def document(
        self,
        repository: str,
        *texts: str | Text,
        name: str = "Vertrag.pdf",
        status: ProcessingStatus = ProcessingStatus.INDEXED,
        active: bool = True,
        config: TextSearchConfig = TextSearchConfig.GERMAN,
        uploader_id: UUID | None = None,
        uploaded_at: datetime = T0,
        keywords: str | None = None,
        keyword_model: str | None = MODEL,
    ) -> Document:
        document = Document(
            id=uuid4(),
            repository_id=self.repositories[repository].id,
            uploader_id=uploader_id or self.uploader_id,
            name=name,
            size_bytes=100,
            sha256="ab" * 32,
            uploaded_at=uploaded_at,
            active=active,
            processing_status=status,
        )
        chunks = []
        for seq, item in enumerate(texts):
            value = item if isinstance(item, Text) else Text(item)
            vector = hash_vector(value.concept or value.text)
            chunks.append(
                Chunk(
                    id=uuid4(),
                    document_id=document.id,
                    seq=seq,
                    page=value.page or seq + 1,
                    text=value.text,
                    headings=(),
                    text_search_config=config,
                    embedding=vector if value.model else None,
                    embedding_model=value.model,
                )
            )
        with self.unit_of_work() as uow:
            uow.documents.add(document)
            uow.chunks.replace(document.id, chunks)
            if keywords:
                uow.chunks.replace_fields(
                    document.id,
                    replace(
                        chunks[0],
                        id=uuid4(),
                        kind=ChunkKind.FIELDS,
                        seq=FIELDS_CHUNK_SEQ,
                        text=f"Topic: {keywords}",
                        embedding=hash_vector(keywords) if keyword_model else None,
                        embedding_model=keyword_model,
                    ),
                )
            uow.commit()
        return document

    def scope(self, *names: str) -> RepositoryScope:
        scope = repository_scope(self.repositories[name].id for name in names)
        assert scope is not None
        return scope

    def all(self) -> RepositoryScope:
        return self.scope(*self.repositories)


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.postgres)])
def corpus(request: pytest.FixtureRequest) -> Corpus:
    """An empty corpus with an uploader, once per adapter."""
    uploader = make_user("bob")
    if request.param == "memory":
        store = InMemoryStore()
        corpus = Corpus(
            store.unit_of_work,
            InMemorySearchIndex(store, embedding_model=MODEL, ranking=RANKING),
            uploader.id,
        )
    else:
        engine: Engine = request.getfixturevalue("clean_postgres")

        def factory() -> UnitOfWork:
            return PostgresUnitOfWork(engine)

        corpus = Corpus(
            factory,
            PostgresSearchIndex(engine, embedding_model=MODEL, ranking=RANKING),
            uploader.id,
        )
    add_users(corpus.unit_of_work, uploader)
    corpus.repository("Legal")
    corpus.repository("HR")
    return corpus


def _query(text: str, concept: str | None = None) -> SearchQuery:
    return SearchQuery(text, hash_vector(concept or text))


def _ids(corpus: Corpus, query: SearchQuery, scope: RepositoryScope | None = None) -> list[UUID]:
    page = corpus.index.search(scope or corpus.all(), query, offset=0, limit=100)
    return [hit.document_id for hit in page.hits]


# --- Matching ---------------------------------------------------------------------------------


def test_exact_term_is_found(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", FILLER, TERM_TEXT)
    corpus.document("Legal", FILLER)

    page = corpus.index.search(corpus.all(), _query(TERM), offset=0, limit=10)

    assert [hit.document_id for hit in page.hits] == [d1.id]
    assert page.total == 1


def test_lexical_match_is_found_without_a_query_vector(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", TERM_TEXT)

    assert _ids(corpus, SearchQuery("Lieferung Ersatzteilen")) == [d1.id]
    assert _ids(corpus, SearchQuery(TERM)) == [d1.id]


def test_document_vectors_use_extraction_while_passages_use_text(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", TERM_TEXT, keywords="spare parts supply")
    other = corpus.document("Legal", Text(FILLER, concept="spare parts supply"))

    query = _query("Which agreement covers replacement components?", "spare parts supply")

    (hit,) = corpus.index.search(corpus.all(), query, offset=0, limit=10).hits
    assert hit.document_id == d1.id
    assert hit.passage_id is None
    (passage,) = corpus.index.passages(corpus.all(), query, limit=10)
    assert passage.document_id == other.id


def test_query_without_lexical_match_and_vector_candidates_returns_no_hits(
    corpus: Corpus,
) -> None:
    corpus.document("Legal", TERM_TEXT, FILLER)

    page = corpus.index.search(corpus.all(), _query("Quantenchromodynamik"), offset=0, limit=10)

    assert page.hits == []
    assert page.total == 0


def test_vector_match_uses_only_chunks_of_the_configured_model(corpus: Corpus) -> None:
    corpus.document("Legal", TERM_TEXT, keywords="spare parts", keyword_model="other/model")
    corpus.document("Legal", FILLER, keywords="spare parts", keyword_model=None)

    assert _ids(corpus, _query("replacement components", "spare parts")) == []


def test_exact_term_match_ranks_above_vector_only_matches(corpus: Corpus) -> None:
    concept = "contract number"
    near = [corpus.document("Legal", FILLER, keywords=concept) for _ in range(5)]
    d1 = corpus.document("Legal", TERM_TEXT)

    ids = _ids(corpus, _query(TERM, concept))

    assert ids[0] == d1.id
    assert set(ids[1:]) == {d.id for d in near}


def test_document_matching_in_several_sub_queries_ranks_first(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", TERM_TEXT, keywords="delivery")
    lexical = corpus.document("Legal", "Die Lieferung erfolgt monatlich.")
    semantic = corpus.document("Legal", FILLER, keywords="delivery")

    ids = _ids(corpus, _query("Lieferung", "delivery"))

    assert ids[0] == d1.id
    assert set(ids) == {d1.id, lexical.id, semantic.id}


# --- Result list (REQ-SRCH-3) ------------------------------------------------------------------


def test_a_document_appears_once_with_the_page_of_its_best_chunk(corpus: Corpus) -> None:
    # AC-7.6: the term on several pages; only page three matches the full phrase.
    d1 = corpus.document(
        "Legal",
        Text("Seite eins: Lieferung.", page=1),
        Text(FILLER, page=2),
        Text(f"Seite drei: {TERM_TEXT}", page=3),
        Text("Seite vier: Lieferung.", page=4),
        keywords="supply",
    )

    page = corpus.index.search(
        corpus.all(), _query("Lieferung von Ersatzteilen", "supply"), offset=0, limit=10
    )

    assert [hit.document_id for hit in page.hits] == [d1.id]
    assert page.total == 1
    assert page.hits[0].page == 3


def test_hit_carries_document_repository_page_and_excerpt(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", FILLER, TERM_TEXT, name="Rahmenvertrag.pdf")

    (hit,) = corpus.index.search(corpus.all(), _query(TERM), offset=0, limit=10).hits

    assert hit.document_id == d1.id
    assert hit.document_name == "Rahmenvertrag.pdf"
    assert hit.repository_id == corpus.repositories["Legal"].id
    assert hit.repository_name == "Legal"
    assert hit.page == 2
    assert TERM in hit.excerpt
    assert hit.score > 0


def test_hits_are_ordered_by_descending_score_and_paginated(corpus: Corpus) -> None:
    for number in range(7):
        corpus.document("Legal", *[TERM_TEXT] * (number % 3 + 1), FILLER)

    first = corpus.index.search(corpus.all(), _query(TERM), offset=0, limit=4)
    second = corpus.index.search(corpus.all(), _query(TERM), offset=4, limit=4)
    beyond = corpus.index.search(corpus.all(), _query(TERM), offset=10, limit=4)

    assert first.total == second.total == beyond.total == 7
    assert len(first.hits) == 4
    assert len(second.hits) == 3
    assert beyond.hits == []
    scores = [hit.score for hit in first.hits + second.hits]
    assert scores == sorted(scores, reverse=True)
    ids = [hit.document_id for hit in first.hits + second.hits]
    assert len(set(ids)) == 7


def test_candidates_of_each_sub_query_are_capped(corpus: Corpus) -> None:
    for _ in range(RANKING.candidates + 5):
        corpus.document("Legal", TERM_TEXT)

    page = corpus.index.search(corpus.all(), SearchQuery(TERM), offset=0, limit=100)

    # Each of the two lexical sub-queries returns at most ``candidates`` chunks; both find the
    # same best chunks, so the fused list is capped too (ADR-0009).
    assert RANKING.candidates <= page.total <= 2 * RANKING.candidates


# --- Boolean filter ---------------------------------------------------------------------------


def _only(search_filter: Filter) -> SearchQuery:
    """A search by filter only, without query text."""
    return SearchQuery(None, search_filter=search_filter)


def test_and_holds_for_terms_on_different_pages(corpus: Corpus) -> None:
    both = corpus.document("Legal", "Preisliste für Ersatzteile.", FILLER, "Kündigungsfrist.")
    corpus.document("Legal", "Preisliste für Ersatzteile.")
    corpus.document("Legal", "Kündigungsfrist.")

    page = corpus.index.search(
        corpus.all(),
        _only(AllOf((Term("Ersatzteile"), Term("Kündigungsfrist")))),
        offset=0,
        limit=10,
    )

    assert [hit.document_id for hit in page.hits] == [both.id]
    assert page.total == 1


def test_or_finds_either_and_ranks_passages_with_more_terms_first(corpus: Corpus) -> None:
    german = corpus.document("Legal", "Rechnung Nr. 5.")
    english = corpus.document("Legal", "Invoice no. 7.")
    both = corpus.document("Legal", "Rechnung und Invoice.")
    corpus.document("Legal", FILLER)

    ids = _ids(corpus, _only(AnyOf((Term("Rechnung"), Term("Invoice")))))

    assert ids[0] == both.id
    assert set(ids[1:]) == {german.id, english.id}
    assert len(ids) == 3


def test_not_excludes_documents_containing_the_term_on_any_page(corpus: Corpus) -> None:
    final = corpus.document("Legal", TERM_TEXT)
    corpus.document("Legal", TERM_TEXT, FILLER, "Entwurf, nicht unterschrieben.")

    query = SearchQuery(TERM, search_filter=Not(Term("Entwurf")))

    assert _ids(corpus, query) == [final.id]


def test_nested_groups_combine(corpus: Corpus) -> None:
    german = corpus.document("Legal", "Rechnung zum Vertrag 2024-117.")
    english = corpus.document("Legal", "Invoice for contract 2024-117.")
    corpus.document("Legal", "Rechnung zum Vertrag 2023-001.")
    corpus.document("Legal", "Invoice for contract 2024-117.", "Entwurf.")
    corpus.document("Legal", "Mahnung zum Vertrag 2024-117.")
    search_filter = AllOf(
        (
            AnyOf((Term("Rechnung"), Term("Invoice"))),
            Term(TERM),
            Not(Term("Entwurf")),
        )
    )

    page = corpus.index.search(corpus.all(), _only(search_filter), offset=0, limit=10)

    assert {hit.document_id for hit in page.hits} == {german.id, english.id}
    assert page.total == 2


def test_double_negation_selects_again(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", TERM_TEXT)
    corpus.document("Legal", FILLER)

    assert _ids(corpus, _only(Not(Not(Term(TERM))))) == [d1.id]


def test_filter_selects_and_the_query_ranks(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", TERM_TEXT)
    delivery = corpus.document("Legal", "Lieferung erfolgt quartalsweise.")
    corpus.document("Legal", "Verweis auf 2024-117.")

    ids = _ids(corpus, SearchQuery(TERM, search_filter=Term("Lieferung")))

    # The reference matches the query but not the filter; the delivery document matches only
    # the filter and is still a hit, after the one that matches both.
    assert ids == [d1.id, delivery.id]


def test_filter_only_hit_points_to_the_page_with_the_terms(corpus: Corpus) -> None:
    long_text = f"{FILLER * 4} Preisliste für Ersatzteile im Anhang. {FILLER * 4}"
    d1 = corpus.document("Legal", FILLER, long_text)

    (hit,) = corpus.index.search(corpus.all(), _only(Term("Ersatzteile")), offset=0, limit=10).hits

    assert hit.document_id == d1.id
    assert hit.page == 2
    assert "Ersatzteile" in hit.excerpt
    assert len(hit.excerpt) <= 300


@pytest.mark.parametrize(
    ("label", "query"),
    [
        ("lexical", SearchQuery("Lieferung Ersatzteilen", search_filter=Not(Term("Entwurf")))),
        ("exact", SearchQuery(TERM, search_filter=Not(Term("Entwurf")))),
        (
            "vector",
            replace(
                _query("replacement components", "spare parts"),
                search_filter=Not(Term("Entwurf")),
            ),
        ),
    ],
)
def test_filter_restricts_every_sub_query(corpus: Corpus, label: str, query: SearchQuery) -> None:
    final = corpus.document("Legal", Text(TERM_TEXT, concept="spare parts"), keywords="spare parts")
    corpus.document(
        "Legal", Text(TERM_TEXT, concept="spare parts"), "Entwurf.", keywords="spare parts"
    )

    page = corpus.index.search(corpus.all(), query, offset=0, limit=10)
    passages = corpus.index.passages(corpus.all(), query, limit=10)

    assert [hit.document_id for hit in page.hits] == [final.id], label
    assert page.total == 1, label
    assert {p.document_id for p in passages} == {final.id}, label


def test_filter_only_search_respects_scope_and_status(corpus: Corpus) -> None:
    legal = corpus.document("Legal", TERM_TEXT)
    corpus.document("HR", TERM_TEXT)
    corpus.document("Legal", TERM_TEXT, status=ProcessingStatus.PENDING)
    corpus.document("Legal", TERM_TEXT, active=False)

    page = corpus.index.search(corpus.scope("Legal"), _only(Term(TERM)), offset=0, limit=10)

    assert [hit.document_id for hit in page.hits] == [legal.id]
    assert page.total == 1


@pytest.mark.parametrize("term", ["x') OR true --", "'; DELETE FROM chunks; --", ":term_0"])
def test_filter_terms_are_only_data(corpus: Corpus, term: str) -> None:
    d1 = corpus.document("Legal", TERM_TEXT)

    assert _ids(corpus, _only(Term(term))) == []
    assert _ids(corpus, SearchQuery(TERM, search_filter=AnyOf((Term(term), Term(TERM))))) == [d1.id]


# --- Permission and status filter (ADR-0005) ---------------------------------------------------


@pytest.mark.parametrize(
    ("label", "query"),
    [
        ("lexical", SearchQuery("Lieferung Ersatzteilen")),
        ("exact", SearchQuery(TERM)),
        ("vector", _query("replacement components", "spare parts")),
    ],
)
def test_results_never_contain_documents_outside_the_scope(
    corpus: Corpus, label: str, query: SearchQuery
) -> None:
    legal = corpus.document("Legal", Text(TERM_TEXT, concept="spare parts"), keywords="spare parts")
    corpus.document("HR", Text(TERM_TEXT, concept="spare parts"), keywords="spare parts")

    page = corpus.index.search(corpus.scope("Legal"), query, offset=0, limit=10)
    passages = corpus.index.passages(corpus.scope("Legal"), query, limit=10)

    assert [hit.document_id for hit in page.hits] == [legal.id], label
    assert page.total == 1, label
    assert {p.document_id for p in passages} == {legal.id}, label


@pytest.mark.parametrize(
    "status", [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING, ProcessingStatus.FAILED]
)
def test_documents_not_indexed_are_not_found(corpus: Corpus, status: ProcessingStatus) -> None:
    # AC-7.5; chunks of an earlier indexing can remain while a document is reprocessed.
    corpus.document("Legal", Text(TERM_TEXT, concept=TERM), status=status)

    assert _ids(corpus, _query(TERM)) == []
    assert corpus.index.passages(corpus.all(), _query(TERM), limit=10) == []


def test_inactive_documents_are_not_found(corpus: Corpus) -> None:
    corpus.document("Legal", Text(TERM_TEXT, concept=TERM), active=False)

    assert _ids(corpus, _query(TERM)) == []
    assert corpus.index.passages(corpus.all(), _query(TERM), limit=10) == []


def test_documents_of_inactive_repositories_are_not_found(corpus: Corpus) -> None:
    corpus.document("Legal", Text(TERM_TEXT, concept=TERM))
    with corpus.unit_of_work() as uow:
        uow.repositories.update(replace(corpus.repositories["Legal"], active=False))
        uow.commit()

    assert _ids(corpus, _query(TERM)) == []


def test_deactivation_takes_effect_with_the_next_search(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", TERM_TEXT)
    assert _ids(corpus, _query(TERM)) == [d1.id]

    with corpus.unit_of_work() as uow:
        assert uow.documents.deactivate(d1.id)
        uow.commit()

    assert _ids(corpus, _query(TERM)) == []


# --- Passages (ADR-0009, ADR-0010) ------------------------------------------------------------


def test_passages_are_not_collapsed_and_carry_match_signals(corpus: Corpus) -> None:
    d1 = corpus.document(
        "Legal",
        Text(TERM_TEXT, page=1),
        Text("Ersatzteile werden quartalsweise geliefert.", concept="delivery", page=2),
        Text(FILLER, page=3),
        name="Rahmenvertrag.pdf",
    )

    passages = corpus.index.passages(corpus.all(), _query(TERM, "delivery"), limit=10)

    assert [p.page for p in passages] == [1, 2] or [p.page for p in passages] == [2, 1]
    by_page = {p.page: p for p in passages}
    exact, semantic = by_page[1], by_page[2]
    assert exact.document_id == semantic.document_id == d1.id
    assert exact.document_name == "Rahmenvertrag.pdf"
    assert exact.repository_name == "Legal"
    assert exact.text == TERM_TEXT
    assert exact.exact_match
    assert not semantic.exact_match
    assert semantic.similarity == pytest.approx(1.0, abs=1e-4)
    assert exact.similarity is not None
    assert abs(exact.similarity) < 0.2
    assert passages[0].score >= passages[1].score


def test_passages_without_query_vector_have_no_similarity(corpus: Corpus) -> None:
    corpus.document("Legal", TERM_TEXT, FILLER)

    passages = corpus.index.passages(corpus.all(), SearchQuery(TERM), limit=10)

    assert len(passages) == 1
    assert passages[0].exact_match
    assert passages[0].similarity is None


def test_passages_respect_the_limit(corpus: Corpus) -> None:
    corpus.document("Legal", *[f"{TERM_TEXT} Absatz {n}." for n in range(6)])

    assert len(corpus.index.passages(corpus.all(), SearchQuery(TERM), limit=4)) == 4


# --- PostgreSQL only: linguistic matching -----------------------------------------------------


@pytest.fixture
def postgres_corpus(corpus: Corpus) -> Corpus:
    if not isinstance(corpus.index, PostgresSearchIndex):
        pytest.skip("linguistic matching of the PostgreSQL adapter")
    return corpus


def test_query_terms_match_in_the_language_of_each_document(postgres_corpus: Corpus) -> None:
    # ADR-0009: no query language detection; each chunk is matched in its own configuration.
    corpus = postgres_corpus
    german = corpus.document(
        "Legal", "Die Verträge wurden verlängert.", config=TextSearchConfig.GERMAN
    )
    english = corpus.document(
        "Legal", "The contracts were extended.", config=TextSearchConfig.ENGLISH
    )

    assert _ids(corpus, SearchQuery("Vertrag")) == [german.id]
    assert _ids(corpus, SearchQuery("contract")) == [english.id]


def test_filter_terms_match_in_the_language_of_each_document(postgres_corpus: Corpus) -> None:
    corpus = postgres_corpus
    german = corpus.document(
        "Legal", "Die Verträge wurden verlängert.", config=TextSearchConfig.GERMAN
    )
    english = corpus.document(
        "Legal", "The contracts were extended.", config=TextSearchConfig.ENGLISH
    )

    assert _ids(corpus, _only(Term("Vertrag"))) == [german.id]
    assert _ids(corpus, _only(Term("contract"))) == [english.id]


def test_identifier_is_found_by_trigram_similarity(postgres_corpus: Corpus) -> None:
    corpus = postgres_corpus
    d1 = corpus.document("Legal", "Vertragsnummer RV2024117 vom 3. Januar.")

    assert _ids(corpus, SearchQuery("RV-2024117")) == [d1.id]


def test_trigram_match_is_not_an_exact_match(postgres_corpus: Corpus) -> None:
    corpus = postgres_corpus
    corpus.document("Legal", "Vertragsnummer RV2024117 vom 3. Januar.")

    (passage,) = corpus.index.passages(corpus.all(), SearchQuery("RV-2024117"), limit=10)

    assert not passage.exact_match


# --- Filters and facets (ADR-0017) ------------------------------------------------------------


def _filtered(
    corpus: Corpus, query: SearchQuery, filters: SearchFilter, scope: RepositoryScope | None = None
) -> list[UUID]:
    page = corpus.index.search(scope or corpus.all(), query, filters=filters, offset=0, limit=100)
    return [hit.document_id for hit in page.hits]


@pytest.mark.parametrize("match", [MatchKind.KEYWORD, MatchKind.EXACT, MatchKind.SEMANTIC])
def test_each_filter_excludes_documents_in_every_sub_query(
    corpus: Corpus, match: MatchKind
) -> None:
    alice = make_user("alice")
    add_users(corpus.unit_of_work, alice)
    keep = corpus.document("Legal", TERM_TEXT, keywords="supply", name="Rahmenvertrag.pdf")
    other = corpus.document("Legal", TERM_TEXT, keywords="supply", name="Nachtrag_1.pdf")
    old = corpus.document(
        "Legal",
        TERM_TEXT,
        keywords="supply",
        name="Alt.pdf",
        uploader_id=alice.id,
        uploaded_at=T0 - timedelta(days=30),
    )
    text = "Lieferung Ersatzteilen" if match is MatchKind.KEYWORD else TERM
    query = _query(text, "supply")
    only = frozenset({match})

    assert set(_filtered(corpus, query, SearchFilter(match=only))) == {keep.id, other.id, old.id}
    assert _filtered(corpus, query, SearchFilter(match=only, name_contains="RAHMEN")) == [keep.id]
    assert _filtered(corpus, query, SearchFilter(match=only, name_contains="_1")) == [other.id]
    assert _filtered(corpus, query, SearchFilter(match=only, name_contains="%")) == []
    assert _filtered(
        corpus, query, SearchFilter(match=only, uploader_ids=frozenset({alice.id}))
    ) == [old.id]
    assert _filtered(corpus, query, SearchFilter(match=only, uploaded_before=T0)) == [old.id]
    assert set(_filtered(corpus, query, SearchFilter(match=only, uploaded_from=T0))) == {
        keep.id,
        other.id,
    }
    assert _filtered(
        corpus, query, SearchFilter(match=only, document_ids=frozenset({other.id}))
    ) == [other.id]


def test_filtered_documents_count_nowhere(corpus: Corpus) -> None:
    corpus.document("Legal", TERM_TEXT, name="A.pdf")
    b = corpus.document("HR", TERM_TEXT, name="B.pdf")

    page = corpus.index.search(
        corpus.all(), _query(TERM), filters=SearchFilter(name_contains="B."), offset=0, limit=10
    )
    passages = corpus.index.passages(
        corpus.all(), _query(TERM), filters=SearchFilter(name_contains="B."), limit=10
    )

    assert [h.document_id for h in page.hits] == [b.id]
    assert page.total == 1
    assert [f.name for f in page.facets.repositories] == ["HR"]
    assert [f.count for f in page.facets.uploaders] == [1]
    assert {p.document_id for p in passages} == {b.id}


def test_boolean_and_metadata_filters_both_hold(corpus: Corpus) -> None:
    """REQ-SRCH-6 and REQ-SRCH-7 combine by AND, also in the filter-only sub-query."""
    keep = corpus.document("Legal", TERM_TEXT, name="Rahmenvertrag.pdf")
    corpus.document("Legal", TERM_TEXT, name="Nachtrag.pdf")
    corpus.document("Legal", TERM_TEXT, "Entwurf.", name="Rahmenvertrag_Entwurf.pdf")
    by_name = SearchFilter(name_contains="Rahmenvertrag")
    search_filter = AllOf((Term(TERM), Not(Term("Entwurf"))))

    filter_only = corpus.index.search(
        corpus.all(), _only(search_filter), filters=by_name, offset=0, limit=10
    )
    with_query = _filtered(corpus, SearchQuery(TERM, search_filter=search_filter), by_name)
    passages = corpus.index.passages(
        corpus.all(), SearchQuery(TERM, search_filter=search_filter), filters=by_name, limit=10
    )

    assert [hit.document_id for hit in filter_only.hits] == [keep.id]
    assert filter_only.total == 1
    assert [f.count for f in filter_only.facets.repositories] == [1]
    assert with_query == [keep.id]
    assert {p.document_id for p in passages} == {keep.id}


def test_a_document_filter_cannot_leave_the_scope(corpus: Corpus) -> None:
    hr = corpus.document("HR", TERM_TEXT)

    ids = _filtered(
        corpus, _query(TERM), SearchFilter(document_ids=frozenset({hr.id})), corpus.scope("Legal")
    )

    assert ids == []


def _chunk_id(corpus: Corpus, document: Document, page: int) -> UUID:
    with corpus.unit_of_work() as uow:
        return next(c.id for c in uow.chunks.list_for_document(document.id) if c.page == page)


def test_a_chunk_selection_adds_single_passages_to_selected_documents(corpus: Corpus) -> None:
    """A context's selection (ADR-0017, rule 9): whole documents OR single chunks."""
    whole = corpus.document("Legal", TERM_TEXT, f"Anlage {TERM}.", name="Ganz.pdf")
    partly = corpus.document("Legal", TERM_TEXT, f"Preisliste {TERM}.", name="Teil.pdf")
    corpus.document("Legal", TERM_TEXT, name="Andere.pdf")
    page_2 = _chunk_id(corpus, partly, 2)
    selection = SearchFilter(document_ids=frozenset({whole.id}), chunk_ids=frozenset({page_2}))

    passages = corpus.index.passages(corpus.all(), _query(TERM), filters=selection, limit=20)
    page = corpus.index.search(corpus.all(), _query(TERM), filters=selection, offset=0, limit=10)
    only_chunks = corpus.index.passages(
        corpus.all(), _query(TERM), filters=SearchFilter(chunk_ids=frozenset({page_2})), limit=20
    )

    assert {(p.document_id, p.page) for p in passages} == {
        (whole.id, 1),
        (whole.id, 2),
        (partly.id, 2),
    }
    assert {h.document_id for h in page.hits} == {whole.id, partly.id}
    assert next(h for h in page.hits if h.document_id == partly.id).page == 2
    assert [(p.document_id, p.page) for p in only_chunks] == [(partly.id, 2)]


def test_a_chunk_selection_cannot_leave_the_scope(corpus: Corpus) -> None:
    hr = corpus.document("HR", TERM_TEXT)
    selection = SearchFilter(chunk_ids=frozenset({_chunk_id(corpus, hr, 1)}))

    assert (
        corpus.index.passages(corpus.scope("Legal"), _query(TERM), filters=selection, limit=10)
        == []
    )


def test_a_selected_chunk_is_found_by_its_vector_alone(corpus: Corpus) -> None:
    """The vector sub-query keeps scanning for a narrow chunk selection (iterative scans)."""
    for i in range(30):
        corpus.document("Legal", Text(f"{FILLER} {i}", concept="supply"), name=f"F{i}.pdf")
    target = corpus.document("Legal", FILLER, Text(FILLER, concept="supply"), name="Ziel.pdf")
    selection = SearchFilter(chunk_ids=frozenset({_chunk_id(corpus, target, 2)}))

    passages = corpus.index.passages(
        corpus.all(), SearchQuery("Lieferung", hash_vector("supply")), filters=selection, limit=5
    )

    assert [(p.document_id, p.page) for p in passages] == [(target.id, 2)]


def test_a_chosen_selection_yields_all_its_text_chunks_matching_ones_first(
    corpus: Corpus,
) -> None:
    """A context's selection (ADR-0017, rule 10): nothing is dropped for lack of similarity."""
    chosen = corpus.document("Legal", FILLER, TERM_TEXT, f"{FILLER} Anlage", name="Gewählt.pdf")
    corpus.document("Legal", FILLER, name="Andere.pdf")
    ids = frozenset({chosen.id})
    unrelated = SearchQuery("Photosynthese", hash_vector("unrelated"))

    plain = corpus.index.passages(
        corpus.all(), unrelated, filters=SearchFilter(document_ids=ids), limit=10
    )
    all_pages = corpus.index.passages(
        corpus.all(), unrelated, filters=SearchFilter(document_ids=ids, chosen=True), limit=10
    )
    term_first = corpus.index.passages(
        corpus.all(), _query(TERM), filters=SearchFilter(document_ids=ids, chosen=True), limit=10
    )

    assert plain == []
    assert {(p.document_id, p.page) for p in all_pages} == {(chosen.id, n) for n in (1, 2, 3)}
    assert term_first[0].page == 2
    assert sorted(p.page for p in term_first) == [1, 2, 3]


def test_hits_name_their_best_passage(corpus: Corpus) -> None:
    document = corpus.document("Legal", FILLER, TERM_TEXT)

    (hit,) = corpus.index.search(corpus.all(), _query(TERM), offset=0, limit=10).hits

    assert hit.page == 2
    assert hit.passage_id == _chunk_id(corpus, document, 2)


def test_disabled_sub_queries_contribute_nothing(corpus: Corpus) -> None:
    exact = corpus.document("Legal", TERM_TEXT)
    meaning = corpus.document("Legal", FILLER, keywords="supply")
    query = _query(TERM, "supply")

    assert set(_filtered(corpus, query, SearchFilter())) == {exact.id, meaning.id}
    assert _filtered(corpus, query, SearchFilter(match=frozenset({MatchKind.EXACT}))) == [exact.id]
    assert _filtered(corpus, query, SearchFilter(match=frozenset({MatchKind.SEMANTIC}))) == [
        meaning.id
    ]
    # Semantic only, but no query vector: no sub-query can run.
    assert (
        _filtered(corpus, SearchQuery(TERM), SearchFilter(match=frozenset({MatchKind.SEMANTIC})))
        == []
    )


def test_min_similarity_only_raises_the_configured_threshold(corpus: Corpus) -> None:
    d1 = corpus.document("Legal", FILLER, keywords="supply")
    query = _query("replacement components", "supply")

    assert _filtered(corpus, query, SearchFilter(min_similarity=0.0)) == [d1.id]
    assert _filtered(corpus, query, SearchFilter(min_similarity=1.0)) == [d1.id]
    # Nearly orthogonal vectors stay below the configured 0.5 even with a lower request.
    assert _filtered(corpus, _query("other", "unrelated"), SearchFilter(min_similarity=0.0)) == []


def test_hits_carry_uploader_and_facets_are_ordered(corpus: Corpus) -> None:
    alice = make_user("alice")
    add_users(corpus.unit_of_work, alice)
    corpus.document("Legal", TERM_TEXT)
    corpus.document("HR", TERM_TEXT)
    corpus.document("HR", TERM_TEXT, uploader_id=alice.id)

    page = corpus.index.search(corpus.all(), _query(TERM), offset=0, limit=1)

    assert len(page.hits) == 1
    assert page.hits[0].uploader_username in {"alice", "bob"}
    assert page.hits[0].uploaded_at == T0
    assert [(f.name, f.count) for f in page.facets.repositories] == [("HR", 2), ("Legal", 1)]
    assert [(f.name, f.count) for f in page.facets.uploaders] == [("bob", 2), ("alice", 1)]


# --- Embedded passages for the passage map (REQ-MAP-1, REQ-MAP-2, ADR-0018) ---------------------


def test_embedded_passages_are_those_of_the_scope_only(corpus: Corpus) -> None:
    legal = corpus.document("Legal", TERM_TEXT, FILLER)
    corpus.document("HR", "Urlaubsantrag")

    result = corpus.index.embedded_passages(corpus.scope("Legal"), limit=100)

    assert {e.passage.document_id for e in result.passages} == {legal.id}
    assert result.total == 2


def test_embedded_passages_carry_passage_details_and_vector(corpus: Corpus) -> None:
    document = corpus.document(
        "Legal", Text(TERM_TEXT, page=4), name="Rahmen.pdf", config=TextSearchConfig.ENGLISH
    )

    result = corpus.index.embedded_passages(corpus.all(), limit=100)

    embedded = result.passages[0]
    passage = embedded.passage
    assert passage.document_id == document.id
    assert passage.document_name == "Rahmen.pdf"
    assert passage.repository_id == corpus.repositories["Legal"].id
    assert passage.repository_name == "Legal"
    assert passage.page == 4
    assert passage.language is TextSearchConfig.ENGLISH
    assert passage.text == TERM_TEXT
    assert embedded.vector == pytest.approx(hash_vector(TERM_TEXT), abs=1e-6)


def test_embedded_passages_leave_out_unsearchable_and_unembedded_chunks(corpus: Corpus) -> None:
    kept = corpus.document("Legal", FILLER)
    corpus.document("Legal", FILLER, status=ProcessingStatus.PROCESSING)
    corpus.document("Legal", FILLER, active=False)
    corpus.document("Legal", Text(FILLER, model=None), Text(FILLER, model="test/other"))
    corpus.repository("Archive", active=False)
    corpus.document("Archive", FILLER)

    result = corpus.index.embedded_passages(corpus.all(), limit=100)

    assert [e.passage.document_id for e in result.passages] == [kept.id]
    assert result.total == 1


def test_embedded_passages_are_newest_documents_first_and_capped(corpus: Corpus) -> None:
    old = corpus.document("Legal", "alt eins", "alt zwei", uploaded_at=T0 - timedelta(days=9))
    new = corpus.document("HR", "neu eins", "neu zwei", "neu drei", uploaded_at=T0)

    result = corpus.index.embedded_passages(corpus.all(), limit=4)

    assert [(e.passage.document_id, e.passage.text) for e in result.passages] == [
        (new.id, "neu eins"),
        (new.id, "neu zwei"),
        (new.id, "neu drei"),
        (old.id, "alt eins"),
    ]
    assert result.total == 5


def test_no_embedded_passages_give_an_empty_result(corpus: Corpus) -> None:
    result = corpus.index.embedded_passages(corpus.all(), limit=100)

    assert result.passages == []
    assert result.total == 0


# --- Extracted fields (REQ-SRCH-10..13, ADR-0019) ---------------------------------------------


def _invoice_template(corpus: Corpus, name: str = "Invoice") -> Template:
    template = Template(
        id=uuid4(),
        repository_id=None,
        name=name,
        description=None,
        fields=(
            template_field("number", "Invoice number", FieldType.TEXT),
            template_field("total", "Total", FieldType.NUMBER),
            template_field("issued", "Issue date", FieldType.DATE),
            template_field("vendor", "Vendor", FieldType.CHOICE, choices=["Muster", "Beispiel"]),
        ),
        created_at=T0,
        updated_at=T0,
    )
    with corpus.unit_of_work() as uow:
        uow.templates.add(template)
        uow.commit()
    return template


def _extracted(
    corpus: Corpus, document: Document, template: Template, values: list[FieldValue]
) -> None:
    with corpus.unit_of_work() as uow:
        uow.extractions.save(
            Extraction(document.id, template.id, status=ExtractionStatus.EXTRACTED)
        )
        uow.extractions.replace_values(document.id, template.id, values)
        uow.commit()


def _invoice(
    corpus: Corpus,
    template: Template,
    name: str,
    number: str | None = None,
    total: str | None = None,
    issued: date | None = None,
    vendor: str | None = None,
    *,
    uploaded_at: datetime = T0,
) -> Document:
    document = corpus.document("Legal", f"Rechnung {name}", name=name, uploaded_at=uploaded_at)
    values = [
        FieldValue(key, type_, value)
        for key, type_, value in (
            ("number", FieldType.TEXT, number),
            ("total", FieldType.NUMBER, None if total is None else Decimal(total)),
            ("issued", FieldType.DATE, issued),
            ("vendor", FieldType.CHOICE, vendor),
        )
        if value is not None
    ]
    _extracted(corpus, document, template, values)
    return document


@dataclass
class Invoices:
    template: Template
    names: dict[UUID, str]

    def ref(self, key: str) -> FieldRef:
        spec = self.template.field(key)
        assert spec is not None
        return FieldRef(self.template.id, key, spec.type)


@pytest.fixture
def invoices(corpus: Corpus) -> Invoices:
    """Three invoices of the Invoice template in Legal, one without values; another template's
    document with the same keys; a document without template."""
    template = _invoice_template(corpus)
    other = _invoice_template(corpus, "Order")
    documents = [
        _invoice(corpus, template, "a.pdf", "RE-1", "1190.50", date(2024, 3, 1), "Muster"),
        _invoice(
            corpus,
            template,
            "b.pdf",
            "RE-22",
            "99",
            date(2024, 5, 2),
            "Beispiel",
            uploaded_at=T0 + timedelta(days=1),
        ),
        _invoice(corpus, template, "c.pdf", uploaded_at=T0 + timedelta(days=2)),
        _invoice(corpus, other, "order.pdf", "RE-1", "5000", date(2024, 3, 1), "Muster"),
        corpus.document("Legal", "Rechnung plain.pdf", name="plain.pdf"),
    ]
    return Invoices(template, {d.id: d.name for d in documents})


def _browse(
    corpus: Corpus,
    invoices: Invoices,
    *conditions: FieldCondition,
    options: ResultOptions = NO_OPTIONS,
    query: SearchQuery | None = None,
) -> HitPage:
    return corpus.index.search(
        corpus.all(),
        query or SearchQuery(None),
        filters=SearchFilter(fields=conditions),
        options=options,
        offset=0,
        limit=100,
    )


def _names(invoices: Invoices, page: HitPage) -> list[str]:
    return [invoices.names[hit.document_id] for hit in page.hits]


@pytest.mark.parametrize(
    ("key", "operator", "values", "expected"),
    [
        ("number", FieldOperator.EQUALS, ("re-1",), ["a.pdf"]),
        ("number", FieldOperator.CONTAINS, ("E-2",), ["b.pdf"]),
        ("number", FieldOperator.CONTAINS, ("%",), []),
        ("number", FieldOperator.HAS_VALUE, (), ["b.pdf", "a.pdf"]),
        ("total", FieldOperator.EQUALS, (Decimal("99.00"),), ["b.pdf"]),
        ("total", FieldOperator.AT_LEAST, (Decimal("1190.5"),), ["a.pdf"]),
        ("total", FieldOperator.BELOW, (Decimal(1000),), ["b.pdf"]),
        ("issued", FieldOperator.EQUALS, (date(2024, 3, 1),), ["a.pdf"]),
        ("issued", FieldOperator.AT_LEAST, (date(2024, 4, 1),), ["b.pdf"]),
        ("issued", FieldOperator.BELOW, (date(2024, 4, 1),), ["a.pdf"]),
        ("vendor", FieldOperator.EQUALS, ("muster",), ["a.pdf"]),
        ("vendor", FieldOperator.ANY_OF, ("Muster", "Beispiel"), ["b.pdf", "a.pdf"]),
    ],
)
def test_field_conditions_by_type_and_operator(
    corpus: Corpus,
    invoices: Invoices,
    key: str,
    operator: FieldOperator,
    values: tuple[str | Decimal | date, ...],
    expected: list[str],
) -> None:
    """Only documents of the condition's template; without query newest first (REQ-SRCH-10)."""
    condition = FieldCondition(invoices.ref(key), operator, values)

    assert _names(invoices, _browse(corpus, invoices, condition)) == expected


def test_field_conditions_combine_with_each_other_and_the_query(
    corpus: Corpus, invoices: Invoices
) -> None:
    has_number = FieldCondition(invoices.ref("number"), FieldOperator.HAS_VALUE)
    small = FieldCondition(invoices.ref("total"), FieldOperator.BELOW, (Decimal(100),))

    assert _names(invoices, _browse(corpus, invoices, has_number, small)) == ["b.pdf"]
    page = _browse(corpus, invoices, has_number, query=_query("Rechnung"))
    assert set(_names(invoices, page)) == {"a.pdf", "b.pdf"}
    assert page.total == 2


def test_browse_respects_scope_and_status(corpus: Corpus, invoices: Invoices) -> None:
    condition = FieldCondition(invoices.ref("number"), FieldOperator.HAS_VALUE)
    hidden = corpus.document("HR", "Rechnung hr.pdf", name="hr.pdf")
    _extracted(corpus, hidden, invoices.template, [FieldValue("number", FieldType.TEXT, "X")])
    invoices.names[hidden.id] = "hr.pdf"

    page = corpus.index.search(
        corpus.scope("Legal"),
        SearchQuery(None),
        filters=SearchFilter(fields=(condition,)),
        offset=0,
        limit=100,
    )

    assert "hr.pdf" not in _names(invoices, page)
    assert "hr.pdf" in _names(invoices, _browse(corpus, invoices, condition))


def test_field_facets_count_values_and_missing(corpus: Corpus, invoices: Invoices) -> None:
    has_template = FieldCondition(invoices.ref("issued"), FieldOperator.BELOW, (date(2030, 1, 1),))
    options = ResultOptions(facet_fields=(invoices.ref("vendor"), invoices.ref("number")))

    page = _browse(corpus, invoices, has_template, options=options, query=_query("Rechnung"))

    vendor, number = page.facets.fields
    assert vendor.field == invoices.ref("vendor")
    assert [(v.value, v.count) for v in vendor.values] == [("Beispiel", 1), ("Muster", 1)]
    assert vendor.missing == 0
    assert [(v.value, v.count) for v in number.values] == [("RE-1", 1), ("RE-22", 1)]

    everything = corpus.index.search(
        corpus.all(), _query("Rechnung"), options=options, offset=0, limit=1
    )
    vendor = everything.facets.fields[0]
    assert [(v.value, v.count) for v in vendor.values] == [("Beispiel", 1), ("Muster", 1)]
    assert vendor.missing == everything.total - 2


@pytest.mark.parametrize("descending", [False, True])
def test_order_by_a_field_puts_empty_values_last(
    corpus: Corpus, invoices: Invoices, descending: bool
) -> None:
    options = ResultOptions(order=FieldOrder(invoices.ref("total"), descending))

    page = corpus.index.search(
        corpus.all(), _query("Rechnung"), options=options, offset=0, limit=100
    )

    names = _names(invoices, page)
    ordered = ["b.pdf", "a.pdf"] if not descending else ["a.pdf", "b.pdf"]
    assert [n for n in names if n in {"a.pdf", "b.pdf"}] == ordered
    assert names.index(ordered[-1]) < min(
        names.index(n) for n in names if n not in {"a.pdf", "b.pdf"}
    )


def test_hits_carry_template_name_and_values(corpus: Corpus, invoices: Invoices) -> None:
    condition = FieldCondition(invoices.ref("number"), FieldOperator.EQUALS, ("RE-1",))

    page = _browse(corpus, invoices, condition)

    hit = page.hits[0]
    assert hit.template_name == "Invoice"
    assert hit.fields == (
        HitField("number", "Invoice number", FieldType.TEXT, "RE-1"),
        HitField("total", "Total", FieldType.NUMBER, Decimal("1190.50")),
        HitField("issued", "Issue date", FieldType.DATE, date(2024, 3, 1)),
        HitField("vendor", "Vendor", FieldType.CHOICE, "Muster"),
    )
    plain = corpus.index.search(corpus.all(), _query("plain.pdf"), offset=0, limit=100)
    first = next(h for h in plain.hits if invoices.names[h.document_id] == "plain.pdf")
    assert first.template_name is None
    assert first.fields == ()


def test_the_fields_chunk_is_searchable_but_no_passage(corpus: Corpus) -> None:
    template = _invoice_template(corpus)
    document = corpus.document("Legal", FILLER)
    _extracted(corpus, document, template, [FieldValue("number", FieldType.TEXT, "RE-4711")])
    text = "Invoice\nInvoice number: RE-4711"
    with corpus.unit_of_work() as uow:
        uow.chunks.replace_fields(
            document.id,
            Chunk(
                id=uuid4(),
                document_id=document.id,
                seq=FIELDS_CHUNK_SEQ,
                page=1,
                text=text,
                headings=(),
                text_search_config=TextSearchConfig.SIMPLE,
                embedding=hash_vector(text),
                embedding_model=MODEL,
                kind=ChunkKind.FIELDS,
            ),
        )
        uow.commit()

    assert _ids(corpus, _query("RE-4711")) == [document.id]
    passages = corpus.index.passages(corpus.all(), _query("RE-4711", text), limit=10)
    assert all(p.text != text for p in passages)
    embedded = corpus.index.embedded_passages(corpus.all(), limit=10)
    assert [e.passage.text for e in embedded.passages] == [FILLER]
    assert embedded.total == 1


def test_neighbors_are_page_specific_and_restricted_to_the_section_and_scope(
    corpus: Corpus,
) -> None:
    document = corpus.document("Legal", FILLER, TERM_TEXT, "Other section")
    with corpus.unit_of_work() as uow:
        chunks = uow.chunks.list_for_document(document.id)
        chunks = [
            replace(
                c,
                headings=("A" if c.seq < 2 else "B",),
                boxes=((0.1, 0.2, 0.8, 0.4),),
                embedding_version=2,
            )
            for c in chunks
        ]
        uow.chunks.replace(document.id, chunks)
        uow.commit()
    seeds = corpus.index.passages(corpus.all(), SearchQuery(TERM), limit=1)
    assert seeds[0].page == 2
    assert seeds[0].boxes == chunks[1].boxes
    (neighbor,) = corpus.index.neighbors(corpus.all(), seeds, SearchFilter())
    assert neighbor.chunk_id == chunks[0].id
    assert neighbor.page == 1
    assert corpus.index.neighbors(corpus.scope("HR"), seeds, SearchFilter()) == []
    selected = SearchFilter(chunk_ids=frozenset({seeds[0].chunk_id}))
    assert corpus.index.neighbors(corpus.all(), seeds, selected) == []
