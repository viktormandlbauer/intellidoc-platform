"""US-7 and US-8 against the compose stack, for every role (AC-8.4, ADR-0005, ADR-0009).

The scenario of requirements.md §3.2 is created once per module with unique names, because the
stack's database outlives a test run. Its exact term is unique too ("2024-" and six digits), so
documents of earlier runs, which the Global Admin can also search, do not crowd it out. The
documents pass through the real pipeline (Docling, bge-m3) before the tests search them.

The permission tests run for every role and are never skipped. The embedding fallback test stops
the embedding service and starts it again before it returns.
"""

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx2
import pytest

from tests.integration.conftest import bearer, login
from tests.integration.test_processing import PROCESSING_WAIT_SECONDS, compose, wait_for
from tests.pdfs import text_pdf_bytes

PASSWORD = "integration-password-1"
ROLES = {"alice": "repo_admin", "bob": "contributor", "carol": "reader"}
# German, transliterated to ASCII for the test PDF's font. Page 2 answers the paraphrase.
TERMINATION = (
    "Der Vertrag kann mit einer Frist von drei Monaten zum Quartalsende gekuendigt werden."
)
# English, sharing no word with D1: found only by meaning, across languages (REQ-SRCH-5).
PARAPHRASE = "How many months in advance can the agreement be cancelled?"


@dataclass
class World:
    """The actors, repositories and documents of requirements.md §3.2 with unique names."""

    client: httpx2.Client
    headers: dict[str, dict[str, str]]
    usernames: dict[str, str]
    r1: str
    r2: str
    term: str
    d1: str
    r2_document: str

    def search(self, actor: str, query: str | None = None, **body: Any) -> httpx2.Response:
        return self.client.post(
            "/search",
            json={"query": self.term if query is None else query, **body},
            headers=self.headers[actor],
        )

    def ids(self, actor: str, query: str | None = None, **body: Any) -> list[str]:
        response = self.search(actor, query, **body)
        assert response.status_code == 200, response.text
        return [hit["document_id"] for hit in response.json()["items"]]

    def upload(self, actor: str, repository: str, pages: list[list[str]], name: str) -> str:
        response = self.client.post(
            f"/repositories/{repository}/documents",
            files={"file": (name, text_pdf_bytes(pages), "application/pdf")},
            headers=self.headers[actor],
        )
        assert response.status_code == 201, response.text
        document_id: str = response.json()["id"]
        return document_id

    def wait_until_indexed(self, *document_ids: str) -> None:
        def status(document_id: str) -> str:
            response = self.client.get(f"/documents/{document_id}", headers=self.headers["admin"])
            value: str = response.json()["status"]
            assert value != "failed", f"document {document_id} failed to process"
            return value

        wait_for(
            lambda: all(status(d) == "indexed" for d in document_ids),
            PROCESSING_WAIT_SECONDS,
            "the search test documents to be indexed",
        )


def _create_user(client: httpx2.Client, admin: dict[str, str], username: str) -> dict[str, str]:
    response = client.post(
        "/users", json={"username": username, "password": PASSWORD}, headers=admin
    )
    assert response.status_code == 201, response.text
    return bearer(login(client, username, PASSWORD))


def _set_role(
    client: httpx2.Client, actor: dict[str, str], repository: str, username: str, role: str
) -> None:
    response = client.put(
        f"/repositories/{repository}/members/{username}", json={"role": role}, headers=actor
    )
    assert response.status_code in (200, 201), response.text


@pytest.fixture(scope="module")
def world(client: httpx2.Client, admin: dict[str, str]) -> World:
    return build_world(client, admin)


