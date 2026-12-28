"""US-13 generated answers against the compose stack (ADR-0010).

Uses the scenario of ``test_search.py`` (requirements.md §3.2 with unique names), whose documents
pass through the real pipeline. The answer model is the stack's answer model service: locally the
default model, in CI a small one (``.github/compose.ci.yaml``). The tests therefore check
permissions, sources and the "no answer" rule, not the wording of answers.

The permission tests (AC-13.3, AC-13.4) run for every role and are never skipped (AC-13.6).
AC-13.1 and AC-13.7 name questions of the NFR-3 evaluation set, which does not exist yet (Q-3);
until it does, they use the fixture documents and questions below, and the evaluation set must
later confirm both criteria with real questions and tune the answer threshold.

The tests that stop the embedding or the answer model service start it again before they return.
"""

import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx2
import pytest

from tests.integration.test_processing import compose
from tests.integration.test_search import (
    PARAPHRASE,
    World,
    _create_user,
    _set_role,
    build_world,
)

# Answering a question with the local model on CPU can take up to a minute (NFR-9).
ANSWER_TIMEOUT_SECONDS = 180
# Answered by D1's page 2 (the termination clause), in German; shares no exact term with it.
GERMAN_QUESTION = "Mit welcher Frist kann der Vertrag gekündigt werden?"
# No document of the corpus answers it.
UNANSWERABLE = "Photosynthesis in tropical rainforest canopies"
# Who may get which documents as sources (AC-8.1, AC-8.3 apply to answers).
MAY_USE = {
    "admin": {"d1", "r2_document"},
    "alice": {"d1"},
    "bob": {"d1"},
    "carol": {"d1"},
    "dave": {"r2_document"},
    "erin": set(),
}


@pytest.fixture(scope="module")
def world(client: httpx2.Client, admin: dict[str, str]) -> World:
    return build_world(client, admin)


def _ask(world: World, actor: str, question: str, **body: Any) -> httpx2.Response:
    return world.client.post(
        "/answers",
        json={"question": question, **body},
        headers=world.headers[actor],
        timeout=ANSWER_TIMEOUT_SECONDS,
    )


def _body(response: httpx2.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _sources(body: dict[str, Any]) -> set[str]:
    return {source["document_id"] for source in body["sources"]}


def _semantic(ask: Callable[[], httpx2.Response]) -> dict[str, Any]:
    """The response to a question that was embedded; retried like search's ``_semantic``,
    because the embedding service may be busy with the worker's batches."""
    for _ in range(5):
        body = _body(ask())
        if body["semantic"]:
            return body
        time.sleep(2)
    pytest.fail("the question was never embedded in time")


@pytest.mark.parametrize("question", [PARAPHRASE, GERMAN_QUESTION])
def test_ac_13_1_and_ac_13_2_carol_gets_an_answer_with_d1_and_its_page(
    world: World, question: str
) -> None:
    """Fixture questions; the NFR-3 evaluation set must confirm AC-13.1 later (Q-3)."""
    body = _semantic(lambda: _ask(world, "carol", question))

    assert body["answered"] is True, body
    assert body["answer"]
    assert body["sources"], body
    assert _sources(body) == {world.d1}
    # Page 2 holds the termination clause the question paraphrases.
    assert 2 in {source["page"] for source in body["sources"]}
    for number, source in enumerate(body["sources"], start=1):
        assert source["number"] == number
        assert source["document_name"] == "Rahmenvertrag.pdf"
        assert source["repository_id"] == world.r1
        assert source["repository_name"].startswith("Legal ")
        assert isinstance(source["cited"], bool)
    # AC-13.2: every source is a document carol finds by search.
    assert world.d1 in world.ids("carol", "Quartalsende")


@pytest.mark.parametrize("actor", sorted(MAY_USE))
def test_ac_13_3_every_role_gets_sources_only_from_documents_it_may_search(
    world: World, actor: str
) -> None:
    # The exact term is in D1 (R1) and in the R2 document; a Global Admin is restricted to this
    # run's repositories, as in search, because earlier runs left documents in the stack.
    restrict = {"repository_ids": [world.r1, world.r2]} if actor == "admin" else {}

    body = _body(_ask(world, actor, world.term, **restrict))

    expected = {getattr(world, key) for key in MAY_USE[actor]}
    assert _sources(body) == expected
    assert body["answered"] is bool(expected)


def test_ac_13_3_dave_gets_no_source_from_d1_for_carols_question(world: World) -> None:
    body = _semantic(lambda: _ask(world, "dave", PARAPHRASE))

    assert world.d1 not in _sources(body)


def test_ac_13_4_after_revocation_no_source_points_to_d1(
    world: World, client: httpx2.Client, admin: dict[str, str]
) -> None:
    username = f"grace-{uuid4().hex[:8]}"
    world.headers["grace"] = _create_user(client, admin, username)
    _set_role(client, world.headers["alice"], world.r1, username, "reader")
    assert world.d1 in _sources(_body(_ask(world, "grace", world.term)))

    response = client.delete(
        f"/repositories/{world.r1}/members/{username}", headers=world.headers["alice"]
    )
    assert response.status_code == 204, response.text

    body = _body(_ask(world, "grace", world.term))
    assert body["answered"] is False
    assert body["sources"] == []


def test_ac_13_5_erin_gets_no_answer(world: World) -> None:
    body = _body(_ask(world, "erin", world.term))

    assert body["answered"] is False
    assert body["answer"] is None
    assert body["sources"] == []
    assert "No answer is available" in body["message"]


def test_ac_13_7_an_unanswerable_question_gets_no_answer(world: World) -> None:
    """Fixture question; the NFR-3 evaluation set must confirm AC-13.7 later (Q-3)."""
    body = _semantic(lambda: _ask(world, "carol", UNANSWERABLE))

    assert body["answered"] is False
    assert body["answer"] is None
    assert body["sources"] == []


def test_without_the_embedding_service_answers_use_exact_terms_only(world: World) -> None:
    compose("stop", "embedding")
    try:
        exact = _ask(world, "carol", world.term)
        paraphrase = _ask(world, "carol", PARAPHRASE)
        dave = _ask(world, "dave", world.term)
    finally:
        compose("up", "--detach", "--wait", "embedding")

    body = _body(exact)
    assert body["semantic"] is False
    assert body["answered"] is True
    assert _sources(body) == {world.d1}
    # The term is on pages 1 and 3 only; page 2 is used only by meaning.
    assert {source["page"] for source in body["sources"]} <= {1, 3}
    assert _body(paraphrase)["answered"] is False
    assert _sources(_body(dave)) == {world.r2_document}


def test_without_the_answer_model_answers_return_503_and_search_still_works(
    world: World,
) -> None:
    compose("stop", "answer-model")
    try:
        answer = _ask(world, "carol", world.term)
        search = world.search("carol")
    finally:
        compose("up", "--detach", "--wait", "answer-model")

    assert answer.status_code == 503, answer.text
    assert answer.json()["code"] == "answer_model_unavailable"
    assert search.status_code == 200, search.text
    assert world.d1 in [hit["document_id"] for hit in search.json()["items"]]
