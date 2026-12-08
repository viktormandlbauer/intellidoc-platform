"""US-7 search and US-8 permission-safe search through the HTTP API (in-memory adapters).

The permission tests run for every role of requirements.md §3.2 (AC-8.4) and are never skipped.
The same criteria run against the compose stack in ``tests/integration/test_search.py``.
"""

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
from intellidoc_platform.domain.repositories import Role
from intellidoc_platform.domain.users import Principal
from tests.unit.conftest import D1_PAGES, Api

TERM = "2024-117"
# Who finds D1 (R1) in the base state: Global Admin without a role (AC-8.3), every role in R1,
# but not dave (R2 only, AC-8.1) or erin (no role).
FINDS_D1 = {"admin": True, "alice": True, "bob": True, "carol": True, "dave": False, "erin": False}


def _search(api: Api, username: str, query: str = TERM, **body: Any) -> httpx2.Response:
    return api.client.post("/search", json={"query": query, **body}, headers=api.headers(username))


def _ids(response: httpx2.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [hit["document_id"] for hit in response.json()["items"]]


def _add_document(
    api: Api,
    repository: str,
    *texts: str,
    status: ProcessingStatus = ProcessingStatus.INDEXED,
    name: str = "Anlage.pdf",
) -> Document:
    document = Document(
        id=uuid4(),
        repository_id=api.repositories[repository].id,
        uploader_id=api.users["bob"].id,
        name=name,
        size_bytes=100,
        sha256="cd" * 32,
        uploaded_at=api.clock.now(),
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
            text_search_config=TextSearchConfig.GERMAN,
            embedding=hash_vector(text),
            embedding_model=api.embedder.model,
        )
        for seq, text in enumerate(texts)
    ]
    with api.store.unit_of_work() as uow:
        uow.documents.add(document)
        uow.chunks.replace(document.id, chunks)
        uow.commit()
    return document


# --- US-7 -------------------------------------------------------------------------------------


def test_ac_7_1_exact_term_finds_d1_in_the_first_10_hits(api: Api) -> None:
    # Ten other documents that match the query only by words, not as the exact term.
    for _ in range(10):
        _add_document(api, "R1", "Vertrag 2024, Anlage 117.")

    ids = _ids(_search(api, "carol"))

    assert str(api.documents["D1"].id) in ids[:10]


def test_ac_7_2_placeholder_paraphrase_finds_d1_by_meaning(api: Api) -> None:
    """PLACEHOLDER for AC-7.2 until the NFR-3 evaluation set exists (open question Q-3).

    AC-7.2 takes its paraphrase from the evaluation set and needs the real embedding model.
    Until then this test checks only the mechanism with a stand-in: the test embedder maps the
    paraphrase to the vector of D1's page 2, so D1 must be found by the vector sub-query alone,
    without any shared word. The real check belongs to the evaluation script (NFR-3).
    """
    paraphrase = "How long in advance must one cancel?"
    api.embedder.aliases[paraphrase] = D1_PAGES[1]

    response = _search(api, "carol", paraphrase)

    assert str(api.documents["D1"].id) in _ids(response)[:10]
    assert response.json()["items"][0]["page"] == 2


def test_ac_7_3_hit_fields_and_order(api: Api) -> None:
    other = _add_document(api, "R1", "Verweis auf 2024-117.", name="Verweis.pdf")

    response = _search(api, "carol")

    assert response.status_code == 200
    body = response.json()
    # Both documents match equally well here; their order is decided by score, then ID.
    first = next(h for h in body["items"] if h["document_id"] == str(api.documents["D1"].id))
    assert first == {
        "document_id": str(api.documents["D1"].id),
        "document_name": "Rahmenvertrag.pdf",
        "repository_id": str(api.repositories["R1"].id),
        "repository_name": "Legal",
        "page": first["page"],
        "excerpt": first["excerpt"],
        "score": first["score"],
        "uploader": {"id": str(api.users["bob"].id), "username": "bob"},
        "uploaded_at": api.documents["D1"].uploaded_at.isoformat().replace("+00:00", "Z"),
        "template_name": None,
        "fields": [],
        "passage_id": first["passage_id"],
    }
    assert first["page"] in (1, 3)
    assert TERM in first["excerpt"]
    assert {hit["document_id"] for hit in body["items"]} == {
        str(api.documents["D1"].id),
        str(other.id),
    }
    scores = [hit["score"] for hit in body["items"]]
    assert scores == sorted(scores, reverse=True)
    assert body["total"] == 2
    assert body["offset"] == 0
    assert body["limit"] == 10
    assert body["semantic"] is True


