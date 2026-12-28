"""Extraction templates, extracted values and field search through the HTTP API (US-20..23).

The worker's ``FieldExtractor`` runs in process with a recording model (ADR-0019).
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest

from intellidoc_platform.adapters.outbound.memory.extraction import RecordingExtractionModel
from intellidoc_platform.adapters.outbound.memory.processing import hash_vector
from intellidoc_platform.application.extraction import ExtractionOutcome, FieldExtractor
from intellidoc_platform.domain.answers import Prompt
from intellidoc_platform.domain.documents import (
    Chunk,
    ChunkKind,
    Document,
    JobKind,
    ProcessingStatus,
    TextSearchConfig,
)
from intellidoc_platform.domain.extraction import NO_MODEL_MESSAGE
from intellidoc_platform.domain.providers import ModelProvider
from tests.pdfs import pdf_bytes
from tests.unit.conftest import Api

INVOICE: dict[str, Any] = {
    "name": "Invoice",
    "description": "Supplier invoices",
    "fields": [
        {"key": "number", "label": "Invoice number", "type": "text"},
        {"key": "total", "label": "Total", "type": "number", "instruction": "Including VAT"},
        {"key": "issued", "label": "Issue date", "type": "date"},
        {
            "key": "vendor",
            "label": "Vendor",
            "type": "choice",
            "choices": ["Muster GmbH", "Beispiel AG"],
        },
    ],
}

D1_VALUES = {
    "number": {"value": "RE-4711", "page": 1},
    "total": {"value": 1190.5, "page": 3},
    "issued": {"value": "2024-03-01", "page": 1},
    "vendor": {"value": "Muster GmbH", "page": 1},
}


def _ok(response: httpx2.Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json() if response.content else None


def _create(
    api: Api, *, repository: str | None = None, user: str = "admin", body: dict[str, Any] = INVOICE
) -> httpx2.Response:
    path = (
        "/templates"
        if repository is None
        else f"/repositories/{api.repositories[repository].id}/templates"
    )
    return api.client.post(path, json=body, headers=api.headers(user))


def _template(api: Api, **kwargs: Any) -> str:
    template_id: str = _ok(_create(api, **kwargs), 201)["id"]
    return template_id


def _enable(api: Api, template_id: str, repository: str = "R1", user: str = "alice") -> None:
    response = api.client.put(
        f"/repositories/{api.repositories[repository].id}/templates/{template_id}/enabled",
        headers=api.headers(user),
    )
    _ok(response, 204)


def _extraction_path(document_id: UUID | str) -> str:
    return f"/documents/{document_id}/extraction"


def _set_template(
    api: Api, document_id: UUID | str, template_id: str | None, user: str = "bob"
) -> httpx2.Response:
    return api.client.put(
        f"{_extraction_path(document_id)}/template",
        json={"template_id": template_id},
        headers=api.headers(user),
    )


def _fields(api: Api, document_id: UUID | str, user: str = "carol") -> Any:
    return _ok(api.client.get(_extraction_path(document_id), headers=api.headers(user)))


def _extract(api: Api, model: RecordingExtractionModel | None) -> list[ExtractionOutcome]:
    """Run every queued extraction job, as the worker would."""
    models = {ModelProvider.LOCAL: model} if model is not None else {}
    extractor = FieldExtractor(
        api.store.unit_of_work, api.system_settings, models, api.embedder, api.clock
    )
    jobs = [job.job for job in list(api.store.outbox.values()) if job.kind is JobKind.EXTRACT]
    return [extractor.extract(job) for job in jobs]


def _replying(values: dict[str, Any] | Callable[[Prompt], object]) -> RecordingExtractionModel:
    return RecordingExtractionModel(values if callable(values) else lambda _: values)


def _add_indexed(api: Api, text: str, *, name: str, repository: str = "R1") -> Document:
    document = Document(
        id=uuid4(),
        repository_id=api.repositories[repository].id,
        uploader_id=api.users["bob"].id,
        name=name,
        size_bytes=100,
        sha256="ef" * 32,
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
        embedding=hash_vector(text),
        embedding_model=api.embedder.model,
    )
    with api.store.unit_of_work() as uow:
        uow.documents.add(document)
        uow.chunks.replace(document.id, [chunk])
        uow.commit()
    return document


def _extracted_d1(api: Api) -> str:
    """D1 with the global Invoice template, enabled in R1, and D1_VALUES extracted."""
    template_id = _template(api)
    _enable(api, template_id)
    _ok(_set_template(api, api.documents["D1"].id, template_id))
    assert _extract(api, _replying(D1_VALUES)) == [ExtractionOutcome.EXTRACTED]
    return template_id


# --- REQ-EXT-1, REQ-EXT-4: templates ----------------------------------------------------------


def test_global_admin_creates_global_templates_that_every_user_lists(api: Api) -> None:
    response = _create(api)

    body = _ok(response, 201)
    assert response.headers["Location"] == f"/api/v1/templates/{body['id']}"
    assert body["repository_id"] is None
    assert body["version"] == 1
    assert body["fields"][3] == {
        "key": "vendor",
        "label": "Vendor",
        "type": "choice",
        "choices": ["Muster GmbH", "Beispiel AG"],
        "instruction": None,
    }
    listed = _ok(api.client.get("/templates", headers=api.headers("erin")))
    assert [t["id"] for t in listed["items"]] == [body["id"]]
    _ok(_create(api, user="alice"), 403)


def test_template_names_are_unique_per_scope(api: Api) -> None:
    _template(api)

    assert _create(api, body={**INVOICE, "name": "INVOICE"}).status_code == 409
    _ok(_create(api, repository="R1", user="alice"), 201)
    assert _create(api, repository="R1", user="alice").status_code == 409
    _ok(_create(api, repository="R2", user="admin"), 201)


def test_repository_templates_exist_only_for_members(api: Api) -> None:
    template_id = _template(api, repository="R1", user="alice")
    path = f"/templates/{template_id}"

    assert _ok(api.client.get(path, headers=api.headers("carol")))["repository_id"] == str(
        api.repositories["R1"].id
    )
    assert api.client.get(path, headers=api.headers("dave")).status_code == 404
    assert api.client.put(path, json=INVOICE, headers=api.headers("dave")).status_code == 404
    assert api.client.put(path, json=INVOICE, headers=api.headers("bob")).status_code == 403
    assert _create(api, repository="R1", user="bob").status_code == 403
    assert _create(api, repository="R1", user="dave").status_code == 404


@pytest.mark.parametrize(
    "fields",
    [
        [{"key": "Number", "label": "N", "type": "text"}],
        [{"key": "vendor", "label": "V", "type": "choice"}],
        [{"key": "n", "label": "N", "type": "text", "choices": ["a"]}],
        [{"key": "n", "label": "N", "type": "text"}, {"key": "n", "label": "M", "type": "text"}],
        [],
    ],
)
def test_invalid_templates_return_422(api: Api, fields: list[dict[str, Any]]) -> None:
    assert _create(api, body={"name": "X", "fields": fields}).status_code == 422


# --- REQ-EXT-2: changes -----------------------------------------------------------------------


def test_change_keeps_key_and_type_and_increases_the_version(api: Api) -> None:
    template_id = _template(api)
    path = f"/templates/{template_id}"
    retyped = {**INVOICE, "fields": [{"key": "total", "label": "Total", "type": "text"}]}

    assert api.client.put(path, json=retyped, headers=api.headers("admin")).status_code == 422
    changed = {**INVOICE, "name": "Rechnung", "fields": INVOICE["fields"][:2]}
    body = _ok(api.client.put(path, json=changed, headers=api.headers("admin")))

    assert body["version"] == 2
    assert body["name"] == "Rechnung"
    assert [f["key"] for f in body["fields"]] == ["number", "total"]


def test_removing_a_field_deletes_its_values_and_marks_documents_outdated(api: Api) -> None:
    template_id = _extracted_d1(api)
    changed = {**INVOICE, "fields": INVOICE["fields"][:2]}

    _ok(api.client.put(f"/templates/{template_id}", json=changed, headers=api.headers("admin")))

    fields = _fields(api, api.documents["D1"].id)
    assert [v["key"] for v in fields["values"]] == ["number", "total"]
    assert fields["outdated"] is True
    assert fields["template_version"] == 1
    assert fields["template"]["version"] == 2
    # The fields chunk is rebuilt by the next extraction (ADR-0019).
    assert all(c.kind is ChunkKind.TEXT for c in api.store.chunks[api.documents["D1"].id])
    assert _extract(api, None) == [ExtractionOutcome.DROPPED]


# --- REQ-EXT-3: repositories ------------------------------------------------------------------


def test_repo_admin_enables_global_templates_and_sets_a_default(api: Api) -> None:
    global_id = _template(api)
    own_id = _template(api, repository="R1", user="alice", body={**INVOICE, "name": "Order"})
    r1 = api.repositories["R1"].id
    default_path = f"/repositories/{r1}/default-template"

    listed = _ok(api.client.get(f"/repositories/{r1}/templates", headers=api.headers("carol")))
    assert [t["id"] for t in listed["items"]] == [own_id]
    assert (
        api.client.put(
            default_path, json={"template_id": global_id}, headers=api.headers("alice")
        ).status_code
        == 422
    )

    _enable(api, global_id)
    _ok(
        api.client.put(default_path, json={"template_id": global_id}, headers=api.headers("alice")),
        204,
    )

    listed = _ok(api.client.get(f"/repositories/{r1}/templates", headers=api.headers("carol")))
    assert [t["name"] for t in listed["items"]] == ["Invoice", "Order"]
    assert listed["default_template_id"] == global_id
    assert listed["enabled_global_template_ids"] == [global_id]
    repository = _ok(api.client.get(f"/repositories/{r1}", headers=api.headers("carol")))
    assert repository["default_template_id"] == global_id

    response = api.client.delete(
        f"/repositories/{r1}/templates/{global_id}/enabled", headers=api.headers("alice")
    )
    _ok(response, 204)
    listed = _ok(api.client.get(f"/repositories/{r1}/templates", headers=api.headers("carol")))
    assert listed["default_template_id"] is None
    assert [t["id"] for t in listed["items"]] == [own_id]


def test_only_repo_admins_enable_templates(api: Api) -> None:
    global_id = _template(api)
    own_id = _template(api, repository="R1", user="alice")
    path = f"/repositories/{api.repositories['R1'].id}/templates"

    assert (
        api.client.put(f"{path}/{global_id}/enabled", headers=api.headers("bob")).status_code == 403
    )
    assert (
        api.client.put(f"{path}/{global_id}/enabled", headers=api.headers("dave")).status_code
        == 404
    )
    assert (
        api.client.put(f"{path}/{own_id}/enabled", headers=api.headers("alice")).status_code == 422
    )


def test_a_deactivated_template_is_no_longer_available_or_default(api: Api) -> None:
    template_id = _template(api, repository="R1", user="alice")
    r1 = api.repositories["R1"].id
    _ok(
        api.client.put(
            f"/repositories/{r1}/default-template",
            json={"template_id": template_id},
            headers=api.headers("alice"),
        ),
        204,
    )

    _ok(api.client.post(f"/templates/{template_id}/deactivate", headers=api.headers("alice")), 204)

    listed = _ok(api.client.get(f"/repositories/{r1}/templates", headers=api.headers("carol")))
    assert listed == {"items": [], "default_template_id": None, "enabled_global_template_ids": []}
    assert (
        _ok(api.client.get(f"/templates/{template_id}", headers=api.headers("carol")))["active"]
        is False
    )
    assert _set_template(api, api.documents["D1"].id, template_id).status_code == 422


# --- REQ-EXT-5: upload ------------------------------------------------------------------------


def _upload(api: Api, template: str | None = None) -> httpx2.Response:
    return api.client.post(
        f"/repositories/{api.repositories['R1'].id}/documents",
        params={} if template is None else {"template": template},
        files={"file": ("invoice.pdf", pdf_bytes(), "application/pdf")},
        headers=api.headers("bob"),
    )


def test_upload_uses_the_chosen_the_default_or_no_template(api: Api) -> None:
    default_id = _template(api, repository="R1", user="alice")
    other_id = _template(api, repository="R1", user="alice", body={**INVOICE, "name": "Order"})
    _ok(
        api.client.put(
            f"/repositories/{api.repositories['R1'].id}/default-template",
            json={"template_id": default_id},
            headers=api.headers("alice"),
        ),
        204,
    )

    by_default = _ok(_upload(api), 201)["id"]
    chosen = _ok(_upload(api, other_id), 201)["id"]
    without = _ok(_upload(api, "none"), 201)["id"]

    assert _fields(api, by_default)["template"]["id"] == default_id
    assert _fields(api, chosen)["template"]["id"] == other_id
    assert _fields(api, chosen)["status"] == "pending"
    assert _fields(api, without) == {
        "document_id": without,
        "template": None,
        "status": None,
        "template_version": None,
        "error_message": None,
        "extracted_at": None,
        "outdated": False,
        "values": [],
    }
    # Not indexed yet: processing queues the extraction once the document is indexed.
    assert not any(job.kind is JobKind.EXTRACT for job in api.store.outbox.values())


def test_upload_with_an_unavailable_template_returns_422(api: Api) -> None:
    hidden = _template(api, repository="R2", user="admin")

    assert _upload(api, hidden).status_code == 422
    assert _upload(api, str(uuid4())).status_code == 422
    assert _upload(api, "invoice").status_code == 422


# --- REQ-EXT-6..8: extraction -----------------------------------------------------------------


def test_setting_a_template_extracts_an_indexed_document(api: Api) -> None:
    d1 = api.documents["D1"].id
    template_id = _template(api)
    _enable(api, template_id)
    model = _replying(D1_VALUES)

    assert _ok(_set_template(api, d1, template_id))["status"] == "pending"
    assert _extract(api, model) == [ExtractionOutcome.EXTRACTED]

    fields = _fields(api, d1)
    assert fields["status"] == "extracted"
    assert fields["template"] == {
        "id": template_id,
        "name": "Invoice",
        "version": 1,
        "active": True,
    }
    assert fields["template_version"] == 1
    assert fields["values"] == [
        {
            "key": "number",
            "label": "Invoice number",
            "type": "text",
            "value": "RE-4711",
            "page": 1,
            "manual": False,
            "source_text": None,
        },
        {
            "key": "total",
            "label": "Total",
            "type": "number",
            "value": "1190.5",
            "page": 3,
            "manual": False,
            "source_text": None,
        },
        {
            "key": "issued",
            "label": "Issue date",
            "type": "date",
            "value": "2024-03-01",
            "page": 1,
            "manual": False,
            "source_text": None,
        },
        {
            "key": "vendor",
            "label": "Vendor",
            "type": "choice",
            "value": "Muster GmbH",
            "page": 1,
            "manual": False,
            "source_text": None,
        },
    ]
    prompt = model.prompts[0]
    assert "Rahmenvertrag 2024-117" in prompt.user
    assert "[Page 3]" in prompt.user
    assert model.schemas[0]["required"] == ["number", "total", "issued", "vendor"]
    # Only the local extraction model is used, never the answer provider (REQ-EXT-6).
    assert api.answer_model.prompts == []


def test_values_that_do_not_fit_their_type_are_left_empty(api: Api) -> None:
    d1 = api.documents["D1"].id
    template_id = _template(api)
    _enable(api, template_id)
    _ok(_set_template(api, d1, template_id))

    _extract(
        api,
        _replying(
            {
                "number": {"value": None, "page": None},
                "total": {"value": "many", "page": 1},
                "issued": {"value": "2024-02-30", "page": 1},
                "vendor": {"value": "Other AG", "page": 1},
            }
        ),
    )

    fields = _fields(api, d1)
    assert fields["status"] == "extracted"
    assert fields["values"] == []


def test_values_carry_the_text_they_are_written_as_for_highlighting(api: Api) -> None:
    document = _add_indexed(api, "Rechnung RE-4711\nGesamtbetrag 1.190,50 €", name="re.pdf")
    template_id = _template(api)
    _enable(api, template_id)
    _ok(_set_template(api, document.id, template_id))

    _extract(
        api,
        _replying(
            {
                "number": {"source": "RE-4711", "value": "RE-4711", "page": 1},
                "total": {"source": "1.190,50 €", "value": 1190.5, "page": 3},
                "issued": {"source": "1. März 2024", "value": "2024-03-01", "page": 1},
                "vendor": {"source": None, "value": None, "page": None},
            }
        ),
    )

    values = {v["key"]: v for v in _fields(api, document.id)["values"]}
    assert values["number"]["source_text"] == "RE-4711"
    assert (values["total"]["source_text"], values["total"]["page"]) == ("1.190,50 €", 1)
    # Not in the document's text, so it is not highlighted.
    assert values["issued"]["source_text"] is None


def test_failed_extraction_shows_a_message_and_can_be_restarted(api: Api) -> None:
    d1 = api.documents["D1"].id
    template_id = _template(api)
    _enable(api, template_id)
    _ok(_set_template(api, d1, template_id))

    assert _extract(api, None) == [ExtractionOutcome.FAILED]
    fields = _fields(api, d1)
    assert fields["status"] == "failed"
    assert fields["error_message"] == NO_MODEL_MESSAGE

    unreachable = _replying(D1_VALUES)
    unreachable.available = False
    assert (
        _ok(api.client.post(f"{_extraction_path(d1)}/restart", headers=api.headers("alice")))[
            "status"
        ]
        == "pending"
    )
    assert ExtractionOutcome.FAILED in _extract(api, unreachable)
    assert "cannot be reached" in _fields(api, d1)["error_message"]


def test_readers_see_values_and_only_uploader_or_repo_admin_change_them(api: Api) -> None:
    d1 = api.documents["D1"].id
    template_id = _template(api)
    _enable(api, template_id)

    assert _set_template(api, d1, template_id, user="carol").status_code == 403
    assert _set_template(api, d1, template_id, user="dave").status_code == 404
    assert api.client.get(_extraction_path(d1), headers=api.headers("dave")).status_code == 404
    _ok(_set_template(api, d1, template_id, user="alice"))
    response = api.client.put(
        f"{_extraction_path(d1)}/values/number", json={"value": "x"}, headers=api.headers("carol")
    )
    assert response.status_code == 403


def test_restart_without_a_template_returns_409(api: Api) -> None:
    response = api.client.post(
        f"{_extraction_path(api.documents['D1'].id)}/restart", headers=api.headers("bob")
    )
    assert response.status_code == 409


def test_clearing_the_template_deletes_the_values(api: Api) -> None:
    _extracted_d1(api)
    d1 = api.documents["D1"].id

    fields = _ok(_set_template(api, d1, None))

    assert fields["template"] is None
    assert fields["values"] == []
    assert all(c.kind is ChunkKind.TEXT for c in api.store.chunks[d1])


# --- REQ-EXT-9: manual values -----------------------------------------------------------------


def test_manual_values_are_kept_when_extracted_again_until_cleared(api: Api) -> None:
    _extracted_d1(api)
    d1 = api.documents["D1"].id
    path = f"{_extraction_path(d1)}/values"

    fields = _ok(
        api.client.put(f"{path}/total", json={"value": "1.234,50"}, headers=api.headers("bob"))
    )
    total = next(v for v in fields["values"] if v["key"] == "total")
    assert total == {
        "key": "total",
        "label": "Total",
        "type": "number",
        "value": "1234.5",
        "page": None,
        "manual": True,
        "source_text": None,
    }

    _ok(api.client.post(f"{_extraction_path(d1)}/restart", headers=api.headers("bob")))
    _extract(api, _replying(D1_VALUES))
    assert next(v for v in _fields(api, d1)["values"] if v["key"] == "total")["value"] == "1234.5"

    fields = _ok(api.client.delete(f"{path}/total", headers=api.headers("bob")))
    assert "total" not in [v["key"] for v in fields["values"]]
    _ok(api.client.post(f"{_extraction_path(d1)}/restart", headers=api.headers("bob")))
    _extract(api, _replying(D1_VALUES))
    assert next(v for v in _fields(api, d1)["values"] if v["key"] == "total")["manual"] is False


@pytest.mark.parametrize(
    ("key", "value", "status"),
    [("issued", "soon", 422), ("vendor", "Other AG", 422), ("unknown", "x", 422)],
)
def test_values_that_do_not_fit_return_422(api: Api, key: str, value: str, status: int) -> None:
    _extracted_d1(api)
    response = api.client.put(
        f"{_extraction_path(api.documents['D1'].id)}/values/{key}",
        json={"value": value},
        headers=api.headers("bob"),
    )
    assert response.status_code == status


def test_setting_a_value_without_a_template_returns_409(api: Api) -> None:
    response = api.client.put(
        f"{_extraction_path(api.documents['D1'].id)}/values/total",
        json={"value": 1},
        headers=api.headers("bob"),
    )
    assert response.status_code == 409


# --- REQ-SRCH-10..13: search by fields --------------------------------------------------------


def _invoices(api: Api) -> tuple[str, dict[str, Document]]:
    """D1 and two more invoices in R1 with the global Invoice template, extracted."""
    template_id = _template(api)
    _enable(api, template_id)
    documents = {
        "D1": api.documents["D1"],
        "small": _add_indexed(
            api, "Rechnung RE-1 vom Mai 2024 der Beispiel AG über 99 Euro.", name="small.pdf"
        ),
        "none": _add_indexed(api, "Rechnung 2024 ohne Angaben.", name="none.pdf"),
    }
    replies = {
        "Rahmenvertrag": D1_VALUES,
        "RE-1": {
            "number": {"value": "RE-1", "page": 1},
            "total": {"value": 99, "page": 1},
            "issued": {"value": "2024-05-02", "page": 1},
            "vendor": {"value": "Beispiel AG", "page": 1},
        },
    }

    def reply(prompt: Prompt) -> object:
        return next((v for k, v in replies.items() if k in prompt.user), {})

    for document in documents.values():
        _ok(_set_template(api, document.id, template_id))
    _extract(api, _replying(reply))
    return template_id, documents


def _search(api: Api, user: str = "carol", **body: Any) -> httpx2.Response:
    return api.client.post("/search", json=body, headers=api.headers(user))


def _hit_names(response: httpx2.Response) -> list[str]:
    return [h["document_name"] for h in _ok(response)["items"]]


def test_field_conditions_filter_hits_without_a_query(api: Api) -> None:
    template_id, _ = _invoices(api)

    def condition(key: str, operator: str, *values: object) -> dict[str, Any]:
        return {
            "template_id": template_id,
            "key": key,
            "operator": operator,
            "values": list(values),
        }

    assert _hit_names(_search(api, fields=[condition("total", "at_least", "1000")])) == [
        "Rahmenvertrag.pdf"
    ]
    assert _hit_names(_search(api, fields=[condition("total", "below", 1000)])) == ["small.pdf"]
    assert sorted(_hit_names(_search(api, fields=[condition("vendor", "has_value")]))) == [
        "Rahmenvertrag.pdf",
        "small.pdf",
    ]
    assert _hit_names(_search(api, fields=[condition("vendor", "any_of", "beispiel ag")])) == [
        "small.pdf"
    ]
    assert _hit_names(_search(api, fields=[condition("number", "contains", "4711")])) == [
        "Rahmenvertrag.pdf"
    ]
    assert _hit_names(_search(api, fields=[condition("number", "equals", "re-1")])) == ["small.pdf"]
    assert _hit_names(
        _search(
            api,
            fields=[
                condition("issued", "at_least", "2024-04-01"),
                condition("total", "below", "100"),
            ],
        )
    ) == ["small.pdf"]
    # With a query, the conditions narrow its hits.
    assert _hit_names(
        _search(api, query="Rechnung", fields=[condition("total", "below", 100)])
    ) == ["small.pdf"]


def test_invalid_field_conditions(api: Api) -> None:
    template_id, _ = _invoices(api)

    unknown = {"template_id": template_id, "key": "iban", "operator": "has_value"}
    wrong_operator = {
        "template_id": template_id,
        "key": "total",
        "operator": "contains",
        "values": ["1"],
    }
    bad_value = {
        "template_id": template_id,
        "key": "issued",
        "operator": "below",
        "values": ["soon"],
    }
    for condition in (unknown, wrong_operator, bad_value):
        assert _search(api, fields=[condition]).status_code == 422
    assert _search(api).status_code == 422
    # A template the caller cannot see, or that does not exist, matches nothing.
    hidden = _template(api, repository="R2")
    for template in (hidden, str(uuid4())):
        condition = {"template_id": template, "key": "total", "operator": "has_value"}
        assert _hit_names(_search(api, fields=[condition])) == []


def test_field_facets_count_hits_per_value(api: Api) -> None:
    template_id, _ = _invoices(api)

    body = _ok(
        _search(
            api,
            query="2024",
            field_facets=[{"template_id": template_id, "key": "vendor"}],
        )
    )

    assert body["facets"]["fields"] == [
        {
            "template_id": template_id,
            "key": "vendor",
            "type": "choice",
            "values": [{"value": "Beispiel AG", "count": 1}, {"value": "Muster GmbH", "count": 1}],
            "missing": 1,
        }
    ]
    assert body["total"] == 3
    number_facet = [{"template_id": template_id, "key": "total"}]
    assert _search(api, query="Rechnung", field_facets=number_facet).status_code == 422


def test_hits_can_be_ordered_by_a_field_with_empty_values_last(api: Api) -> None:
    template_id, _ = _invoices(api)
    order = {"template_id": template_id, "key": "total"}
    condition = {
        "template_id": template_id,
        "key": "issued",
        "operator": "below",
        "values": ["2030-01-01"],
    }

    ascending = _hit_names(_search(api, fields=[condition], order=order))
    descending = _hit_names(_search(api, fields=[condition], order={**order, "descending": True}))

    assert ascending == ["small.pdf", "Rahmenvertrag.pdf"]
    assert descending == ["Rahmenvertrag.pdf", "small.pdf"]
    with_empty = _hit_names(_search(api, query="Rechnung", order=order))
    assert with_empty[-1] == "none.pdf"


def test_hits_show_template_and_values_and_values_are_searchable(api: Api) -> None:
    _invoices(api)

    # "RE-4711" is only in D1's extracted values, not in its text.
    hits = _ok(_search(api, query="RE-4711"))["items"]

    assert hits[0]["document_name"] == "Rahmenvertrag.pdf"
    assert hits[0]["template_name"] == "Invoice"
    assert hits[0]["fields"][:2] == [
        {"key": "number", "label": "Invoice number", "type": "text", "value": "RE-4711"},
        {"key": "total", "label": "Total", "type": "number", "value": "1190.5"},
    ]


def test_semantic_search_tracks_field_values_and_manual_corrections(api: Api) -> None:
    _extracted_d1(api)
    d1 = api.documents["D1"].id
    keywords = "RE-4711\n1190.5\n2024-03-01\nMuster GmbH"
    assert api.embedder.calls[-1] == [keywords]

    def matches(value: str) -> list[str]:
        api.embedder.aliases["supplier invoice"] = value
        return _hit_names(_search(api, query="supplier invoice", filters={"match": ["semantic"]}))

    assert matches(keywords) == ["Rahmenvertrag.pdf"]
    path = f"{_extraction_path(d1)}/values/number"
    _ok(api.client.put(path, json={"value": "RE-2"}, headers=api.headers("bob")))
    corrected = keywords.replace("RE-4711", "RE-2")
    assert matches(keywords) == []
    assert matches(corrected) == ["Rahmenvertrag.pdf"]
    _ok(_set_template(api, d1, None))
    assert matches(corrected) == []
