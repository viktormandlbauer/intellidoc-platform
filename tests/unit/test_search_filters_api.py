"""US-17 search filters and facets through the HTTP API (in-memory adapters, ADR-0017).

Filters narrow a search inside the Principal's scope: they never widen it, and filtered-out
documents count nowhere, not in hits, totals or facets (REQ-SRCH-7..9).
"""

from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx2
import pytest

from intellidoc_platform.adapters.outbound.memory.processing import hash_vector
from intellidoc_platform.domain.documents import (
    Chunk,
    Document,
    ProcessingStatus,
    TextSearchConfig,
)
from tests.unit.conftest import D1_PAGES, Api

TERM = "2024-117"


def _search(api: Api, username: str, query: str = TERM, **filters: Any) -> httpx2.Response:
    return api.client.post(
        "/search", json={"query": query, "filters": filters}, headers=api.headers(username)
    )


def _names(response: httpx2.Response) -> set[str]:
    assert response.status_code == 200, response.text
    return {hit["document_name"] for hit in response.json()["items"]}


def _add_document(
    api: Api,
    repository: str,
    text: str,
    *,
    name: str,
    uploader: str = "bob",
    age: timedelta = timedelta(0),
    vector_of: str | None = None,
) -> Document:
    document = Document(
        id=uuid4(),
        repository_id=api.repositories[repository].id,
        uploader_id=api.users[uploader].id,
        name=name,
        size_bytes=100,
        sha256="cd" * 32,
        uploaded_at=api.clock.now() - age,
        processing_status=ProcessingStatus.INDEXED,
    )
    chunk = Chunk(
        id=uuid4(),
        document_id=document.id,
        seq=0,
        page=1,
        text=text,
        headings=(),
        text_search_config=TextSearchConfig.GERMAN,
        embedding=hash_vector(vector_of or text),
        embedding_model=api.embedder.model,
    )
    with api.store.unit_of_work() as uow:
        uow.documents.add(document)
        uow.chunks.replace(document.id, [chunk])
        uow.commit()
    return document


def _iso(document: Document) -> str:
    return document.uploaded_at.isoformat()


# --- REQ-SRCH-7: filters ----------------------------------------------------------------------


def test_name_filter_is_a_case_insensitive_substring(api: Api) -> None:
    _add_document(api, "R1", f"Nachtrag zu {TERM}.", name="Nachtrag.pdf")

    response = _search(api, "carol", name="  RAHMEN ")

    assert _names(response) == {"Rahmenvertrag.pdf"}
    assert response.json()["total"] == 1


def test_name_filter_treats_wildcards_literally(api: Api) -> None:
    _add_document(api, "R1", f"Nachtrag zu {TERM}.", name="Nachtrag_1.pdf")

    assert _names(_search(api, "carol", name="_1")) == {"Nachtrag_1.pdf"}
    assert _names(_search(api, "carol", name="%")) == set()


def test_uploader_filter(api: Api) -> None:
    _add_document(api, "R1", f"Nachtrag zu {TERM}.", name="Nachtrag.pdf", uploader="alice")

    response = _search(api, "carol", uploader_ids=[str(api.users["alice"].id)])

    assert _names(response) == {"Nachtrag.pdf"}


def test_upload_time_range_includes_from_and_excludes_before(api: Api) -> None:
    old = _add_document(api, "R1", f"Alt {TERM}.", name="Alt.pdf", age=timedelta(days=30))
    new = _add_document(api, "R1", f"Neu {TERM}.", name="Neu.pdf")

    assert _names(_search(api, "carol", uploaded_from=_iso(new))) == {"Neu.pdf"}
    assert _names(_search(api, "carol", uploaded_from=_iso(old), uploaded_before=_iso(new))) == {
        "Alt.pdf",
        "Rahmenvertrag.pdf",
    }


def test_document_filter_restricts_to_the_listed_documents(api: Api) -> None:
    other = _add_document(api, "R1", f"Nachtrag zu {TERM}.", name="Nachtrag.pdf")

    response = _search(api, "carol", document_ids=[str(other.id)])

    assert _names(response) == {"Nachtrag.pdf"}


def test_a_filter_never_widens_the_scope(api: Api) -> None:
    """dave holds no role in R1: listing D1 matches nothing, without disclosing it (no 404)."""
    response = _search(api, "dave", document_ids=[str(api.documents["D1"].id)])

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["total"] == 0


def test_empty_id_list_matches_nothing_without_querying_the_index(api: Api) -> None:
    response = _search(api, "carol", document_ids=[])

    assert response.json()["total"] == 0
    assert api.search_index.calls == 0
    assert api.embedder.queries == []


def test_filters_combine_with_and(api: Api) -> None:
    _add_document(api, "R1", f"Nachtrag zu {TERM}.", name="Rahmen-Nachtrag.pdf", uploader="alice")

    response = _search(api, "admin", name="rahmen", uploader_ids=[str(api.users["bob"].id)])

    assert _names(response) == {"Rahmenvertrag.pdf"}