def test_ac_7_4_restricting_to_r1_returns_only_hits_from_r1(api: Api) -> None:
    _add_document(api, "R2", "Personalakte mit Verweis auf 2024-117.")

    admin_all = _search(api, "admin")
    admin_r1 = _search(api, "admin", repository_ids=[str(api.repositories["R1"].id)])
    carol_r1 = _search(api, "carol", repository_ids=[str(api.repositories["R1"].id)])

    assert len(_ids(admin_all)) == 2
    for response in (admin_r1, carol_r1):
        assert _ids(response) == [str(api.documents["D1"].id)]
        assert {hit["repository_id"] for hit in response.json()["items"]} == {
            str(api.repositories["R1"].id)
        }
        assert response.json()["total"] == 1


@pytest.mark.parametrize(
    "status", [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING, ProcessingStatus.FAILED]
)
def test_ac_7_5_documents_not_indexed_are_not_among_the_hits(
    api: Api, status: ProcessingStatus
) -> None:
    other = _add_document(api, "R1", "Nachtrag zum Rahmenvertrag 2024-117.", status=status)

    ids = _ids(_search(api, "carol"))

    assert str(other.id) not in ids
    assert ids == [str(api.documents["D1"].id)]


def test_ac_7_6_d1_appears_exactly_once(api: Api) -> None:
    ids = _ids(_search(api, "carol"))

    assert ids.count(str(api.documents["D1"].id)) == 1


def test_pagination_defaults_to_10_and_counts_all_hits(api: Api) -> None:
    for _ in range(12):
        _add_document(api, "R1", "Verweis auf 2024-117.")

    first = _search(api, "carol").json()
    second = _search(api, "carol", offset=10).json()

    assert len(first["items"]) == 10
    assert len(second["items"]) == 3
    assert first["total"] == second["total"] == 13
    assert {h["document_id"] for h in first["items"]}.isdisjoint(
        h["document_id"] for h in second["items"]
    )


# --- US-8 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("username", sorted(FINDS_D1))
def test_ac_8_4_every_role_finds_exactly_the_documents_it_may_search(
    api: Api, username: str
) -> None:
    # AC-7.1, AC-7.4, AC-8.1 and AC-8.3 for every role; the count includes only permitted hits.
    r2_document = _add_document(api, "R2", "Personalakte mit Verweis auf 2024-117.")
    expected = set()
    if FINDS_D1[username]:
        expected.add(str(api.documents["D1"].id))
    if username in ("admin", "dave"):
        expected.add(str(r2_document.id))

    response = _search(api, username)

    assert set(_ids(response)) == expected
    assert response.json()["total"] == len(expected)


@pytest.mark.parametrize("username", sorted(FINDS_D1))
def test_ac_8_4_every_role_can_restrict_only_to_repositories_it_may_search(
    api: Api, username: str
) -> None:
    response = _search(api, username, repository_ids=[str(api.repositories["R1"].id)])

    if FINDS_D1[username]:
        assert _ids(response) == [str(api.documents["D1"].id)]
    else:
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"


def test_ac_8_1_dave_does_not_find_d1_and_the_count_excludes_it(api: Api) -> None:
    _add_document(api, "R2", "Personalakte mit Verweis auf 2024-117.")

    response = _search(api, "dave")

    assert str(api.documents["D1"].id) not in _ids(response)
    assert response.json()["total"] == 1
    assert "Rahmenvertrag" not in response.text


def test_ac_8_1_dave_does_not_find_d1_by_meaning_either(api: Api) -> None:
    paraphrase = "How long in advance must one cancel?"
    api.embedder.aliases[paraphrase] = D1_PAGES[1]

    response = _search(api, "dave", paraphrase)

    assert _ids(response) == []
    assert response.json()["total"] == 0


def test_ac_8_2_revoking_a_role_takes_effect_with_the_next_search(api: Api) -> None:
    d1 = str(api.documents["D1"].id)
    carol = api.headers("carol")
    assert d1 in _ids(api.client.post("/search", json={"query": TERM}, headers=carol))

    response = api.client.delete(
        f"/repositories/{api.repositories['R1'].id}/members/carol",
        headers=api.headers("alice"),
    )
    assert response.status_code == 204, response.text

    again = api.client.post("/search", json={"query": TERM}, headers=carol)
    assert _ids(again) == []
    assert again.json()["total"] == 0


