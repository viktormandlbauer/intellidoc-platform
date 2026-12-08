"""Search query, ranking parameters and excerpts (REQ-SRCH-1, REQ-SRCH-3, ADR-0009)."""

from uuid import uuid4

import pytest

from intellidoc_platform.bootstrap.config import ApiSettings
from intellidoc_platform.domain.errors import InvalidValue
from intellidoc_platform.domain.search import (
    EXCERPT_MAX_CHARS,
    FILTER_MAX_DEPTH,
    FILTER_MAX_TERMS,
    TERM_MAX_LENGTH,
    AllOf,
    AnyOf,
    Filter,
    Not,
    Ranking,
    SearchFilter,
    SearchQuery,
    Term,
    excerpt,
    positive_terms,
    search_filter,
    search_text,
)


def test_search_text_strips_and_accepts_1_to_500_characters() -> None:
    assert search_text("  2024-117 ") == "2024-117"
    assert search_text("x" * 500) == "x" * 500
    for invalid in ("", "   ", "x" * 501):
        with pytest.raises(InvalidValue):
            search_text(invalid)


def test_ranking_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError, match="candidates"):
        Ranking(candidates=0)
    with pytest.raises(ValueError, match="min_similarity"):
        Ranking(min_similarity=1.5)
    with pytest.raises(ValueError, match="trigram_threshold"):
        Ranking(trigram_threshold=-0.1)


def test_short_text_is_the_whole_excerpt_with_whitespace_collapsed() -> None:
    assert excerpt("Rahmenvertrag\n 2024-117\tgilt.", "2024-117") == "Rahmenvertrag 2024-117 gilt."


def test_excerpt_is_taken_around_the_query_and_cut_at_word_boundaries() -> None:
    words = [f"wort{n}" for n in range(200)]
    words[120] = "2024-117"
    text = " ".join(words)

    result = excerpt(text, "2024-117")

    assert "2024-117" in result
    assert len(result) <= EXCERPT_MAX_CHARS
    assert result.startswith("…")
    assert result.endswith("…")
    inner = result.strip("…")
    assert inner in text
    assert text[text.index(inner) - 1] == " "
    assert text[text.index(inner) + len(inner)] == " "


def test_excerpt_falls_back_to_a_query_word_case_insensitively() -> None:
    text = "Einleitung " * 60 + "Die Kündigungsfrist beträgt drei Monate. " + "Schluss " * 60

    result = excerpt(text, "kündigungsfrist vertrag")

    assert "Kündigungsfrist beträgt" in result


def test_excerpt_without_a_match_starts_at_the_beginning() -> None:
    text = "Anfang des Textes " + "weiter " * 100

    result = excerpt(text, "Bedeutung")

    assert result.startswith("Anfang des Textes")
    assert result.endswith("…")
    assert len(result) <= EXCERPT_MAX_CHARS


def test_excerpt_of_a_match_at_the_end_ends_with_the_text() -> None:
    text = "Anfang " * 100 + "Rahmenvertrag 2024-117"

    result = excerpt(text, "2024-117")

    assert result.endswith("Rahmenvertrag 2024-117")
    assert result.startswith("…")


def test_api_settings_carry_the_search_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "DATABASE_URL": "postgresql+psycopg://u:p@db/x",
        "S3_ENDPOINT_URL": "http://rustfs:9000",
        "S3_ACCESS_KEY_ID": "key",
        "S3_SECRET_ACCESS_KEY": "secret",
        "RABBITMQ_URL": "amqp://u:p@mq/",
        "JWT_SECRET": "s" * 32,
        "EMBEDDING_URL": "http://embedding:80",
        "SEARCH_CANDIDATES": "50",
        "SEARCH_MIN_SIMILARITY": "0.6",
        "SEARCH_EMBEDDING_TIMEOUT_SECONDS": "0.5",
        # The answer threshold may not be below the search minimum (ADR-0010).
        "ANSWER_MIN_SIMILARITY": "0.6",
    }.items():
        monkeypatch.setenv(f"INTELLIDOC_{name}", value)

    settings = ApiSettings()  # type: ignore[call-arg]  # values come from the environment

    assert settings.ranking() == Ranking(candidates=50, min_similarity=0.6)
    assert settings.search_embedding_timeout_seconds == 0.5
    assert settings.embedding_model == "BAAI/bge-m3"
    assert settings.answer_limits().min_similarity == 0.6


