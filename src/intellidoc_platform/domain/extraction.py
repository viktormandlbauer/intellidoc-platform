"""Extraction templates, extracted values and the extraction state (US-20..22, REQ-EXT-1..9,
ADR-0019).

A template is a named list of typed fields, global or of one repository. A document with a
template gets its fields filled by the local language model after it is indexed; each value is
converted to its field's type, and a manually set value is kept until it is cleared.

The extraction state follows the processing state of ADR-0007: an enqueue generation that
outbox jobs carry, an attempt that fences the writes of a claimed job, a lease for the recovery
sweep and a status for the dead-letter consumer.
"""

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any
from uuid import UUID

from intellidoc_platform.domain.answers import Prompt
from intellidoc_platform.domain.documents import (
    ERROR_MESSAGE_MAX_LENGTH,
    INTERRUPTED_MESSAGE,
    UNDELIVERABLE_MESSAGE,
    Recovery,
)
from intellidoc_platform.domain.errors import Conflict, InvalidValue
from intellidoc_platform.domain.fields import FieldType, Value

TEMPLATE_NAME_MAX_LENGTH = 100
TEMPLATE_DESCRIPTION_MAX_LENGTH = 500
TEMPLATE_MAX_FIELDS = 30
FIELD_LABEL_MAX_LENGTH = 100
FIELD_INSTRUCTION_MAX_LENGTH = 500
FIELD_MAX_CHOICES = 50
CHOICE_MAX_LENGTH = 100
TEXT_VALUE_MAX_LENGTH = 1000
SOURCE_TEXT_MAX_LENGTH = 100
"""Characters of the text a value is written as in the document; longer quotes are dropped."""
NUMBER_MAX_DIGITS = 18
"""Digits before the decimal point; larger numbers are not stored (``numeric`` has room)."""
_KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")

DEFAULT_TEXT_BUDGET = 10_000
"""Characters of document text sent to the model (ADR-0019, rule 4); about the first pages."""
DEFAULT_EXTRACTION_MAX_TOKENS = 1024


class TemplateNameTaken(Conflict):
    """Another active template of the same scope has this name (case-insensitive, REQ-EXT-1)."""

    code = "template_name_taken"

    def __init__(self) -> None:
        super().__init__("An active template with this name already exists.")


def _text(value: str, what: str, max_length: int, *, minimum: int = 1) -> str:
    stripped = value.strip()
    if not minimum <= len(stripped) <= max_length:
        raise InvalidValue(f"{what} has {minimum} to {max_length} characters.")
    if any(unicodedata.category(c).startswith("C") for c in stripped):
        raise InvalidValue(f"{what} contains no control characters.")
    return stripped


@dataclass(frozen=True)
class TemplateField:
    """One field of a template (REQ-EXT-1). Created through ``template_field``."""

    key: str
    label: str
    type: FieldType
    choices: tuple[str, ...] = ()
    instruction: str | None = None


def template_field(
    key: str,
    label: str,
    type_: FieldType,
    *,
    choices: Sequence[str] = (),
    instruction: str | None = None,
) -> TemplateField:
    """A checked field: key pattern, label, choices only and always for ``choice`` fields."""
    if not _KEY.fullmatch(key):
        raise InvalidValue(
            "A field key starts with a lowercase letter, followed by up to 39 lowercase "
            "letters, digits or underscores."
        )
    checked_label = _text(label, "A field label", FIELD_LABEL_MAX_LENGTH)
    checked_instruction = None
    if instruction is not None and instruction.strip():
        checked_instruction = _text(
            instruction, "A field instruction", FIELD_INSTRUCTION_MAX_LENGTH
        )
    if type_ is FieldType.CHOICE:
        if not 1 <= len(choices) <= FIELD_MAX_CHOICES:
            raise InvalidValue(f"A choice field has 1 to {FIELD_MAX_CHOICES} choices.")
        checked = tuple(_text(choice, "A choice", CHOICE_MAX_LENGTH) for choice in choices)
        if len({choice.casefold() for choice in checked}) != len(checked):
            raise InvalidValue("The choices of a field differ (case-insensitive).")
    elif choices:
        raise InvalidValue("Only choice fields have choices.")
    else:
        checked = ()
    return TemplateField(key, checked_label, type_, checked, checked_instruction)