def test_granting_a_role_takes_effect_with_the_next_search(api: Api) -> None:
    erin = api.headers("erin")
    assert _ids(api.client.post("/search", json={"query": TERM}, headers=erin)) == []

    with api.store.unit_of_work() as uow:
        uow.memberships.set_role(api.repositories["R1"].id, api.users["erin"].id, Role.READER)
        uow.commit()

    assert _ids(api.client.post("/search", json={"query": TERM}, headers=erin)) == [
        str(api.documents["D1"].id)
    ]


def test_ac_8_3_admin_finds_d1_without_a_role_in_r1(api: Api) -> None:
    assert str(api.documents["D1"].id) in _ids(_search(api, "admin"))


def test_deactivated_document_is_not_found(api: Api) -> None:
    response = api.client.post(
        f"/documents/{api.documents['D1'].id}/deactivate", headers=api.headers("alice")
    )
    assert response.status_code == 204

    assert _ids(_search(api, "carol")) == []


def test_empty_scope_returns_no_hits_without_querying_the_index(api: Api) -> None:
    response = _search(api, "erin")

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "offset": 0,
        "limit": 10,
        "semantic": True,
        "facets": {"repositories": [], "uploaders": [], "fields": []},
    }
    assert api.search_index.calls == 0
    assert api.embedder.queries == []


def test_scope_lookup_failure_returns_503_and_queries_nothing(api: Api) -> None:
    headers = api.headers("carol")
    api.search_metadata.available = False

    response = api.client.post("/search", json={"query": TERM}, headers=headers)

    assert response.status_code == 503
    assert response.json()["code"] == "scope_unavailable"
    assert api.search_index.calls == 0
    assert api.embedder.queries == []


def test_unknown_requested_repository_returns_404(api: Api) -> None:
    response = _search(api, "admin", repository_ids=[str(uuid4())])

    assert response.status_code == 404


def test_requested_repository_must_be_accessible_even_with_others(api: Api) -> None:
    response = _search(
        api,
        "carol",
        repository_ids=[str(api.repositories["R1"].id), str(api.repositories["R2"].id)],
    )

    assert response.status_code == 404


# --- Embedding fallback (ADR-0009) -----------------------------------------------------------


def test_without_the_embedding_service_search_is_lexical_and_marked(api: Api) -> None:
    api.embedder.available = False

    carol = _search(api, "carol")
    dave = _search(api, "dave")

    assert _ids(carol) == [str(api.documents["D1"].id)]
    assert carol.json()["semantic"] is False
    assert _ids(dave) == []
    assert dave.json()["semantic"] is False


def test_paraphrase_is_not_found_without_the_embedding_service(api: Api) -> None:
    paraphrase = "How long in advance must one cancel?"
    api.embedder.aliases[paraphrase] = D1_PAGES[1]
    api.embedder.available = False

    response = _search(api, "carol", paraphrase)

    assert _ids(response) == []
    assert response.json()["semantic"] is False


def test_unreachable_index_returns_503(api: Api) -> None:
    api.search_index.available = False

    assert _search(api, "carol").status_code == 503


# --- Boolean filter ---------------------------------------------------------------------------


def _term(text: str) -> dict[str, Any]:
    return {"type": "term", "text": text}


def _filter(api: Api, username: str, search_filter: dict[str, Any], **body: Any) -> httpx2.Response:
    return api.client.post(
        "/search", json={"filter": search_filter, **body}, headers=api.headers(username)
    )


def test_ac_7_7_filter_alone_finds_documents_with_and_or_not(api: Api) -> None:
    invoice = _add_document(api, "R1", "Rechnung 2024-117 für Ersatzteile.", name="Rechnung.pdf")
    _add_document(api, "R1", "Rechnung 2024-117, Entwurf.", name="Entwurf.pdf")
    _add_document(api, "R1", "Mahnung 2024-117.", name="Mahnung.pdf")
    search_filter = {
        "type": "and",
        "operands": [
            {"type": "or", "operands": [_term("Rechnung"), _term("Rahmenvertrag")]},
            _term(TERM),
            {"type": "not", "operand": _term("Entwurf")},
        ],
    }

    response = _filter(api, "carol", search_filter)

    assert set(_ids(response)) == {str(api.documents["D1"].id), str(invoice.id)}
    body = response.json()
    assert body["total"] == 2
    assert body["semantic"] is False
    assert all(TERM in hit["excerpt"] for hit in body["items"])


