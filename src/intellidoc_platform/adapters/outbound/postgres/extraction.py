"""Extraction templates, document extractions and field values in PostgreSQL (ADR-0019)."""

from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Connection,
    Insert,
    Row,
    Update,
    delete,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from intellidoc_platform.adapters.outbound.postgres.tables import (
    TEMPLATE_NAME_UNIQUE_INDEX,
    document_extractions,
    extraction_templates,
    field_values,
    repositories,
    repository_templates,
)
from intellidoc_platform.domain.extraction import (
    Extraction,
    ExtractionStatus,
    FieldValue,
    Template,
    TemplateField,
    TemplateNameTaken,
)
from intellidoc_platform.domain.fields import FieldType


def _utc(value: datetime | None) -> datetime | None:
    return value.astimezone(UTC) if value is not None else None


def _fields_json(fields: Sequence[TemplateField]) -> list[dict[str, Any]]:
    return [
        {
            "key": f.key,
            "label": f.label,
            "type": f.type.value,
            "choices": list(f.choices),
            "instruction": f.instruction,
        }
        for f in fields
    ]


def _to_fields(data: list[dict[str, Any]]) -> tuple[TemplateField, ...]:
    return tuple(
        TemplateField(
            key=item["key"],
            label=item["label"],
            type=FieldType(item["type"]),
            choices=tuple(item.get("choices") or ()),
            instruction=item.get("instruction"),
        )
        for item in data
    )


def _to_template(row: Row[*tuple[object, ...]]) -> Template:
    created_at = _utc(row.created_at)
    updated_at = _utc(row.updated_at)
    assert created_at is not None  # noqa: S101  # NOT NULL column
    assert updated_at is not None  # noqa: S101  # NOT NULL column
    return Template(
        id=row.id,
        repository_id=row.repository_id,
        name=row.name,
        description=row.description,
        fields=_to_fields(row.fields),
        created_at=created_at,
        updated_at=updated_at,
        version=row.version,
        active=row.active,
    )


def _template_values(template: Template) -> dict[str, object]:
    return {
        "repository_id": template.repository_id,
        "name": template.name,
        "description": template.description,
        "fields": _fields_json(template.fields),
        "version": template.version,
        "active": template.active,
        "created_at": template.created_at,
        "updated_at": template.updated_at,
    }


_ORDER = (func.lower(extraction_templates.c.name), extraction_templates.c.id)


class PostgresTemplateRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def get(self, template_id: UUID, *, for_update: bool = False) -> Template | None:
        query = select(extraction_templates).where(extraction_templates.c.id == template_id)
        if for_update:
            query = query.with_for_update()
        row = self._connection.execute(query).one_or_none()
        return _to_template(row) if row else None

    def get_many(self, template_ids: Collection[UUID]) -> dict[UUID, Template]:
        if not template_ids:
            return {}
        query = select(extraction_templates).where(
            extraction_templates.c.id.in_(list(template_ids))
        )
        return {row.id: _to_template(row) for row in self._connection.execute(query)}

    def add(self, template: Template) -> None:
        self._write(
            insert(extraction_templates).values(id=template.id, **_template_values(template))
        )

    def update(self, template: Template) -> None:
        self._write(
            update(extraction_templates)
            .where(extraction_templates.c.id == template.id)
            .values(**_template_values(template))
        )

    def list_global(self) -> list[Template]:
        query = (
            select(extraction_templates)
            .where(
                extraction_templates.c.repository_id.is_(None),
                extraction_templates.c.active,
            )
            .order_by(*_ORDER)
        )
        return [_to_template(row) for row in self._connection.execute(query)]

    def list_available(self, repository_id: UUID) -> list[Template]:
        enabled = select(repository_templates.c.template_id).where(
            repository_templates.c.repository_id == repository_id
        )
        query = (
            select(extraction_templates)
            .where(
                extraction_templates.c.active,
                or_(
                    extraction_templates.c.repository_id == repository_id,
                    (extraction_templates.c.repository_id.is_(None))
                    & extraction_templates.c.id.in_(enabled),
                ),
            )
            .order_by(*_ORDER)
        )
        return [_to_template(row) for row in self._connection.execute(query)]

    def enabled_ids(self, repository_id: UUID) -> set[UUID]:
        query = select(repository_templates.c.template_id).where(
            repository_templates.c.repository_id == repository_id
        )
        return set(self._connection.execute(query).scalars())

    def enable(self, repository_id: UUID, template_id: UUID) -> None:
        self._connection.execute(
            pg_insert(repository_templates)
            .values(repository_id=repository_id, template_id=template_id)
            .on_conflict_do_nothing()
        )

    def disable(self, repository_id: UUID, template_id: UUID) -> None:
        self._connection.execute(
            delete(repository_templates).where(
                repository_templates.c.repository_id == repository_id,
                repository_templates.c.template_id == template_id,
            )
        )

    def clear_default(self, template_id: UUID, *, repository_id: UUID | None = None) -> None:
        statement = (
            update(repositories)
            .where(repositories.c.default_template_id == template_id)
            .values(default_template_id=None)
        )
        if repository_id is not None:
            statement = statement.where(repositories.c.id == repository_id)
        self._connection.execute(statement)

    def _write(self, statement: Insert | Update) -> None:
        try:
            # A savepoint keeps the transaction usable after a unique violation.
            with self._connection.begin_nested():
                self._connection.execute(statement)
        except IntegrityError as error:
            if TEMPLATE_NAME_UNIQUE_INDEX in str(error.orig):
                raise TemplateNameTaken() from None
            raise