def template_name(value: str) -> str:
    return _text(value, "A template name", TEMPLATE_NAME_MAX_LENGTH)


def template_description(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    return _text(value, "A template description", TEMPLATE_DESCRIPTION_MAX_LENGTH)


def template_fields(fields: Sequence[TemplateField]) -> tuple[TemplateField, ...]:
    if not 1 <= len(fields) <= TEMPLATE_MAX_FIELDS:
        raise InvalidValue(f"A template has 1 to {TEMPLATE_MAX_FIELDS} fields.")
    if len({f.key for f in fields}) != len(fields):
        raise InvalidValue("The field keys of a template differ.")
    return tuple(fields)


@dataclass
class Template:
    """An extraction template (ERD ``EXTRACTION_TEMPLATE``); never physically deleted.

    ``repository_id`` is ``None`` for a global template.
    """

    id: UUID
    repository_id: UUID | None
    name: str
    description: str | None
    fields: tuple[TemplateField, ...]
    created_at: datetime
    updated_at: datetime
    version: int = 1
    active: bool = True

    @property
    def is_global(self) -> bool:
        return self.repository_id is None

    def field(self, key: str) -> TemplateField | None:
        return next((f for f in self.fields if f.key == key), None)

    def change(
        self,
        *,
        name: str,
        description: str | None,
        fields: Sequence[TemplateField],
        now: datetime,
    ) -> list[str]:
        """Apply a change (REQ-EXT-2) and return the keys of the removed fields.

        A kept field keeps its type and all its choices; labels, instructions, added choices and
        fields may change. Every change increases the version.
        """
        checked = template_fields(fields)
        for new in checked:
            old = self.field(new.key)
            if old is None:
                continue
            if old.type is not new.type:
                raise InvalidValue(f"The type of field '{new.key}' cannot be changed.")
            kept = {choice.casefold() for choice in new.choices}
            if any(choice.casefold() not in kept for choice in old.choices):
                raise InvalidValue(f"Choices of field '{new.key}' cannot be removed.")
        new_keys = {f.key for f in checked}
        removed = [f.key for f in self.fields if f.key not in new_keys]
        self.name = template_name(name)
        self.description = template_description(description)
        self.fields = checked
        self.version += 1
        self.updated_at = now
        return removed


# --- Values -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldValue:
    """The value of one field of a document (ERD ``FIELD_VALUE``).

    ``source_text`` is the value as it is written on ``page``, so a viewer can highlight it
    (ADR-0019, rule 5); a manual value has none.
    """

    key: str
    type: FieldType
    value: Value
    page: int | None = None
    manual: bool = False
    source_text: str | None = None


def _decimal(raw: object) -> Decimal | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int | float | Decimal):
        number = Decimal(str(raw))
    elif isinstance(raw, str):
        cleaned = re.sub(r"\s", "", raw)  # \s includes no-break spaces
        if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", cleaned):  # 1.234,56
            cleaned = cleaned.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", cleaned):  # 1,234.56
            cleaned = cleaned.replace(",", "")
        elif re.fullmatch(r"-?\d+,\d+", cleaned):  # 12,50
            cleaned = cleaned.replace(",", ".")
        try:
            number = Decimal(cleaned)
        except InvalidOperation:
            return None
    else:
        return None
    if not number.is_finite():
        return None
    if number.adjusted() >= NUMBER_MAX_DIGITS:
        return None
    return number


def convert(spec: TemplateField, raw: object) -> Value | None:
    """``raw`` as a value of the field's type, or ``None`` if it does not fit (REQ-EXT-6)."""
    if raw is None:
        return None
    match spec.type:
        case FieldType.TEXT:
            if isinstance(raw, bool) or not isinstance(raw, str | int | float | Decimal):
                return None
            text = " ".join(str(raw).split())
            if not text or len(text) > TEXT_VALUE_MAX_LENGTH:
                return None
            return text
        case FieldType.NUMBER:
            return _decimal(raw)
        case FieldType.DATE:
            if not isinstance(raw, str):
                return None
            try:
                return date.fromisoformat(raw.strip())
            except ValueError:
                return None
        case FieldType.CHOICE:
            if not isinstance(raw, str):
                return None
            wanted = raw.strip().casefold()
            return next((c for c in spec.choices if c.casefold() == wanted), None)


