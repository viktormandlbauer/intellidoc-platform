"""US-16: a Global Admin enables and disables the external answer provider (REQ-ANS-5, ADR-0010).

The tests follow the confirmation list of ADR-0010: the setting is ``local`` after installation,
only a Global Admin reads or changes it, enabling without a configured connection returns 409,
and after disabling the next answer sends nothing to the external provider. Two recording
models show what each provider was sent.
"""

import logging
from datetime import timedelta
from typing import Any

import httpx2
import pytest

from intellidoc_platform.application.providers import ProviderSettings
from intellidoc_platform.domain.providers import ModelProvider
from tests.unit.conftest import D1_PAGES, EXTERNAL_CONNECTION, Api

QUESTION = "Wie lang ist die Kündigungsfrist?"
PATH = "/settings/answer-provider"
NOT_GLOBAL_ADMINS = ["alice", "bob", "carol", "dave", "erin"]


@pytest.fixture
def external_configured() -> bool:
    return True


@pytest.fixture
def world(api: Api) -> Api:
    # The hashing embedder is not semantic: the question stands in for D1's page 2.
    api.embedder.aliases[QUESTION] = D1_PAGES[1]
    return api


def _read(api: Api, username: str = "admin") -> httpx2.Response:
    return api.client.get(PATH, headers=api.headers(username))


def _set(api: Api, provider: str, username: str = "admin") -> httpx2.Response:
    return api.client.put(PATH, json={"provider": provider}, headers=api.headers(username))