def test_an_answer_threshold_below_the_search_minimum_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in {
        "DATABASE_URL": "postgresql+psycopg://u:p@db/x",
        "S3_ENDPOINT_URL": "http://rustfs:9000",
        "S3_ACCESS_KEY_ID": "key",
        "S3_SECRET_ACCESS_KEY": "secret",
        "RABBITMQ_URL": "amqp://u:p@mq/",
        "JWT_SECRET": "s" * 32,
        "EMBEDDING_URL": "http://embedding:80",
        "SEARCH_MIN_SIMILARITY": "0.6",
        "ANSWER_MIN_SIMILARITY": "0.55",
    }.items():
        monkeypatch.setenv(f"INTELLIDOC_{name}", value)

    with pytest.raises(ValueError, match="INTELLIDOC_ANSWER_MIN_SIMILARITY"):
        ApiSettings()  # type: ignore[call-arg]  # values come from the environment


# --- Boolean filter ---------------------------------------------------------------------------


def test_search_filter_strips_terms_and_keeps_the_structure() -> None:
    raw = AllOf((AnyOf((Term(" Rechnung "), Term("Invoice"))), Not(Term("Entwurf\n"))))

    assert search_filter(raw) == AllOf(
        (AnyOf((Term("Rechnung"), Term("Invoice"))), Not(Term("Entwurf")))
    )


@pytest.mark.parametrize(
    "invalid",
    [
        Term("   "),
        Term("x" * (TERM_MAX_LENGTH + 1)),
        AllOf(()),
        AnyOf((Term("a"), AnyOf(()))),
        AnyOf(tuple(Term(str(n)) for n in range(FILTER_MAX_TERMS + 1))),
    ],
)
def test_search_filter_rejects_empty_or_oversized_filters(invalid: Filter) -> None:
    with pytest.raises(InvalidValue):
        search_filter(invalid)


def test_search_filter_limits_the_depth() -> None:
    node: Filter = Term("a")
    for _ in range(FILTER_MAX_DEPTH - 1):
        node = Not(node)
    assert search_filter(node) == node

    with pytest.raises(InvalidValue):
        search_filter(AllOf((node,)))


def test_positive_terms_skip_negated_ones_and_duplicates() -> None:
    node = AllOf(
        (
            AnyOf((Term("a"), Term("b"), Term("a"))),
            Not(Term("c")),
            Not(AnyOf((Term("d"), Not(Term("e"))))),
        )
    )

    assert positive_terms(node) == ["a", "b", "e"]


def test_search_query_without_text_or_a_positive_filter_term_browses() -> None:
    # Allowed only with field conditions; the use case checks that (REQ-SRCH-10).
    assert SearchQuery(None).browse
    assert SearchQuery(None, search_filter=Not(Term("Entwurf"))).browse
    assert not SearchQuery(None, search_filter=Term("Entwurf")).browse
    assert not SearchQuery("Entwurf").browse
    with pytest.raises(ValueError, match="vector"):
        SearchQuery(None, (1.0,), Term("a"))

    assert SearchQuery("2024-117", search_filter=Not(Term("Entwurf"))).anchor == "2024-117"
    assert SearchQuery(None, search_filter=AnyOf((Term("a b"), Term("c")))).anchor == "a b c"


# --- ADR-0017, rule 9: a context's selection of documents and chunks --------------------------


def test_document_ids_alone_select_whole_documents() -> None:
    document, chunk = uuid4(), uuid4()
    selection = SearchFilter(document_ids=frozenset({document}))

    assert selection.selects(document, chunk)
    assert not selection.selects(uuid4(), chunk)
    assert SearchFilter().selects(uuid4(), uuid4())


def test_chunk_ids_add_single_chunks_to_the_selected_documents() -> None:
    document, chunk = uuid4(), uuid4()
    selection = SearchFilter(document_ids=frozenset({document}), chunk_ids=frozenset({chunk}))

    assert selection.selects(document, uuid4())
    assert selection.selects(uuid4(), chunk)
    assert not selection.selects(uuid4(), uuid4())
    assert not SearchFilter(chunk_ids=frozenset({chunk})).selects(document, uuid4())


def test_an_empty_selection_matches_nothing() -> None:
    assert SearchFilter(document_ids=frozenset()).matches_nothing
    assert SearchFilter(document_ids=frozenset(), chunk_ids=frozenset()).matches_nothing
    assert SearchFilter(chunk_ids=frozenset()).matches_nothing
    selected_chunk = frozenset({uuid4()})
    assert not SearchFilter(document_ids=frozenset(), chunk_ids=selected_chunk).matches_nothing
    assert not SearchFilter().matches_nothing