def manual_value(spec: TemplateField, raw: object) -> Value:
    """A value set by a user (REQ-EXT-9); raises ``InvalidValue`` if it does not fit."""
    value = convert(spec, raw)
    if value is None:
        expected = {
            FieldType.TEXT: f"a text of 1 to {TEXT_VALUE_MAX_LENGTH} characters",
            FieldType.NUMBER: "a number",
            FieldType.DATE: "a date (YYYY-MM-DD)",
            FieldType.CHOICE: "one of the field's choices",
        }[spec.type]
        raise InvalidValue(f"The value of field '{spec.key}' must be {expected}.")
    return value


def format_value(value: Value) -> str:
    """The value as text: numbers without exponent and trailing zeros, dates in ISO format."""
    if isinstance(value, Decimal):
        text = format(value.normalize(), "f")
        return "0" if text in {"-0", ""} else text
    if isinstance(value, date):
        return value.isoformat()
    return value


def merge_values(
    template: Template, extracted: Iterable[FieldValue], existing: Iterable[FieldValue]
) -> list[FieldValue]:
    """The document's values after an extraction: manual values are kept, the rest replaced
    (REQ-EXT-9). Values of keys that are no longer fields of the template are dropped."""
    keys = {f.key for f in template.fields}
    manual = {v.key: v for v in existing if v.manual and v.key in keys}
    merged = dict(manual)
    for value in extracted:
        if value.key in keys and value.key not in manual:
            merged[value.key] = value
    order = {f.key: i for i, f in enumerate(template.fields)}
    return sorted(merged.values(), key=lambda v: order[v.key])


def fields_chunk_text(template: Template, values: Iterable[FieldValue]) -> str | None:
    """The text of the document's ``fields`` chunk (ADR-0019, rule 7), or ``None`` without
    values."""
    labels = {f.key: f.label for f in template.fields}
    lines = [f"{labels[v.key]}: {format_value(v.value)}" for v in values if v.key in labels]
    if not lines:
        return None
    return "\n".join([template.name, *lines])


# --- Model prompt and response ----------------------------------------------------------------


@dataclass(frozen=True)
class PageText:
    """The text of the document's chunks on one page, in document order."""

    page: int
    text: str


@dataclass(frozen=True)
class ExtractionRequest:
    """What is sent to the model: the prompt, the JSON schema of the answer, and per page sent
    the text sent."""

    prompt: Prompt
    schema: dict[str, Any]
    pages: Mapping[int, str]


_SYSTEM = (
    "You extract data from a document for a form. You get the form's fields and the beginning "
    "of the document, split into pages. For every field, give the source, the value the "
    "document states and the page it is on. The source is the shortest text that states the "
    "value, copied exactly as it is written in the document, such as 1.190,00 € or "
    "1. März 2024. Use null for the source, the value and the page if the document does not "
    "state it; never guess or compute a value. Write numbers as plain numbers with a dot as "
    "decimal separator and no currency or thousands separators, dates as YYYY-MM-DD, and for "
    "choice fields exactly one of the given choices. Answer with the JSON object only."
)

_TYPE_HINTS = {
    FieldType.TEXT: "text",
    FieldType.NUMBER: "number",
    FieldType.DATE: "date (YYYY-MM-DD)",
    FieldType.CHOICE: "one of",
}