def build_world(client: httpx2.Client, admin: dict[str, str]) -> World:
    """Users, repositories and indexed documents of requirements.md §3.2 with unique names; also
    the scenario of the answer tests."""
    suffix = uuid4().hex[:8]
    term = f"2024-{secrets.randbelow(900000) + 100000}"
    usernames = {name: f"{name}-{suffix}" for name in ["alice", "bob", "carol", "dave", "erin"]}
    headers = {"admin": admin} | {
        name: _create_user(client, admin, username) for name, username in usernames.items()
    }
    repositories = {}
    for key, name in [("r1", f"Legal {suffix}"), ("r2", f"HR {suffix}")]:
        response = client.post("/repositories", json={"name": name}, headers=admin)
        assert response.status_code == 201, response.text
        repositories[key] = response.json()["id"]
    for name, role in ROLES.items():
        _set_role(client, admin, repositories["r1"], usernames[name], role)
    _set_role(client, admin, repositories["r2"], usernames["dave"], "reader")
    world = World(client, headers, usernames, **repositories, term=term, d1="", r2_document="")
    # D1: the term on pages 1 and 3 (AC-7.6), the termination clause on page 2.
    world.d1 = world.upload(
        "bob",
        world.r1,
        [
            [
                f"Rahmenvertrag {term}",
                "Dieser Vertrag regelt die Lieferung von Ersatzteilen zwischen den Parteien.",
            ],
            ["Kuendigung", TERMINATION],
            [f"Anlage zum Rahmenvertrag {term}", "Preisliste fuer Ersatzteile."],
        ],
        "Rahmenvertrag.pdf",
    )
    world.r2_document = world.upload(
        "admin",
        world.r2,
        [[f"Personalakte mit Verweis auf {term}", "Urlaubsanspruch und Arbeitszeiten."]],
        "Personalakte.pdf",
    )
    world.wait_until_indexed(world.d1, world.r2_document)
    return world


# Who finds which document with the exact term (AC-7.1, AC-8.1, AC-8.3).
EXPECTED = {
    "admin": {"d1", "r2_document"},
    "alice": {"d1"},
    "bob": {"d1"},
    "carol": {"d1"},
    "dave": {"r2_document"},
    "erin": set(),
}


@pytest.mark.parametrize("actor", sorted(EXPECTED))
def test_ac_8_4_every_role_finds_exactly_the_documents_it_may_search(
    world: World, actor: str
) -> None:
    # A Global Admin searches every active repository of the long-lived stack database, where
    # documents of earlier runs can match the term by trigrams or meaning; restricting the
    # admin to this run's repositories keeps the expected hits and count exact.
    restrict = {"repository_ids": [world.r1, world.r2]} if actor == "admin" else {}

    response = world.search(actor, **restrict)

    assert response.status_code == 200, response.text
    body = response.json()
    expected = {getattr(world, key) for key in EXPECTED[actor]}
    assert {hit["document_id"] for hit in body["items"]} == expected
    assert body["total"] == len(expected)


@pytest.mark.parametrize("actor", sorted(EXPECTED))
def test_ac_8_4_every_role_restricted_to_r1(world: World, actor: str) -> None:
    # AC-7.4 for the roles in R1 and the Global Admin; 404 for the others (REQ-ACL-3).
    response = world.search(actor, repository_ids=[world.r1])

    if "d1" in EXPECTED[actor]:
        assert response.status_code == 200, response.text
        assert [hit["document_id"] for hit in response.json()["items"]] == [world.d1]
        assert {hit["repository_id"] for hit in response.json()["items"]} == {world.r1}
    else:
        assert response.status_code == 404, response.text


def test_ac_7_1_and_ac_7_3_carol_finds_d1_with_page_and_excerpt(world: World) -> None:
    response = world.search("carol")

    assert response.status_code == 200, response.text
    body = response.json()
    hit = body["items"][0]
    assert hit["document_id"] == world.d1
    assert hit["document_name"] == "Rahmenvertrag.pdf"
    assert hit["repository_id"] == world.r1
    assert hit["repository_name"].startswith("Legal ")
    assert hit["page"] in (1, 3)
    assert world.term in hit["excerpt"]
    assert body["semantic"] is True


def test_ac_8_3_admin_finds_d1_without_a_role_in_r1(world: World) -> None:
    assert world.d1 in world.ids("admin")[:10]


def test_ac_7_6_d1_appears_exactly_once(world: World) -> None:
    assert world.ids("admin").count(world.d1) == 1