def _ok(response: httpx2.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _ask(api: Api, username: str = "carol", **body: Any) -> httpx2.Response:
    return api.client.post(
        "/answers", json={"question": QUESTION, **body}, headers=api.headers(username)
    )


# --- Default and reading -----------------------------------------------------------------------


def test_answers_use_the_local_model_after_installation(world: Api) -> None:
    body = _ok(_read(world))

    assert body["provider"] == "local"
    assert body["updated_by"] is None
    assert _ok(_ask(world))["answered"] is True
    assert world.external_model.prompts == []
    assert len(world.answer_model.prompts) == 1


def test_reading_shows_the_configured_connections_without_url_path_or_key(world: Api) -> None:
    body = _ok(_read(world))

    assert body["external"] == {"model": EXTERNAL_CONNECTION.model, "host": "api.deepinfra.com"}
    assert body["local"]["model"] == "qwen3-4b-instruct-2507"


@pytest.mark.parametrize("external_configured", [False])
def test_without_a_connection_the_external_provider_is_null(world: Api) -> None:
    assert _ok(_read(world))["external"] is None


# --- Only a Global Admin (REQ-ANS-5) ------------------------------------------------------------


@pytest.mark.parametrize("username", NOT_GLOBAL_ADMINS)
def test_only_a_global_admin_reads_the_setting(world: Api, username: str) -> None:
    response = _read(world, username)

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "forbidden"


@pytest.mark.parametrize("username", NOT_GLOBAL_ADMINS)
def test_only_a_global_admin_enables_the_external_provider(world: Api, username: str) -> None:
    response = _set(world, "external", username)

    assert response.status_code == 403, response.text
    assert world.system_settings.values["answer_provider"] == "local"
    _ok(_ask(world))
    assert world.external_model.prompts == []


def test_without_authentication_the_setting_returns_401(world: Api) -> None:
    assert world.client.get(PATH).status_code == 401
    assert world.client.put(PATH, json={"provider": "external"}).status_code == 401


@pytest.mark.parametrize("body", [{"provider": "other"}, {}, {"provider": "local", "x": 1}])
def test_an_invalid_body_returns_422(world: Api, body: dict[str, Any]) -> None:
    response = world.client.put(PATH, json=body, headers=world.headers("admin"))

    assert response.status_code == 422, response.text
    assert world.system_settings.values["answer_provider"] == "local"


# --- Enabling and disabling ---------------------------------------------------------------------


@pytest.mark.parametrize("external_configured", [False])
def test_enabling_without_a_configured_connection_returns_409(world: Api) -> None:
    response = _set(world, "external")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "external_provider_not_configured"
    assert world.system_settings.values["answer_provider"] == "local"


def test_enabling_sends_the_next_answer_to_the_external_provider_only(world: Api) -> None:
    _ok(_ask(world))
    world.answer_model.prompts.clear()

    _ok(_set(world, "external"))
    body = _ok(_ask(world))

    assert body["answered"] is True
    assert world.answer_model.prompts == []
    (prompt,) = world.external_model.prompts
    assert {p.document_id for p in prompt.passages} == {world.documents["D1"].id}


def test_the_external_provider_gets_only_passages_the_principal_may_find(world: Api) -> None:
    """The permission filter of answers does not depend on the provider (AC-13.3 applies)."""
    _ok(_set(world, "external"))

    body = _ok(_ask(world, "dave"))

    assert body["answered"] is False
    assert world.external_model.prompts == []


def test_a_follow_up_is_rewritten_by_the_external_provider_too(world: Api) -> None:
    """Earlier turns leave the server only under the same condition as passages (REQ-ANS-6)."""
    _ok(_set(world, "external"))
    world.external_model.reply = lambda prompt: QUESTION if not prompt.passages else "Ja [1]."

    history = [{"question": "Gibt es einen Rahmenvertrag?", "answer": "Ja, 2024-117 [1]."}]
    _ok(_ask(world, question="Und die Frist?", history=history))

    assert world.answer_model.prompts == []
    assert len(world.external_model.prompts) == 2


def test_after_disabling_the_next_answer_sends_nothing_to_the_external_provider(
    world: Api,
) -> None:
    _ok(_set(world, "external"))
    _ok(_ask(world))
    world.external_model.prompts.clear()

    body = _ok(_set(world, "local"))
    _ok(_ask(world))

    assert body["provider"] == "local"
    assert world.external_model.prompts == []
    assert len(world.answer_model.prompts) == 1


def test_a_streamed_answer_follows_the_setting(world: Api) -> None:
    _ok(_set(world, "external"))

    response = world.client.post(
        "/answers/stream", json={"question": QUESTION}, headers=world.headers("carol")
    )

    assert response.status_code == 200, response.text
    assert len(world.external_model.prompts) == 1
    assert world.answer_model.prompts == []


def test_a_change_records_who_made_it_and_when(world: Api) -> None:
    world.clock.advance(timedelta(hours=1))

    body = _ok(_set(world, "external"))

    assert body["provider"] == "external"
    assert body["updated_by"] == str(world.users["admin"].id)
    assert body["updated_at"] == world.clock.now().isoformat().replace("+00:00", "Z")
    assert _ok(_read(world)) == body


def test_a_change_is_logged_as_a_security_event(
    world: Api, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        _ok(_set(world, "external"))

    (record,) = [r for r in caplog.records if "changed from" in r.getMessage()]
    assert record.levelno == logging.WARNING
    assert "for answers changed from local to external" in record.getMessage()
    assert str(world.users["admin"].id) in record.getMessage()


def test_disabling_is_possible_without_a_local_model(world: Api) -> None:
    """An operator may leave the local model out (ADR-0010); revoking must still work."""
    services = world.client.app.state.services  # type: ignore[attr-defined]  # Starlette app
    without_local = ProviderSettings(
        world.system_settings,
        world.clock,
        {ModelProvider.EXTERNAL: EXTERNAL_CONNECTION},
        setting="answer_provider",
        purpose="answers",
    )
    object.__setattr__(services, "answer_provider", without_local)
    _ok(_set(world, "external"))

    body = _ok(_set(world, "local"))

    assert body["provider"] == "local"
    assert body["local"] is None


def test_an_unwritable_setting_returns_503_and_changes_nothing(world: Api) -> None:
    world.system_settings.available = False

    response = _set(world, "external")

    assert response.status_code == 503, response.text
    assert response.json()["code"] == "provider_setting_unavailable"
    assert world.system_settings.values["answer_provider"] == "local"


# --- Health (ADR-0010) ---------------------------------------------------------------------------


def test_health_shows_the_active_provider(world: Api) -> None:
    assert world.client.get("/health").json()["answer_provider"] == "local"

    _ok(_set(world, "external"))

    assert world.client.get("/health").json()["answer_provider"] == "external"


def test_health_shows_null_if_the_setting_cannot_be_read(world: Api) -> None:
    world.system_settings.available = False

    response = world.client.get("/health")

    assert response.status_code == 200
    assert response.json()["answer_provider"] is None
