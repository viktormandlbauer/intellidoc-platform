"""US-19 passage map through the HTTP API (in-memory adapters, ADR-0018).

The in-memory layout puts a passage at its vector's first two components, so positions are
predictable; the UMAP adapter has its own tests in ``test_umap_layout.py``.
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
from tests.unit.conftest import D1_PAGES, MAP_MAX_PASSAGES, Api

# Who sees D1's passages (R1) in the base state: like search (REQ-ACL-5).
SEES_D1 = {"admin": True, "alice": True, "bob": True, "carol": True, "dave": False, "erin": False}


def _map(api: Api, username: str, **body: Any) -> httpx2.Response:
    return api.client.post("/map", json=body, headers=api.headers(username))


def _ok(response: httpx2.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _add_document(
    api: Api,
    repository: str,
    *texts: str,
    status: ProcessingStatus = ProcessingStatus.INDEXED,
    age: timedelta = timedelta(0),
    model: str | None = None,
) -> Document:
    document = Document(
        id=uuid4(),
        repository_id=api.repositories[repository].id,
        uploader_id=api.users["bob"].id,
        name="Anlage.pdf",
        size_bytes=100,
        sha256="cd" * 32,
        uploaded_at=api.clock.now() - age,
        processing_status=status,
    )
    chunks = [
        Chunk(
            id=uuid4(),
            document_id=document.id,
            seq=seq,
            page=seq + 1,
            text=text,
            headings=(),
            text_search_config=TextSearchConfig.ENGLISH,
            embedding=hash_vector(text),
            embedding_model=model or api.embedder.model,
        )
        for seq, text in enumerate(texts)
    ]
    with api.store.unit_of_work() as uow:
        uow.documents.add(document)
        uow.chunks.replace(document.id, chunks)
        uow.commit()
    return document


@pytest.mark.parametrize(("username", "sees"), SEES_D1.items())
def test_map_contains_only_passages_the_principal_may_search(
    api: Api, username: str, sees: bool
) -> None:
    body = _ok(_map(api, username))

    expected = len(D1_PAGES) if sees else 0
    assert len(body["items"]) == expected
    assert body["total"] == expected


def test_passage_carries_document_repository_page_language_excerpt_and_position(api: Api) -> None:
    body = _ok(_map(api, "carol"))

    first = body["items"][0]
    vector = hash_vector(D1_PAGES[0])
    assert first["document_id"] == str(api.documents["D1"].id)
    assert first["document_name"] == "Rahmenvertrag.pdf"
    assert first["repository_id"] == str(api.repositories["R1"].id)
    assert first["repository_name"] == "Legal"
    assert first["page"] == 1
    assert first["language"] == "german"
    assert first["excerpt"] == D1_PAGES[0]
    assert (first["x"], first["y"]) == pytest.approx((vector[0], vector[1]))
    assert body["question"] is None
    assert body["semantic"] is True
    assert body["thresholds"] == {"search": 0.5, "answer": 0.55}


def test_no_role_queries_neither_index_nor_layout(api: Api) -> None:
    calls = api.search_index.calls

    body = _ok(_map(api, "erin"))

    assert body["items"] == []
    assert api.search_index.calls == calls
    assert api.layout.calls == 0


def test_listed_repository_without_a_role_returns_404(api: Api) -> None:
    response = _map(api, "dave", repository_ids=[str(api.repositories["R1"].id)])

    assert response.status_code == 404


def test_listed_repositories_restrict_the_map(api: Api) -> None:
    _add_document(api, "R2", "Urlaubsantrag")

    body = _ok(_map(api, "admin", repository_ids=[str(api.repositories["R2"].id)]))

    assert [item["repository_name"] for item in body["items"]] == ["HR"]


def test_scope_lookup_failure_returns_503_and_queries_nothing(api: Api) -> None:
    calls = api.search_index.calls
    api.search_metadata.available = False

    response = _map(api, "carol")

    assert response.status_code == 503
    assert response.json()["code"] == "scope_unavailable"
    assert api.search_index.calls == calls


def test_unauthenticated_request_returns_401(api: Api) -> None:
    assert api.client.post("/map", json={}).status_code == 401


def test_documents_not_indexed_inactive_or_of_another_model_are_left_out(api: Api) -> None:
    _add_document(api, "R1", "noch in Arbeit", status=ProcessingStatus.PROCESSING)
    _add_document(api, "R1", "altes Modell", model="test/other-model")
    inactive = _add_document(api, "R1", "deaktiviert")
    with api.store.unit_of_work() as uow:
        assert uow.documents.deactivate(inactive.id)
        uow.commit()

    body = _ok(_map(api, "carol"))

    assert {item["document_id"] for item in body["items"]} == {str(api.documents["D1"].id)}


def test_map_is_capped_to_the_newest_documents_and_states_the_total(api: Api) -> None:
    newer = _add_document(api, "R1", "eins", "zwei", "drei", "vier")
    _add_document(api, "R1", "uralt", age=timedelta(days=30))

    body = _ok(_map(api, "carol"))

    items = body["items"]
    assert len(items) == MAP_MAX_PASSAGES
    assert body["total"] == len(D1_PAGES) + 4 + 1
    # Newest document first, in document order; then the next newest (D1, a day old).
    assert [item["document_id"] for item in items[:4]] == [str(newer.id)] * 4
    assert [item["page"] for item in items[:4]] == [1, 2, 3, 4]
    assert items[4]["document_id"] == str(api.documents["D1"].id)


def test_question_is_placed_with_its_most_similar_passages(api: Api) -> None:
    question = D1_PAGES[1]

    body = _ok(_map(api, "carol", question=question))

    placed = body["question"]
    vector = hash_vector(question)
    assert placed["text"] == question
    assert (placed["x"], placed["y"]) == pytest.approx((vector[0], vector[1]))
    nearest = placed["nearest"]
    assert len(nearest) == len(D1_PAGES)
    assert body["items"][nearest[0]["index"]]["page"] == 2
    assert nearest[0]["similarity"] == pytest.approx(1.0, abs=1e-3)
    similarities = [n["similarity"] for n in nearest]
    assert similarities == sorted(similarities, reverse=True)
    assert body["semantic"] is True


def test_question_that_cannot_be_embedded_returns_the_map_without_it(api: Api) -> None:
    api.embedder.available = False

    body = _ok(_map(api, "carol", question="Kündigungsfrist"))

    assert len(body["items"]) == len(D1_PAGES)
    assert body["question"] is None
    assert body["semantic"] is False


def test_question_without_passages_is_not_embedded(api: Api) -> None:
    body = _ok(_map(api, "dave", question="Kündigungsfrist"))

    assert body["items"] == []
    assert body["question"] is None
    assert api.embedder.queries == []


@pytest.mark.parametrize("question", ["", "x" * 501])
def test_question_length_is_validated(api: Api, question: str) -> None:
    assert _map(api, "carol", question=question).status_code == 422


def test_long_passage_is_shortened_to_an_excerpt(api: Api) -> None:
    _add_document(api, "R1", "Wort " * 200)

    body = _ok(_map(api, "carol"))

    excerpt = body["items"][0]["excerpt"]
    assert len(excerpt) == 240
    assert excerpt.endswith("…")