def test_search_finds_d1_by_meaning_across_languages(world: World) -> None:
    """Semantic part of REQ-SRCH-2 and REQ-SRCH-5 with the real model (not AC-7.2, whose
    paraphrase comes from the NFR-3 evaluation set)."""
    # Without a template the text vectors are available only for passage retrieval.
    assert _semantic(lambda: world.search("carol", PARAPHRASE))["items"] == []
    template = world.client.post(
        f"/repositories/{world.r1}/templates",
        json={"name": "Contract", "fields": [{"key": "topic", "label": "Topic", "type": "text"}]},
        headers=world.headers["alice"],
    )
    assert template.status_code == 201, template.text
    path = f"/documents/{world.d1}/extraction"
    assigned = world.client.put(
        f"{path}/template",
        json={"template_id": template.json()["id"]},
        headers=world.headers["bob"],
    )
    assert assigned.status_code == 200, assigned.text
    corrected = world.client.put(
        f"{path}/values/topic", json={"value": TERMINATION}, headers=world.headers["bob"]
    )
    assert corrected.status_code == 200, corrected.text
    body = _semantic(lambda: world.search("carol", PARAPHRASE))

    ids = [hit["document_id"] for hit in body["items"]]
    assert world.d1 in ids[:10]
    hit = body["items"][ids.index(world.d1)]
    assert hit["passage_id"] is None
    assert TERMINATION in hit["excerpt"]
    # dave finds nothing from R1 by meaning either (AC-8.1).
    assert world.d1 not in world.ids("dave", PARAPHRASE)


def test_unrelated_query_returns_no_hits(world: World) -> None:
    # The minimum similarity drops vector candidates that match nothing (ADR-0009).
    body = _semantic(
        lambda: world.search("carol", "Photosynthesis in tropical rainforest canopies")
    )

    assert body["items"] == []
    assert body["total"] == 0


def test_ac_8_2_revoking_a_role_takes_effect_with_the_next_search(
    world: World, client: httpx2.Client, admin: dict[str, str]
) -> None:
    username = f"frank-{uuid4().hex[:8]}"
    world.headers["frank"] = _create_user(client, admin, username)
    _set_role(client, world.headers["alice"], world.r1, username, "reader")
    assert world.d1 in world.ids("frank")

    response = client.delete(
        f"/repositories/{world.r1}/members/{username}", headers=world.headers["alice"]
    )
    assert response.status_code == 204, response.text

    response = world.search("frank")
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
    assert response.json()["total"] == 0


def test_ac_7_5_and_ac_9_1_only_indexed_active_documents_are_found(world: World) -> None:
    document_id = world.upload(
        "bob", world.r1, [[f"Nachtrag zum Rahmenvertrag {world.term}"]], "Nachtrag.pdf"
    )
    # Pending right after the upload: processing takes the worker at least seconds (AC-7.5).
    assert document_id not in world.ids("carol")

    world.wait_until_indexed(document_id)
    assert document_id in world.ids("carol")

    response = world.client.post(
        f"/documents/{document_id}/deactivate", headers=world.headers["bob"]
    )
    assert response.status_code == 204, response.text
    assert document_id not in world.ids("carol")


def test_without_the_embedding_service_search_is_lexical_and_permission_safe(
    world: World,
) -> None:
    """ADR-0009 confirmation: with the embedding service stopped, the exact term still finds D1,
    the response is marked ``semantic: false``, and dave still gets no hit from R1."""
    compose("stop", "embedding")
    try:
        carol = world.search("carol")
        dave = world.search("dave")
    finally:
        compose("up", "--detach", "--wait", "embedding")

    assert carol.status_code == 200, carol.text
    assert [hit["document_id"] for hit in carol.json()["items"]] == [world.d1]
    assert carol.json()["semantic"] is False
    assert dave.status_code == 200, dave.text
    assert world.d1 not in [hit["document_id"] for hit in dave.json()["items"]]
    assert dave.json()["semantic"] is False


def _semantic(search: Callable[[], httpx2.Response]) -> dict[str, Any]:
    """The response of a search that used the query vector.

    The embedding service may be busy with the worker's batches and miss the short query
    timeout; then the API answers lexically with ``semantic: false``, so retry a few times.
    """
    for _ in range(5):
        response = search()
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        if body["semantic"]:
            return body
        time.sleep(2)
    pytest.fail("the query was never embedded in time")