def _extraction_values(extraction: Extraction) -> dict[str, object]:
    return {
        "template_id": extraction.template_id,
        "template_version": extraction.template_version,
        "status": extraction.status.value,
        "enqueue_generation": extraction.enqueue_generation,
        "attempt": extraction.attempt,
        "recovery_count": extraction.recovery_count,
        "started_at": extraction.started_at,
        "error_message": extraction.error_message,
        "extracted_at": extraction.extracted_at,
    }


def _to_extraction(row: Row[*tuple[object, ...]]) -> Extraction:
    return Extraction(
        document_id=row.document_id,
        template_id=row.template_id,
        status=ExtractionStatus(row.status),
        template_version=row.template_version,
        enqueue_generation=row.enqueue_generation,
        attempt=row.attempt,
        recovery_count=row.recovery_count,
        started_at=_utc(row.started_at),
        error_message=row.error_message,
        extracted_at=_utc(row.extracted_at),
    )


def _value_columns(value: FieldValue) -> dict[str, object]:
    columns: dict[str, object] = {"value_text": None, "value_number": None, "value_date": None}
    match value.type:
        case FieldType.TEXT | FieldType.CHOICE:
            columns["value_text"] = value.value
        case FieldType.NUMBER:
            columns["value_number"] = value.value
        case FieldType.DATE:
            columns["value_date"] = value.value
    return columns


def to_field_value(row: Row[*tuple[object, ...]]) -> FieldValue:
    """A ``field_values`` row as a value; also used by the search index for hits."""
    field_type = FieldType(row.field_type)
    match field_type:
        case FieldType.TEXT | FieldType.CHOICE:
            value: object = row.value_text
        case FieldType.NUMBER:
            value = Decimal(row.value_number)
        case FieldType.DATE:
            value = row.value_date
    return FieldValue(
        key=row.field_key,
        type=field_type,
        value=value,  # type: ignore[arg-type]  # one of str, Decimal, date by the check
        page=row.page,
        manual=row.manual,
        source_text=row.source_text,
    )


class PostgresExtractionRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def get(self, document_id: UUID, *, for_update: bool = False) -> Extraction | None:
        query = select(document_extractions).where(
            document_extractions.c.document_id == document_id
        )
        if for_update:
            query = query.with_for_update()
        row = self._connection.execute(query).one_or_none()
        return _to_extraction(row) if row else None

    def save(self, extraction: Extraction) -> None:
        values = _extraction_values(extraction)
        statement = pg_insert(document_extractions).values(
            document_id=extraction.document_id, **values
        )
        self._connection.execute(
            statement.on_conflict_do_update(
                index_elements=[document_extractions.c.document_id], set_=values
            )
        )

    def delete(self, document_id: UUID) -> None:
        self._connection.execute(
            delete(field_values).where(field_values.c.document_id == document_id)
        )
        self._connection.execute(
            delete(document_extractions).where(document_extractions.c.document_id == document_id)
        )

    def list_lease_expired(self, started_before: datetime, *, limit: int) -> list[UUID]:
        query = (
            select(document_extractions.c.document_id)
            .where(
                document_extractions.c.status == ExtractionStatus.EXTRACTING.value,
                document_extractions.c.started_at <= started_before,
            )
            .order_by(document_extractions.c.started_at, document_extractions.c.document_id)
            .limit(limit)
        )
        return list(self._connection.execute(query).scalars())

    def values(self, document_id: UUID) -> list[FieldValue]:
        query = (
            select(field_values)
            .where(field_values.c.document_id == document_id)
            .order_by(field_values.c.field_key)
        )
        return [to_field_value(row) for row in self._connection.execute(query)]

    def replace_values(
        self, document_id: UUID, template_id: UUID, values: Sequence[FieldValue]
    ) -> None:
        self._connection.execute(
            delete(field_values).where(field_values.c.document_id == document_id)
        )
        if not values:
            return
        self._connection.execute(
            insert(field_values),
            [
                {
                    "document_id": document_id,
                    "field_key": value.key,
                    "template_id": template_id,
                    "field_type": value.type.value,
                    "page": value.page,
                    "manual": value.manual,
                    "source_text": value.source_text,
                    **_value_columns(value),
                }
                for value in values
            ],
        )

    def delete_values_of_fields(self, template_id: UUID, keys: Collection[str]) -> None:
        if not keys:
            return
        self._connection.execute(
            delete(field_values).where(
                field_values.c.template_id == template_id,
                field_values.c.field_key.in_(list(keys)),
            )
        )
