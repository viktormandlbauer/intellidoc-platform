"""Extraction templates, value conversion and extraction state (US-20..22, ADR-0019)."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from intellidoc_platform.domain.documents import Recovery
from intellidoc_platform.domain.errors import InvalidValue
from intellidoc_platform.domain.extraction import (
    SOURCE_TEXT_MAX_LENGTH,
    Extraction,
    ExtractionStatus,
    FieldValue,
    InvalidModelResponse,
    PageText,
    Template,
    TemplateField,
    convert,
    extraction_request,
    fields_chunk_text,
    format_value,
    manual_value,
    merge_values,
    outdated,
    parse_response,
    response_schema,
    template_field,
    template_fields,
    template_name,
)
from intellidoc_platform.domain.fields import FieldType

NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)


def invoice() -> Template:
    return Template(
        id=uuid4(),
        repository_id=None,
        name="Invoice",
        description="Supplier invoices",
        fields=(
            template_field("number", "Invoice number", FieldType.TEXT),
            template_field("total", "Total", FieldType.NUMBER, instruction="Including VAT"),
            template_field("issued", "Issue date", FieldType.DATE),
            template_field("currency", "Currency", FieldType.CHOICE, choices=["EUR", "USD"]),
        ),
        created_at=NOW,
        updated_at=NOW,
    )


def spec(template: Template, key: str) -> TemplateField:
    found = template.field(key)
    assert found is not None
    return found


# --- REQ-EXT-1: templates ---------------------------------------------------------------------


@pytest.mark.parametrize("key", ["number", "a", "vat_rate_2", "a" * 40])
def test_valid_field_keys(key: str) -> None:
    assert template_field(key, "Label", FieldType.TEXT).key == key


@pytest.mark.parametrize("key", ["", "Number", "1st", "_a", "a-b", "a" * 41, "größe"])
def test_invalid_field_keys(key: str) -> None:
    with pytest.raises(InvalidValue, match="key"):
        template_field(key, "Label", FieldType.TEXT)


def test_choices_only_and_always_for_choice_fields() -> None:
    with pytest.raises(InvalidValue, match="1 to 50 choices"):
        template_field("c", "C", FieldType.CHOICE)
    with pytest.raises(InvalidValue, match="Only choice fields"):
        template_field("t", "T", FieldType.TEXT, choices=["a"])
    with pytest.raises(InvalidValue, match="differ"):
        template_field("c", "C", FieldType.CHOICE, choices=["EUR", "eur"])
    assert template_field("c", "C", FieldType.CHOICE, choices=[" EUR "]).choices == ("EUR",)


def test_blank_instruction_is_none_and_labels_are_trimmed() -> None:
    field = template_field("t", "  Label ", FieldType.TEXT, instruction="  ")
    assert field.label == "Label"
    assert field.instruction is None


def test_template_has_1_to_30_fields_with_distinct_keys() -> None:
    one = template_field("a", "A", FieldType.TEXT)
    with pytest.raises(InvalidValue, match="1 to 30"):
        template_fields([])
    with pytest.raises(InvalidValue, match="1 to 30"):
        template_fields([template_field(f"f{i}", "F", FieldType.TEXT) for i in range(31)])
    with pytest.raises(InvalidValue, match="differ"):
        template_fields([one, one])


@pytest.mark.parametrize("name", ["", "   ", "x" * 101, "a\nb"])
def test_invalid_template_names(name: str) -> None:
    with pytest.raises(InvalidValue):
        template_name(name)


# --- REQ-EXT-2: changes -----------------------------------------------------------------------


def test_change_increases_version_and_returns_removed_keys() -> None:
    template = invoice()
    later = NOW + timedelta(hours=1)

    removed = template.change(
        name="Rechnung",
        description=None,
        fields=[
            template_field("number", "Rechnungsnummer", FieldType.TEXT),
            template_field("currency", "Währung", FieldType.CHOICE, choices=["EUR", "USD", "CHF"]),
            template_field("vendor", "Vendor", FieldType.TEXT),
        ],
        now=later,
    )

    assert removed == ["total", "issued"]
    assert template.version == 2
    assert template.updated_at == later
    assert template.name == "Rechnung"
    assert [f.key for f in template.fields] == ["number", "currency", "vendor"]


def test_change_keeps_type_and_choices() -> None:
    template = invoice()
    with pytest.raises(InvalidValue, match="type"):
        template.change(
            name="Invoice",
            description=None,
            fields=[template_field("total", "Total", FieldType.TEXT)],
            now=NOW,
        )
    with pytest.raises(InvalidValue, match="cannot be removed"):
        template.change(
            name="Invoice",
            description=None,
            fields=[template_field("currency", "C", FieldType.CHOICE, choices=["eur"])],
            now=NOW,
        )
    assert template.version == 1


def test_outdated_after_a_change() -> None:
    template = invoice()
    extraction = Extraction(uuid4(), template.id, template_version=1)
    assert not outdated(extraction, template)
    template.change(name="Invoice", description=None, fields=template.fields, now=NOW)
    assert outdated(extraction, template)
    assert not outdated(Extraction(uuid4(), template.id), template)


# --- REQ-EXT-6, REQ-EXT-9: values -------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (1234.5, Decimal("1234.5")),
        (7, Decimal(7)),
        ("1.234,56", Decimal("1234.56")),
        ("1,234.56", Decimal("1234.56")),
        ("12,50", Decimal("12.50")),
        ("1\u00a0234", Decimal(1234)),
        ("-3.5", Decimal("-3.5")),
        ("EUR 12", None),
        ("NaN", None),
        (True, None),
        ("1" * 19, None),
    ],
)
def test_convert_numbers(raw: object, expected: Decimal | None) -> None:
    assert convert(spec(invoice(), "total"), raw) == expected


def test_convert_text_dates_and_choices() -> None:
    template = invoice()
    assert convert(spec(template, "number"), "  RE   2024-117 ") == "RE 2024-117"
    assert convert(spec(template, "number"), 117) == "117"
    assert convert(spec(template, "number"), "") is None
    assert convert(spec(template, "number"), "x" * 1001) is None
    assert convert(spec(template, "issued"), "2024-03-01") == date(2024, 3, 1)
    assert convert(spec(template, "issued"), "01.03.2024") is None
    assert convert(spec(template, "currency"), "usd") == "USD"
    assert convert(spec(template, "currency"), "CHF") is None
    assert convert(spec(template, "currency"), None) is None


def test_manual_value_rejects_what_does_not_fit() -> None:
    template = invoice()
    assert manual_value(spec(template, "total"), "99.90") == Decimal("99.90")
    with pytest.raises(InvalidValue, match="a date"):
        manual_value(spec(template, "issued"), "tomorrow")
    with pytest.raises(InvalidValue, match="choices"):
        manual_value(spec(template, "currency"), "CHF")


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Decimal("1234.500"), "1234.5"),
        (Decimal("1E+3"), "1000"),
        (Decimal("-0"), "0"),
        (date(2024, 3, 1), "2024-03-01"),
        ("RE-1", "RE-1"),
    ],
)
def test_format_value(value: Decimal | date | str, text: str) -> None:
    assert format_value(value) == text


def test_merge_keeps_manual_values_and_drops_unknown_keys() -> None:
    template = invoice()
    existing = [
        FieldValue("number", FieldType.TEXT, "RE-1 (corrected)", manual=True),
        FieldValue("total", FieldType.NUMBER, Decimal(1), page=1),
        FieldValue("gone", FieldType.TEXT, "x", manual=True),
    ]
    extracted = [
        FieldValue("total", FieldType.NUMBER, Decimal(2), page=2),
        FieldValue("number", FieldType.TEXT, "RE-1", page=1),
        FieldValue("issued", FieldType.DATE, date(2024, 1, 2), page=1),
    ]

    merged = merge_values(template, extracted, existing)

    assert merged == [
        FieldValue("number", FieldType.TEXT, "RE-1 (corrected)", manual=True),
        FieldValue("total", FieldType.NUMBER, Decimal(2), page=2),
        FieldValue("issued", FieldType.DATE, date(2024, 1, 2), page=1),
    ]


def test_fields_chunk_text_lists_labels_and_values() -> None:
    template = invoice()
    values = [
        FieldValue("number", FieldType.TEXT, "RE-1"),
        FieldValue("total", FieldType.NUMBER, Decimal("1190.00")),
    ]
    assert fields_chunk_text(template, values) == "Invoice\nInvoice number: RE-1\nTotal: 1190"
    assert fields_chunk_text(template, []) is None


# --- REQ-EXT-6: prompt and response -----------------------------------------------------------


def test_request_names_fields_and_cuts_the_text_to_the_budget() -> None:
    template = invoice()
    pages = [PageText(1, "a" * 6), PageText(2, "b" * 6), PageText(3, "c" * 6)]

    request = extraction_request(template, pages, text_budget=10)

    assert request.pages == {1: "a" * 6, 2: "b" * 4}
    assert '- "total": Total (number). Including VAT' in request.prompt.user
    assert '- "currency": Currency (one of "EUR", "USD")' in request.prompt.user
    assert "[Page 2]\nbbbb" in request.prompt.user
    assert "[Page 3]" not in request.prompt.user
    assert request.prompt.passages == ()
    assert request.schema == response_schema(template)


def test_response_schema_requires_every_field() -> None:
    schema = response_schema(invoice())
    assert schema["required"] == ["number", "total", "issued", "currency"]
    assert schema["properties"]["currency"]["properties"]["value"] == {"enum": ["EUR", "USD", None]}
    assert schema["additionalProperties"] is False
    total = schema["properties"]["total"]
    assert list(total["properties"]) == ["source", "value", "page"]
    assert total["required"] == ["source", "value", "page"]


def test_parse_response_converts_and_drops_what_does_not_fit() -> None:
    template = invoice()
    content = json.dumps(
        {
            "number": {"value": "RE-1", "page": 1},
            "total": {"value": "1.190,00", "page": 9},
            "issued": {"value": "soon", "page": 1},
            "currency": "eur",
        }
    )

    values = parse_response(template, content, {1: "", 2: ""})

    assert values == [
        FieldValue("number", FieldType.TEXT, "RE-1", page=1),
        FieldValue("total", FieldType.NUMBER, Decimal("1190.00"), page=None),
        FieldValue("currency", FieldType.CHOICE, "EUR", page=None),
    ]


@pytest.mark.parametrize("content", ["not json", "[1, 2]"])
def test_parse_response_needs_a_json_object(content: str) -> None:
    with pytest.raises(InvalidModelResponse):
        parse_response(invoice(), content, {})


def test_parse_response_keeps_a_source_text_only_if_it_is_in_the_text_sent() -> None:
    template = invoice()
    pages = {1: "Rechnung RE-4711\nvom 1. März\n2024", 2: "Gesamtbetrag 1.190,00 €"}
    content = json.dumps(
        {
            "number": {"source": " RE-4711 ", "value": "RE-4711", "page": 1},
            "total": {"source": "1.190,00  €", "value": 1190, "page": 1},
            "issued": {"source": "1. März 2024", "value": "2024-03-01", "page": None},
            "currency": {"source": "EUR", "value": "EUR", "page": 2},
        }
    )

    values = parse_response(template, content, pages)

    assert values == [
        # Quoted as written: kept, whitespace collapsed.
        FieldValue("number", FieldType.TEXT, "RE-4711", page=1, source_text="RE-4711"),
        # On another page than the model named: the page is where the text is.
        FieldValue("total", FieldType.NUMBER, Decimal(1190), page=2, source_text="1.190,00 €"),
        # Across a line break, without a page: found, with its page.
        FieldValue("issued", FieldType.DATE, date(2024, 3, 1), page=1, source_text="1. März 2024"),
        # Not in the text: dropped, the value and page stay.
        FieldValue("currency", FieldType.CHOICE, "EUR", page=2),
    ]


@pytest.mark.parametrize("source", [None, 7, "", "   ", "x" * (SOURCE_TEXT_MAX_LENGTH + 1)])
def test_parse_response_ignores_sources_that_are_no_short_text(source: object) -> None:
    content = json.dumps({"number": {"source": source, "value": "x" * 101, "page": 1}})

    values = parse_response(invoice(), content, {1: "x" * 101})

    assert values == [FieldValue("number", FieldType.TEXT, "x" * 101, page=1)]


# --- REQ-EXT-6: state -------------------------------------------------------------------------


def test_extraction_lifecycle_is_fenced_by_generation_and_attempt() -> None:
    extraction = Extraction(uuid4(), uuid4())
    generation = extraction.queue()

    assert not extraction.claim(generation + 1, NOW)
    assert extraction.claim(generation, NOW)
    assert extraction.status is ExtractionStatus.EXTRACTING
    assert not extraction.claim(generation, NOW)
    assert not extraction.complete(extraction.attempt + 1, 1, NOW)
    assert extraction.complete(extraction.attempt, 3, NOW)
    assert extraction.status is ExtractionStatus.EXTRACTED
    assert extraction.template_version == 3
    assert extraction.extracted_at == NOW


def test_failure_and_undelivered_job() -> None:
    extraction = Extraction(uuid4(), uuid4())
    generation = extraction.queue()
    assert not extraction.fail_undelivered(generation - 1)
    assert extraction.fail_undelivered(generation)
    assert extraction.status is ExtractionStatus.FAILED
    assert extraction.error_message

    generation = extraction.queue()
    assert extraction.error_message is None
    extraction.claim(generation, NOW)
    assert extraction.fail(extraction.attempt, "x" * 5000)
    assert extraction.error_message is not None
    assert len(extraction.error_message) < 5000


def test_recovery_requeues_until_the_limit() -> None:
    extraction = Extraction(uuid4(), uuid4())
    lease = timedelta(minutes=6)
    extraction.claim(extraction.queue(), NOW)

    assert extraction.recover(NOW + lease / 2, lease, 1) is Recovery.NOT_DUE
    assert extraction.recover(NOW + lease, lease, 1) is Recovery.REQUEUED
    assert extraction.status is ExtractionStatus.PENDING
    assert extraction.recovery_count == 1

    extraction.claim(extraction.enqueue_generation, NOW)
    assert extraction.recover(NOW + lease, lease, 1) is Recovery.FAILED
    assert extraction.status is ExtractionStatus.FAILED