@pytest.mark.parametrize(
    ("filters", "status"),
    [
        ({"match": []}, 422),
        ({"match": ["fuzzy"]}, 422),
        ({"min_similarity": 1.5}, 422),
        ({"uploaded_from": "2026-01-01T00:00:00"}, 422),  # no time zone
        ({"uploaded_from": "2026-02-01T00:00:00Z", "uploaded_before": "2026-01-01T00:00:00Z"}, 422),
        ({"name": "x" * 256}, 422),
        ({"unknown": 1}, 422),
    ],
)
def test_invalid_filters_are_rejected(api: Api, filters: dict[str, Any], status: int) -> None:
    response = _search(api, "carol", **filters)

    assert response.status_code == status
    assert response.json()["code"] == "validation_error"
    assert api.search_index.calls == 0


# --- REQ-SRCH-8: kinds of match ---------------------------------------------------------------


def test_exact_only_drops_documents_that_match_only_by_words(api: Api) -> None:
    _add_document(api, "R1", "Vertrag 2024, Anlage 117.", name="Wörter.pdf")

    assert "Wörter.pdf" in _names(_search(api, "carol", match=["keyword"]))
    assert _names(_search(api, "carol", match=["exact"])) == {"Rahmenvertrag.pdf"}


def test_without_semantic_matching_the_query_is_not_embedded(api: Api) -> None:
    response = _search(api, "carol", match=["keyword", "exact"])

    assert api.embedder.queries == []
    assert response.json()["semantic"] is True
    assert _names(response) == {"Rahmenvertrag.pdf"}


def test_semantic_only_finds_by_vector_and_reports_a_failed_embedding(api: Api) -> None:
    paraphrase = "How long in advance must one cancel?"
    api.embedder.aliases[paraphrase] = D1_PAGES[1]

    assert _names(_search(api, "carol", paraphrase, match=["semantic"])) == {"Rahmenvertrag.pdf"}

    api.embedder.available = False
    response = _search(api, "carol", paraphrase, match=["semantic"])
    assert response.json() | {"facets": None} == {
        "items": [],
        "total": 0,
        "offset": 0,
        "limit": 10,
        "semantic": False,
        "facets": None,
    }


def test_min_similarity_only_raises_the_threshold(api: Api) -> None:
    paraphrase = "How long in advance must one cancel?"
    api.embedder.aliases[paraphrase] = D1_PAGES[1]

    # Similarity 1 passes any threshold; a lower one than configured changes nothing.
    assert _names(_search(api, "carol", paraphrase, min_similarity=0.0)) == {"Rahmenvertrag.pdf"}
    assert _names(_search(api, "carol", paraphrase, min_similarity=1.0)) == {"Rahmenvertrag.pdf"}
    assert api.search_index.last_filters is not None
    assert api.search_index.last_filters.min_similarity_above(0.5) == 1.0
    assert api.search_index.last_filters.min_similarity_above(1.0) == 1.0


# --- REQ-SRCH-9: uploader, upload time and facets ---------------------------------------------


def test_facets_count_the_filtered_hits_per_repository_and_uploader(api: Api) -> None:
    _add_document(api, "R1", f"Nachtrag zu {TERM}.", name="Nachtrag.pdf", uploader="alice")
    _add_document(api, "R2", f"Personal {TERM}.", name="Personal.pdf", uploader="dave")
    _add_document(api, "R2", f"Personal 2 {TERM}.", name="Personal2.pdf", uploader="dave")

    body = _search(api, "admin").json()

    assert body["total"] == 4
    assert body["facets"] == {
        "repositories": [
            {"id": str(api.repositories["R2"].id), "name": "HR", "count": 2},
            {"id": str(api.repositories["R1"].id), "name": "Legal", "count": 2},
        ],
        "uploaders": [
            {"id": str(api.users["dave"].id), "name": "dave", "count": 2},
            {"id": str(api.users["alice"].id), "name": "alice", "count": 1},
            {"id": str(api.users["bob"].id), "name": "bob", "count": 1},
        ],
        "fields": [],
    }

    filtered = _search(api, "admin", uploader_ids=[str(api.users["dave"].id)]).json()
    assert filtered["facets"]["repositories"] == [
        {"id": str(api.repositories["R2"].id), "name": "HR", "count": 2}
    ]


def test_facets_never_include_documents_outside_the_scope(api: Api) -> None:
    _add_document(api, "R2", f"Personal {TERM}.", name="Personal.pdf", uploader="dave")

    body = _search(api, "carol").json()

    assert [f["name"] for f in body["facets"]["repositories"]] == ["Legal"]
    assert [f["name"] for f in body["facets"]["uploaders"]] == ["bob"]


def test_answers_accept_the_same_filters(api: Api) -> None:
    other = _add_document(
        api, "R1", "Die Frist beträgt sechs Wochen.", name="Andere.pdf", vector_of=D1_PAGES[1]
    )
    question = "Wie lang ist die Kündigungsfrist?"
    api.embedder.aliases[question] = D1_PAGES[1]

    response = api.client.post(
        "/answers",
        json={"question": question, "filters": {"document_ids": [str(other.id)]}},
        headers=api.headers("carol"),
    )

    assert response.status_code == 200, response.text
    sources = response.json()["sources"]
    assert sources
    assert {s["document_id"] for s in sources} == {str(other.id)}
