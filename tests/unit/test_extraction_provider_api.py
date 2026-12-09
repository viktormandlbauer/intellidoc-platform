"""US-25: a Global Admin enables and disables the external provider for extraction, separately
from answers (REQ-EXT-10, ADR-0021).

The worker's ``FieldExtractor`` runs in process with one recording model per provider, so the
tests show which model got the document's text.
"""

from typing import Any

import httpx2
import pytest

from intellidoc_platform.adapters.outbound.memory.extraction import RecordingExtractionModel
from intellidoc_platform.application.extraction import ExtractionOutcome, FieldExtractor
from intellidoc_platform.application.ports import ExtractionModel
from intellidoc_platform.domain.documents import JobKind
from intellidoc_platform.domain.extraction import NO_EXTERNAL_MODEL_MESSAGE, NO_PROVIDER_MESSAGE
from intellidoc_platform.domain.providers import ModelProvider
from tests.unit.conftest import D1_PAGES, EXTERNAL_EXTRACTION_CONNECTION, Api
from tests.unit.test_extraction_api import D1_VALUES, _enable, _fields, _set_template, _template

PATH = "/settings/extraction-provider"
NOT_GLOBAL_ADMINS = ["alice", "bob", "carol", "dave", "erin"]


@pytest.fixture
def external_configured() -> bool:
    return True


class Models:
    def __init__(self) -> None:
        self.local = RecordingExtractionModel(lambda _: D1_VALUES)
        self.external = RecordingExtractionModel(lambda _: D1_VALUES)


@pytest.fixture
def models() -> Models:
    return Models()


@pytest.fixture
def world(api: Api) -> Api:
    """D1 has the global Invoice template, so a job for it is queued."""
    template_id = _template(api)
    _enable(api, template_id)
    _ok(_set_template(api, api.documents["D1"].id, template_id))
    return api


def _ok(response: httpx2.Response) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _set(api: Api, provider: str, username: str = "admin") -> httpx2.Response:
    return api.client.put(PATH, json={"provider": provider}, headers=api.headers(username))


def _extract(api: Api, configured: dict[ModelProvider, ExtractionModel]) -> list[ExtractionOutcome]:
    """Run every queued extraction job, as a worker with these connections would."""
    extractor = FieldExtractor(
        api.store.unit_of_work, api.system_settings, configured, api.embedder, api.clock
    )
    jobs = [job.job for job in list(api.store.outbox.values()) if job.kind is JobKind.EXTRACT]
    return [extractor.extract(job) for job in jobs]


def _both(models: Models) -> dict[ModelProvider, ExtractionModel]:
    return {ModelProvider.LOCAL: models.local, ModelProvider.EXTERNAL: models.external}


# --- Default and permissions --------------------------------------------------------------------


def test_extraction_is_local_after_installation(world: Api, models: Models) -> None:
    body = _ok(world.client.get(PATH, headers=world.headers("admin")))

    assert body["provider"] == "local"
    assert body["updated_by"] is None
    assert _extract(world, _both(models)) == [ExtractionOutcome.EXTRACTED]
    assert models.external.prompts == []
    assert len(models.local.prompts) == 1


def test_reading_shows_the_extraction_model_of_the_connection(world: Api) -> None:
    body = _ok(world.client.get(PATH, headers=world.headers("admin")))

    assert body["external"] == {
        "model": EXTERNAL_EXTRACTION_CONNECTION.model,
        "host": "api.deepinfra.com",
    }


@pytest.mark.parametrize("username", NOT_GLOBAL_ADMINS)
def test_only_a_global_admin_reads_or_changes_the_setting(
    world: Api, models: Models, username: str
) -> None:
    assert world.client.get(PATH, headers=world.headers(username)).status_code == 403
    assert _set(world, "external", username).status_code == 403

    _extract(world, _both(models))
    assert models.external.prompts == []


@pytest.mark.parametrize("external_configured", [False])
def test_enabling_without_a_configured_connection_returns_409(world: Api) -> None:
    response = _set(world, "external")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "external_provider_not_configured"
    assert "extraction" in response.json()["message"]
    assert world.system_settings.values["extraction_provider"] == "local"


# --- Separate from answers ----------------------------------------------------------------------


def test_enabling_external_answers_keeps_extraction_local(world: Api, models: Models) -> None:
    _ok(
        world.client.put(
            "/settings/answer-provider",
            json={"provider": "external"},
            headers=world.headers("admin"),
        )
    )

    _extract(world, _both(models))

    assert models.external.prompts == []
    assert len(models.local.prompts) == 1


def test_enabling_external_extraction_keeps_answers_local(world: Api) -> None:
    world.embedder.aliases["Wie lang ist die Kündigungsfrist?"] = D1_PAGES[1]
    _ok(_set(world, "external"))

    response = world.client.post(
        "/answers",
        json={"question": "Wie lang ist die Kündigungsfrist?"},
        headers=world.headers("carol"),
    )

    assert response.status_code == 200, response.text
    assert world.external_model.prompts == []
    assert len(world.answer_model.prompts) == 1


# --- Enabling and disabling ---------------------------------------------------------------------


def test_enabled_the_next_job_sends_the_document_text_to_the_external_provider_only(
    world: Api, models: Models
) -> None:
    _ok(_set(world, "external"))

    assert _extract(world, _both(models)) == [ExtractionOutcome.EXTRACTED]

    assert models.local.prompts == []
    (prompt,) = models.external.prompts
    assert D1_PAGES[1] in prompt.user
    fields = _fields(world, world.documents["D1"].id)
    assert fields["status"] == "extracted"
    assert {v["key"] for v in fields["values"] if v["value"] is not None} == set(D1_VALUES)


def test_after_disabling_the_next_job_sends_nothing_out(world: Api, models: Models) -> None:
    _ok(_set(world, "external"))
    _ok(_set(world, "local"))

    _extract(world, _both(models))

    assert models.external.prompts == []
    assert len(models.local.prompts) == 1


def test_an_unreadable_setting_fails_the_job_without_a_model_call(
    world: Api, models: Models
) -> None:
    def read_fails(name: str) -> str | None:
        raise ConnectionError("simulated database failure")

    world.system_settings.get = read_fails  # type: ignore[method-assign]  # simulate an outage

    assert _extract(world, _both(models)) == [ExtractionOutcome.FAILED]

    assert models.local.prompts == models.external.prompts == []
    assert _fields(world, world.documents["D1"].id)["error_message"] == NO_PROVIDER_MESSAGE


def test_external_without_a_worker_connection_fails_and_never_falls_back(
    world: Api, models: Models
) -> None:
    """The API allowed it, but this worker has no connection: no switch to local (ADR-0021)."""
    _ok(_set(world, "external"))

    assert _extract(world, {ModelProvider.LOCAL: models.local}) == [ExtractionOutcome.FAILED]

    assert models.local.prompts == []
    assert _fields(world, world.documents["D1"].id)["error_message"] == NO_EXTERNAL_MODEL_MESSAGE


def test_health_shows_the_extraction_provider(world: Api) -> None:
    assert world.client.get("/health").json()["extraction_provider"] == "local"

    _ok(_set(world, "external"))

    body = world.client.get("/health").json()
    assert (body["answer_provider"], body["extraction_provider"]) == ("local", "external")
