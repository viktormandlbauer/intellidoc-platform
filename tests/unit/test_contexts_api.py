"""US-18 saved contexts and questions about them through the HTTP API (in-memory adapters).

A context is private to its owner, never grants access, and answers only from its documents the
owner may search now (REQ-CTX-1..4, ADR-0017).
"""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest

from intellidoc_platform.adapters.outbound.memory.processing import hash_vector
from intellidoc_platform.domain.contexts import CONTEXT_MAX_DOCUMENTS
from intellidoc_platform.domain.documents import (
    Chunk,
    Document,
    ProcessingStatus,
    TextSearchConfig,
)
from intellidoc_platform.domain.repositories import Role
from tests.unit.conftest import D1_PAGES, Api

# Answered by D1 page 2; the hashing embedder maps it to that page (see test_answers_api.py).
QUESTION = "Wie lang ist die Kündigungsfrist?"


def _add_document(
    api: Api, repository: str, text: str, *, name: str, vector_of: str | None = None
) -> Document:
    document = Document(
        id=uuid4(),
        repository_id=api.repositories[repository].id,
        uploader_id=api.users["bob"].id,
        name=name,
        size_bytes=100,
        sha256="cd" * 32,
        uploaded_at=api.clock.now(),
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


def _create(
    api: Api, username: str, name: str = "Verträge", documents: list[UUID] | None = None
) -> httpx2.Response:
    body: dict[str, Any] = {"name": name}
    if documents is not None:
        body["document_ids"] = [str(d) for d in documents]
    return api.client.post("/contexts", json=body, headers=api.headers(username))


def _context(api: Api, username: str, documents: list[UUID] | None = None) -> str:
    response = _create(api, username, documents=documents)
    assert response.status_code == 201, response.text
    context_id: str = response.json()["id"]
    return context_id


def _ask(api: Api, username: str, context_id: str, question: str = QUESTION) -> httpx2.Response:
    return api.client.post(
        f"/contexts/{context_id}/answers",
        json={"question": question},
        headers=api.headers(username),
    )


def _document_ids(response: httpx2.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [d["id"] for d in response.json()["documents"]]


@pytest.fixture
def d1(api: Api) -> UUID:
    return api.documents["D1"].id


# --- REQ-CTX-1: own contexts ------------------------------------------------------------------


def test_create_and_read_a_context_with_documents(api: Api, d1: UUID) -> None:
    response = _create(api, "carol", "  Verträge  ", [d1, d1])

    assert response.status_code == 201
    body = response.json()
    assert response.headers["Location"].endswith(f"/contexts/{body['id']}")
    assert body["name"] == "Verträge"
    assert body["unavailable_count"] == 0
    assert body["documents"] == [
        {
            "id": str(d1),
            "name": "Rahmenvertrag.pdf",
            "repository_id": str(api.repositories["R1"].id),
            "repository_name": "Legal",
            "uploader": {"id": str(api.users["bob"].id), "username": "bob"},
            "uploaded_at": api.documents["D1"].uploaded_at.isoformat().replace("+00:00", "Z"),
            "status": "indexed",
            "added_at": api.clock.now().isoformat().replace("+00:00", "Z"),
        }
    ]
    read = api.client.get(f"/contexts/{body['id']}", headers=api.headers("carol"))
    assert read.json() == body


def test_documents_from_several_repositories_can_be_combined(api: Api, d1: UUID) -> None:
    r2 = _add_document(api, "R2", "Personal.", name="Personal.pdf")

    context_id = _context(api, "admin", [d1, r2.id])

    response = api.client.get(f"/contexts/{context_id}", headers=api.headers("admin"))
    # Added in one request, so at the same time: no order between them.
    assert sorted(_document_ids(response)) == sorted([str(d1), str(r2.id)])


@pytest.mark.parametrize("other", ["alice", "dave", "admin"])
def test_a_context_exists_only_for_its_owner(api: Api, d1: UUID, other: str) -> None:
    context_id = _context(api, "carol", [d1])
    path = f"/contexts/{context_id}"
    headers = api.headers(other)

    responses = [
        api.client.get(path, headers=headers),
        api.client.patch(path, json={"name": "x"}, headers=headers),
        api.client.put(f"{path}/documents/{d1}", headers=headers),
        api.client.delete(f"{path}/documents/{d1}", headers=headers),
        _ask(api, other, context_id),
        api.client.delete(path, headers=headers),
    ]

    assert [r.status_code for r in responses] == [404] * 6
    assert all(r.json()["code"] == "not_found" for r in responses)
    assert api.client.get("/contexts", headers=headers).json()["total"] == 0
    assert api.answer_model.prompts == []


def test_list_shows_own_contexts_most_recently_changed_first(api: Api, d1: UUID) -> None:
    first = _context(api, "carol")
    api.clock.advance(timedelta(minutes=1))
    second = _context(api, "carol")
    api.clock.advance(timedelta(minutes=1))
    api.client.put(f"/contexts/{first}/documents/{d1}", headers=api.headers("carol"))
    _context(api, "bob")

    body = api.client.get("/contexts", headers=api.headers("carol")).json()

    assert [c["id"] for c in body["items"]] == [first, second]
    assert [c["document_count"] for c in body["items"]] == [1, 0]
    assert body["total"] == 2


def test_rename_and_delete(api: Api, d1: UUID) -> None:
    context_id = _context(api, "carol", [d1])
    headers = api.headers("carol")

    renamed = api.client.patch(f"/contexts/{context_id}", json={"name": "Neu"}, headers=headers)
    deleted = api.client.delete(f"/contexts/{context_id}", headers=headers)

    assert renamed.json()["name"] == "Neu"
    assert deleted.status_code == 204
    assert api.client.get(f"/contexts/{context_id}", headers=headers).status_code == 404
    assert api.store.context_documents == {}
    assert d1 in api.store.documents


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_context_names_have_1_to_100_characters(api: Api, name: str) -> None:
    assert _create(api, "carol", name).status_code == 422


# --- REQ-CTX-2: selecting documents -----------------------------------------------------------


def test_add_is_idempotent_and_remove_ignores_unselected(api: Api, d1: UUID) -> None:
    context_id = _context(api, "carol")
    headers = api.headers("carol")
    path = f"/contexts/{context_id}/documents/{d1}"

    assert _document_ids(api.client.put(path, headers=headers)) == [str(d1)]
    assert _document_ids(api.client.put(path, headers=headers)) == [str(d1)]
    assert _document_ids(api.client.delete(path, headers=headers)) == []
    assert _document_ids(api.client.delete(path, headers=headers)) == []


@pytest.mark.parametrize("username", ["dave", "erin"])
def test_documents_the_owner_cannot_read_are_not_added(api: Api, d1: UUID, username: str) -> None:
    created = _create(api, username, documents=[d1])
    context_id = _context(api, username)
    added = api.client.put(f"/contexts/{context_id}/documents/{d1}", headers=api.headers(username))

    assert created.status_code == 404
    assert added.status_code == 404
    assert added.json()["message"] == "The document does not exist."
    assert len(api.store.contexts) == 1  # only the empty one


def test_inactive_or_unknown_documents_are_not_added(api: Api, d1: UUID) -> None:
    context_id = _context(api, "carol")
    api.client.post(f"/documents/{d1}/deactivate", headers=api.headers("bob"))

    for document_id in (d1, uuid4()):
        response = api.client.put(
            f"/contexts/{context_id}/documents/{document_id}", headers=api.headers("carol")
        )
        assert response.status_code == 404


def test_a_context_holds_at_most_100_documents(api: Api, d1: UUID) -> None:
    documents = [
        _add_document(api, "R1", f"Text {n}.", name=f"{n}.pdf").id
        for n in range(CONTEXT_MAX_DOCUMENTS)
    ]
    context_id = _context(api, "carol", documents)

    response = api.client.put(
        f"/contexts/{context_id}/documents/{d1}", headers=api.headers("carol")
    )

    assert response.status_code == 409
    assert response.json()["code"] == "context_full"
    assert _create(api, "carol", documents=[*documents, d1]).status_code == 422


# --- REQ-CTX-3: access is decided on every request --------------------------------------------


def test_revoked_access_hides_documents_until_it_is_restored(api: Api, d1: UUID) -> None:
    context_id = _context(api, "carol", [d1])
    path = f"/contexts/{context_id}"
    r1, carol = api.repositories["R1"].id, api.users["carol"].id

    with api.store.unit_of_work() as uow:
        uow.memberships.remove(r1, carol)
        uow.commit()
    revoked = api.client.get(path, headers=api.headers("carol")).json()

    with api.store.unit_of_work() as uow:
        uow.memberships.set_role(r1, carol, Role.READER)
        uow.commit()
    restored = api.client.get(path, headers=api.headers("carol")).json()

    assert revoked["documents"] == []
    assert revoked["unavailable_count"] == 1
    assert [d["id"] for d in restored["documents"]] == [str(d1)]
    assert restored["unavailable_count"] == 0


def test_deactivated_documents_are_counted_as_unavailable(api: Api, d1: UUID) -> None:
    context_id = _context(api, "carol", [d1])
    api.client.post(f"/documents/{d1}/deactivate", headers=api.headers("bob"))

    body = api.client.get(f"/contexts/{context_id}", headers=api.headers("carol")).json()

    assert body["documents"] == []
    assert body["unavailable_count"] == 1


# --- REQ-CTX-4: questions about a context -----------------------------------------------------


def test_answers_come_only_from_the_context(api: Api, d1: UUID) -> None:
    api.embedder.aliases[QUESTION] = D1_PAGES[1]
    other = _add_document(
        api, "R1", "Die Frist beträgt sechs Wochen.", name="Andere.pdf", vector_of=D1_PAGES[1]
    )
    only_other = _context(api, "carol", [other.id])
    only_d1 = _context(api, "carol", [d1])

    other_answer = _ask(api, "carol", only_other).json()
    d1_answer = _ask(api, "carol", only_d1).json()

    assert other_answer["answered"] is True
    assert {s["document_id"] for s in other_answer["sources"]} == {str(other.id)}
    assert {s["document_id"] for s in d1_answer["sources"]} == {str(d1)}
    assert {p.document_id for p in api.answer_model.prompts[0].passages} == {other.id}


def test_an_empty_context_has_no_answer_and_calls_no_model(api: Api) -> None:
    context_id = _context(api, "carol")

    body = _ask(api, "carol", context_id).json()

    assert body["answered"] is False
    assert body["sources"] == []
    assert api.answer_model.prompts == []
    assert api.search_index.calls == 0


def test_after_revocation_no_passage_of_the_context_is_used(api: Api, d1: UUID) -> None:
    api.embedder.aliases[QUESTION] = D1_PAGES[1]
    context_id = _context(api, "carol", [d1])
    assert _ask(api, "carol", context_id).json()["answered"] is True

    with api.store.unit_of_work() as uow:
        uow.memberships.remove(api.repositories["R1"].id, api.users["carol"].id)
        uow.commit()
    body = _ask(api, "carol", context_id).json()

    assert body["answered"] is False
    assert len(api.answer_model.prompts) == 1


def test_question_length_is_validated(api: Api) -> None:
    context_id = _context(api, "carol")

    assert _ask(api, "carol", context_id, "").status_code == 422
    assert _ask(api, "carol", context_id, "x" * 501).status_code == 422