def _value_schema(spec: TemplateField) -> dict[str, Any]:
    match spec.type:
        case FieldType.TEXT:
            return {"type": ["string", "null"]}
        case FieldType.NUMBER:
            return {"type": ["number", "null"]}
        case FieldType.DATE:
            return {
                "anyOf": [
                    {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    {"type": "null"},
                ]
            }
        case FieldType.CHOICE:
            return {"enum": [*spec.choices, None]}


def response_schema(template: Template) -> dict[str, Any]:
    """The JSON schema of the model's answer: per field key, its source text, value and page.

    The source comes first, so the model copies the text before it converts it to the value.
    """
    return {
        "type": "object",
        "properties": {
            f.key: {
                "type": "object",
                "properties": {
                    "source": {
                        "anyOf": [
                            {"type": "string", "maxLength": SOURCE_TEXT_MAX_LENGTH},
                            {"type": "null"},
                        ]
                    },
                    "value": _value_schema(f),
                    "page": {"type": ["integer", "null"]},
                },
                "required": ["source", "value", "page"],
                "additionalProperties": False,
            }
            for f in template.fields
        },
        "required": [f.key for f in template.fields],
        "additionalProperties": False,
    }


def extraction_request(
    template: Template, pages: Sequence[PageText], *, text_budget: int = DEFAULT_TEXT_BUDGET
) -> ExtractionRequest:
    """The prompt with the template's fields and the document's first pages, cut to
    ``text_budget`` characters of document text (ADR-0019, rule 4)."""
    field_lines = []
    for f in template.fields:
        hint = _TYPE_HINTS[f.type]
        if f.type is FieldType.CHOICE:
            hint += " " + ", ".join(json.dumps(c, ensure_ascii=False) for c in f.choices)
        line = f'- "{f.key}": {f.label} ({hint})'
        if f.instruction:
            line += f". {f.instruction}"
        field_lines.append(line)
    parts: list[str] = []
    sent: dict[int, str] = {}
    remaining = text_budget
    for page in pages:
        if remaining <= 0:
            break
        text = page.text[:remaining]
        remaining -= len(text)
        sent[page.page] = text
        parts.append(f"[Page {page.page}]\n{text}")
    description = f"\n{template.description}" if template.description else ""
    user = (
        f"Form: {template.name}{description}\n\nFields:\n"
        + "\n".join(field_lines)
        + "\n\nDocument:\n"
        + "\n\n".join(parts)
    )
    return ExtractionRequest(
        prompt=Prompt(system=_SYSTEM, user=user, passages=()),
        schema=response_schema(template),
        pages=sent,
    )


class InvalidModelResponse(Exception):
    """The model's answer is not a JSON object."""


def _squashed(text: str) -> str:
    """``text`` without whitespace and case: line breaks and spaces differ between the chunk
    text the model quotes and the text layer of the PDF."""
    return "".join(text.split()).casefold()


def _source_text(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    text = " ".join(raw.split())
    if not text or len(text) > SOURCE_TEXT_MAX_LENGTH:
        return None
    return text


def _locate(
    source: str, page: int | None, pages: Mapping[int, str]
) -> tuple[int | None, str | None]:
    """The page the source is on, preferring the model's page, and the source; the source is
    dropped if it is not in the text sent, so it cannot be made up."""
    needle = _squashed(source)
    candidates = [page] if page is not None else []
    candidates += [p for p in sorted(pages) if p != page]
    for candidate in candidates:
        if needle in _squashed(pages[candidate]):
            return candidate, source
    return page, None


def parse_response(template: Template, content: str, pages: Mapping[int, str]) -> list[FieldValue]:
    """The values of the model's answer, each converted to its type; a value that does not fit
    is left out, a page that was not sent is dropped, and a source text is kept only if it is
    in the text sent, with the page it is on (ADR-0019, rule 5)."""
    try:
        data = json.loads(content)
    except ValueError:
        raise InvalidModelResponse() from None
    if not isinstance(data, dict):
        raise InvalidModelResponse()
    values = []
    for spec in template.fields:
        item = data.get(spec.key)
        raw, page, source = (
            (item.get("value"), item.get("page"), _source_text(item.get("source")))
            if isinstance(item, dict)
            else (item, None, None)
        )
        value = convert(spec, raw)
        if value is None:
            continue
        if isinstance(page, bool) or not isinstance(page, int) or page not in pages:
            page = None
        if source is not None:
            page, source = _locate(source, page, pages)
        values.append(FieldValue(spec.key, spec.type, value, page, source_text=source))
    return values


# --- Extraction state -------------------------------------------------------------------------


class ExtractionStatus(StrEnum):
    PENDING = "pending"
    """Waiting for the document to be indexed, or for a worker."""
    EXTRACTING = "extracting"
    EXTRACTED = "extracted"
    FAILED = "failed"


NO_MODEL_MESSAGE = "no extraction model is configured"
NO_EXTERNAL_MODEL_MESSAGE = "no connection to the external provider is configured for extraction"
NO_PROVIDER_MESSAGE = "the extraction provider cannot be determined"


@dataclass
class Extraction:
    """A document's template and extraction state (ERD ``DOCUMENT_EXTRACTION``).

    ``enqueue_generation`` 0: no extraction job was queued yet (the document is not indexed).
    Each method changes the state only if its precondition holds and returns whether it did; the
    caller holds the row's lock and stores the result.
    """

    document_id: UUID
    template_id: UUID
    status: ExtractionStatus = ExtractionStatus.PENDING
    template_version: int | None = None
    enqueue_generation: int = 0
    attempt: int = 0
    recovery_count: int = 0
    started_at: datetime | None = None
    error_message: str | None = None
    extracted_at: datetime | None = None

    def queue(self) -> int:
        """Ask for a new extraction: ``pending`` with the next generation; return it."""
        self.status = ExtractionStatus.PENDING
        self.enqueue_generation += 1
        self.recovery_count = 0
        self.started_at = None
        self.error_message = None
        return self.enqueue_generation

    def claim(self, enqueue_generation: int, now: datetime) -> bool:
        if self.status is not ExtractionStatus.PENDING:
            return False
        if enqueue_generation != self.enqueue_generation:
            return False
        self.status = ExtractionStatus.EXTRACTING
        self.attempt += 1
        self.started_at = now
        return True

    def holds(self, attempt: int) -> bool:
        return self.status is ExtractionStatus.EXTRACTING and attempt == self.attempt

    def complete(self, attempt: int, template_version: int, now: datetime) -> bool:
        if not self.holds(attempt):
            return False
        self.status = ExtractionStatus.EXTRACTED
        self.template_version = template_version
        self.extracted_at = now
        self.started_at = None
        self.error_message = None
        return True

    def fail(self, attempt: int, message: str) -> bool:
        if not self.holds(attempt):
            return False
        self._fail(message)
        return True

    def fail_undelivered(self, enqueue_generation: int) -> bool:
        if self.status is not ExtractionStatus.PENDING:
            return False
        if enqueue_generation != self.enqueue_generation:
            return False
        self._fail(UNDELIVERABLE_MESSAGE)
        return True

    def lease_expired(self, now: datetime, lease: timedelta) -> bool:
        return (
            self.status is ExtractionStatus.EXTRACTING
            and self.started_at is not None
            and self.started_at + lease <= now
        )

    def recover(self, now: datetime, lease: timedelta, max_recoveries: int) -> Recovery:
        """Reset an extraction whose worker stopped (NFR-7 applied to REQ-EXT-6)."""
        if not self.lease_expired(now, lease):
            return Recovery.NOT_DUE
        if self.recovery_count >= max_recoveries:
            self._fail(INTERRUPTED_MESSAGE)
            return Recovery.FAILED
        recoveries = self.recovery_count + 1
        self.queue()
        self.recovery_count = recoveries
        return Recovery.REQUEUED

    def _fail(self, message: str) -> None:
        self.status = ExtractionStatus.FAILED
        self.started_at = None
        self.error_message = message[:ERROR_MESSAGE_MAX_LENGTH]


def outdated(extraction: Extraction, template: Template) -> bool:
    """Extracted with an earlier version of the template (REQ-EXT-2)."""
    return (
        extraction.template_version is not None and extraction.template_version < template.version
    )


@dataclass(frozen=True)
class TemplateChoice:
    """The template chosen at upload (REQ-EXT-5): a template, explicitly none, or the default."""

    template_id: UUID | None = None
    none: bool = False

    def __post_init__(self) -> None:
        if self.none and self.template_id is not None:
            raise ValueError("A choice is a template or none, not both.")


DEFAULT_TEMPLATE = TemplateChoice()
NO_TEMPLATE = TemplateChoice(none=True)
