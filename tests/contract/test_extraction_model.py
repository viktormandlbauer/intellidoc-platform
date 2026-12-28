"""Contract of the ExtractionModel port (ADR-0019, rule 4; ADR-0021): the recording model and an
OpenAI-compatible service with structured output.

The service variant runs against the answer model service of the AnswerModel suite (the local
llama.cpp server, or an external provider with INTELLIDOC_TEST_ANSWER_MODEL and _API_KEY), so a
provider and model count as supported for extraction only if they pass this suite (ADR-0021). In
CI the small model checks the protocol and the schema, not value quality (NFR-10).
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import SecretStr

from intellidoc_platform.adapters.outbound.answer.openai_chat import OpenAiChatModel
from intellidoc_platform.adapters.outbound.memory.extraction import RecordingExtractionModel
from intellidoc_platform.application.ports import ExtractionModel, ExtractionModelFailed
from intellidoc_platform.domain.extraction import (
    PageText,
    Template,
    extraction_request,
    parse_response,
    template_field,
)
from intellidoc_platform.domain.fields import FieldType

TIMEOUT = 120.0
MAX_TOKENS = 1024
NOW = datetime(2026, 12, 9, tzinfo=UTC)
INVOICE = Template(
    id=uuid4(),
    repository_id=None,
    name="Invoice",
    description="Supplier invoices",
    fields=(
        template_field("number", "Invoice number", FieldType.TEXT),
        template_field("total", "Total", FieldType.NUMBER, instruction="Including VAT"),
        template_field("issued", "Issue date", FieldType.DATE),
        template_field(
            "vendor", "Vendor", FieldType.CHOICE, choices=["Muster GmbH", "Beispiel AG"]
        ),
    ),
    created_at=NOW,
    updated_at=NOW,
)
PAGES = [
    PageText(1, "Muster GmbH, Hauptstraße 1, 10115 Berlin. Rechnung Nr. RE-4711 vom 1. März 2024."),
    PageText(2, "Positionen: Wartung 1.000,00 €. Gesamtbetrag inkl. MwSt.: 1.190,00 €."),
]
REQUEST = extraction_request(INVOICE, PAGES)


@pytest.fixture(
    params=["memory", pytest.param("service", marks=pytest.mark.answer_model_service)],
)
def model(request: pytest.FixtureRequest) -> Iterator[ExtractionModel]:
    if request.param == "memory":
        yield RecordingExtractionModel(
            lambda _: {
                "number": {"source": "RE-4711", "value": "RE-4711", "page": 1},
                "total": {"source": "1.190,00 €", "value": 1190.0, "page": 2},
                "issued": {"source": "1. März 2024", "value": "2024-03-01", "page": 1},
                "vendor": {"source": "Muster GmbH", "value": "Muster GmbH", "page": 1},
            }
        )
        return
    url: str = request.getfixturevalue("answer_model_url")
    name: str = request.getfixturevalue("answer_model_name")
    api_key: SecretStr | None = request.getfixturevalue("answer_model_api_key")
    client = OpenAiChatModel(url, model=name, api_key=api_key)
    yield client
    client.close()


def test_the_answer_is_a_json_object_with_every_field(model: ExtractionModel) -> None:
    content = model.extract(REQUEST.prompt, REQUEST.schema, max_tokens=MAX_TOKENS, timeout=TIMEOUT)

    data = json.loads(content)
    assert isinstance(data, dict)
    assert {spec.key for spec in INVOICE.fields} <= set(data)


def test_the_answer_parses_into_typed_values_of_the_pages_sent(model: ExtractionModel) -> None:
    content = model.extract(REQUEST.prompt, REQUEST.schema, max_tokens=MAX_TOKENS, timeout=TIMEOUT)

    values = parse_response(INVOICE, content, REQUEST.pages)

    for value in values:
        assert value.page is None or value.page in REQUEST.pages


def test_a_model_that_does_not_answer_in_time_raises(model: ExtractionModel) -> None:
    if isinstance(model, RecordingExtractionModel):
        model.available = False
    with pytest.raises(ExtractionModelFailed):
        model.extract(REQUEST.prompt, REQUEST.schema, max_tokens=MAX_TOKENS, timeout=0.001)