def test_filter_narrows_a_query(api: Api) -> None:
    _add_document(api, "R1", "Verweis auf 2024-117.")

    response = _search(api, "carol", filter={"type": "not", "operand": _term("Verweis")})

    assert _ids(response) == [str(api.documents["D1"].id)]
    assert response.json()["semantic"] is True


def test_boolean_filter_and_metadata_filters_combine(api: Api) -> None:
    """REQ-SRCH-6 and REQ-SRCH-7: a hit satisfies both, also without a query."""
    invoice = _add_document(api, "R1", "Rechnung 2024-117.", name="Rechnung.pdf")

    response = _filter(api, "carol", _term(TERM), filters={"name": "rechnung"})

    # D1 also contains the term, but its name does not match.
    assert _ids(response) == [str(invoice.id)]
    assert response.json()["total"] == 1


@pytest.mark.parametrize("actor", sorted(FINDS_D1))
def test_ac_8_4_filter_finds_only_documents_the_role_may_search(api: Api, actor: str) -> None:
    ids = _ids(_filter(api, actor, _term(TERM)))

    assert (str(api.documents["D1"].id) in ids) is FINDS_D1[actor]


@pytest.mark.parametrize(
    "search_filter",
    [
        {"type": "not", "operand": _term(TERM)},
        {"type": "and", "operands": []},
        {"type": "xor", "operands": [_term(TERM)]},
        {"type": "term", "text": ""},
        {"type": "term", "text": "   "},
        {"type": "term", "text": TERM, "extra": 1},
        {"type": "or", "operands": [_term(str(n)) for n in range(21)]},
        {
            "type": "and",
            "operands": [
                {"type": "or", "operands": [_term(f"{group}-{n}") for n in range(11)]}
                for group in ("a", "b")
            ],
        },
        {
            "type": "not",
            "operand": {
                "type": "not",
                "operand": {
                    "type": "not",
                    "operand": {
                        "type": "not",
                        "operand": {
                            "type": "not",
                            "operand": {"type": "not", "operand": _term(TERM)},
                        },
                    },
                },
            },
        },
        "2024-117",
    ],
)
def test_invalid_filters_return_422(api: Api, search_filter: Any) -> None:
    response = _filter(api, "carol", search_filter)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "validation_error"
    assert api.search_index.calls == 0


# --- Validation -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"query": ""},
        {"query": "   "},
        {"query": "x" * 501},
        {},
        {"query": TERM, "limit": 0},
        {"query": TERM, "limit": 101},
        {"query": TERM, "offset": -1},
        {"query": TERM, "repository_ids": ["not-a-uuid"]},
        {"query": TERM, "unknown": 1},
    ],
)
def test_invalid_requests_return_422(api: Api, body: dict[str, Any]) -> None:
    response = api.client.post("/search", json=body, headers=api.headers("carol"))

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert api.search_index.calls == 0


def test_query_of_500_characters_is_accepted(api: Api) -> None:
    assert _search(api, "carol", "x" * 500).status_code == 200


def test_search_requires_authentication(api: Api) -> None:
    response = api.client.post("/search", json={"query": TERM})

    assert response.status_code == 401


# --- Passages for answers (ADR-0010) ---------------------------------------------------------


def test_passages_use_the_same_scope_and_are_not_collapsed(api: Api) -> None:
    services = api.client.app.state.services  # type: ignore[attr-defined]  # Starlette app
    carol = _principal(api, "carol")
    dave = _principal(api, "dave")

    result = services.search.passages(carol, TERM, limit=10)
    pages = sorted(p.page for p in result.passages)

    assert pages == [1, 3]
    assert all(p.exact_match for p in result.passages)
    assert all(p.similarity is not None for p in result.passages)
    assert result.semantic is True
    assert services.search.passages(dave, TERM, limit=10).passages == []


def test_passages_with_empty_scope_query_nothing(api: Api) -> None:
    services = api.client.app.state.services  # type: ignore[attr-defined]  # Starlette app

    result = services.search.passages(_principal(api, "erin"), TERM, limit=10)

    assert result.passages == []
    assert api.search_index.calls == 0


def _principal(api: Api, username: str) -> Principal:
    return Principal.from_user(api.users[username])
