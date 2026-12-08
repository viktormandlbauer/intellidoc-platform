"""Streamed answers, follow-up questions and single passages in contexts against the compose stack.

REQ-ANS-6, REQ-ANS-7 (ADR-0020) and REQ-CTX-5 (ADR-0017, rule 9). Uses the scenario of
``test_search.py``; the answer model is the stack's answer model service, so the tests check the
stream's shape, sources and permissions, not the wording of answers or of rewritten questions.
"""

import json
from typing import Any
from uuid import uuid4

import httpx2
import pytest

from tests.integration.test_answers import ANSWER_TIMEOUT_SECONDS
from tests.integration.test_search import PARAPHRASE, World, build_world

FOLLOW_UP = "And at which date does that period end?"


@pytest.fixture(scope="module")
def world(client: httpx2.Client, admin: dict[str, str]) -> World:
    return build_world(client, admin)


def _events(world: World, actor: str, path: str, body: dict[str, Any]) -> list[tuple[str, Any]]:
    events: list[tuple[str, Any]] = []
    with world.client.stream(
        "POST", path, json=body, headers=world.headers[actor], timeout=ANSWER_TIMEOUT_SECONDS
    ) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        name = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                events.append((name, json.loads(line.removeprefix("data: "))))
    return events


def _passage_on_page_2(world: World) -> str:
    """The passage of D1's termination clause, as carol's search returns it."""
    for _ in range(5):
        response = world.search("carol", PARAPHRASE)
        assert response.status_code == 200, response.text
        body = response.json()
        hits = [hit for hit in body["items"] if hit["document_id"] == world.d1]
        if body["semantic"] and hits:
            assert hits[0]["page"] == 2, hits[0]
            assert hits[0]["passage_id"]
            passage: str = hits[0]["passage_id"]
            return passage
    pytest.fail("the paraphrase never found D1 by meaning in time")


def _context(world: World, actor: str) -> str:
    response = world.client.post(
        "/contexts", json={"name": f"Passages {uuid4().hex[:8]}"}, headers=world.headers[actor]
    )
    assert response.status_code == 201, response.text
    context_id: str = response.json()["id"]
    return context_id


def test_req_ans_7_an_answer_streams_its_sources_pieces_and_final_body(world: World) -> None:
    events = _events(world, "carol", "/answers/stream", {"question": PARAPHRASE})

    names = [name for name, _ in events]
    assert names[0] == "start"
    assert names[-1] == "done"
    assert set(names[1:-1]) == {"delta"}, names
    start, done = events[0][1], events[-1][1]
    assert {source["document_id"] for source in start["sources"]} == {world.d1}
    assert not any(source["cited"] for source in start["sources"])
    assert done["answered"] is True, done
    assert "".join(piece["text"] for _, piece in events[1:-1]).strip()
    assert {source["document_id"] for source in done["sources"]} == {world.d1}


def test_req_ans_7_without_evidence_the_stream_holds_only_the_final_body(world: World) -> None:
    events = _events(world, "erin", "/answers/stream", {"question": world.term})

    assert [name for name, _ in events] == ["done"]
    assert events[0][1]["answered"] is False


def test_req_ctx_5_and_req_ans_6_a_follow_up_in_a_context_of_one_passage(world: World) -> None:
    passage = _passage_on_page_2(world)
    context_id = _context(world, "carol")
    response = world.client.put(
        f"/contexts/{context_id}/passages/{passage}", headers=world.headers["carol"]
    )
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["passages"]] == [passage]
    assert response.json()["documents"] == []

    path = f"/contexts/{context_id}/answers/stream"
    first = _events(world, "carol", path, {"question": PARAPHRASE})[-1]
    assert first[0] == "done"
    assert first[1]["answered"] is True, first[1]
    # Only the selected passage, page 2, may be used: the term's pages 1 and 3 are not selected.
    assert {(s["document_id"], s["page"]) for s in first[1]["sources"]} == {(world.d1, 2)}

    history = [{"question": PARAPHRASE, "answer": first[1]["answer"]}]
    name, follow_up = _events(world, "carol", path, {"question": FOLLOW_UP, "history": history})[-1]
    assert name == "done"
    assert follow_up["search_question"]
    assert follow_up["search_question"] != FOLLOW_UP
    assert {(s["document_id"], s["page"]) for s in follow_up["sources"]} <= {(world.d1, 2)}


def test_req_ctx_5_dave_cannot_add_a_passage_of_d1(world: World) -> None:
    passage = _passage_on_page_2(world)
    context_id = _context(world, "dave")

    response = world.client.put(
        f"/contexts/{context_id}/passages/{passage}", headers=world.headers["dave"]
    )

    assert response.status_code == 404, response.text
