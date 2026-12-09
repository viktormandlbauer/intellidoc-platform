"""Contract of the extraction parts of the UnitOfWork: templates, repository templates,
extractions, values, fields chunks and extraction jobs in the outbox (ADR-0019).

Runs against the in-memory and the PostgreSQL adapter.
"""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from intellidoc_platform.adapters.outbound.memory.processing import hash_vector
from intellidoc_platform.application.ports import UnitOfWorkFactory
from intellidoc_platform.domain.documents import (
    FIELDS_CHUNK_SEQ,
    Chunk,
    ChunkKind,
    Document,
    JobKind,
    OutboxJob,
    ProcessingJob,
    ProcessingStatus,
    TextSearchConfig,
)
from intellidoc_platform.domain.extraction import (
    Extraction,
    ExtractionStatus,
    FieldValue,
    Template,
    TemplateNameTaken,
    template_field,
)
from intellidoc_platform.domain.fields import FieldType
from intellidoc_platform.domain.repositories import Repository, RepositoryName
from intellidoc_platform.domain.users import User
from tests.helpers import add_users, make_user

T0 = datetime(2026, 12, 1, 9, 30, 15, 123456, tzinfo=UTC)


@pytest.fixture
def bob(unit_of_work: UnitOfWorkFactory) -> User:
    user = make_user("bob")
    add_users(unit_of_work, user)
    return user


def _repository(unit_of_work: UnitOfWorkFactory, name: str) -> Repository:
    repository = Repository(id=uuid4(), name=RepositoryName(name))
    with unit_of_work() as uow:
        uow.repositories.add(repository)
        uow.commit()
    return repository


@pytest.fixture
def legal(unit_of_work: UnitOfWorkFactory) -> Repository:
    return _repository(unit_of_work, "Legal")


def _template(
    unit_of_work: UnitOfWorkFactory,
    name: str = "Invoice",
    repository: Repository | None = None,
    **changes: object,
) -> Template:
    template = replace(
        Template(
            id=uuid4(),
            repository_id=None if repository is None else repository.id,
            name=name,
            description="Supplier invoices",
            fields=(
                template_field("number", "Invoice number", FieldType.TEXT),
                template_field("total", "Total", FieldType.NUMBER, instruction="Gross"),
                template_field("issued", "Issue date", FieldType.DATE),
                template_field("vendor", "Vendor", FieldType.CHOICE, choices=["A", "B"]),
            ),
            created_at=T0,
            updated_at=T0,
        ),
        **changes,
    )
    with unit_of_work() as uow:
        uow.templates.add(template)
        uow.commit()
    return template


def _document(unit_of_work: UnitOfWorkFactory, repository: Repository, uploader: User) -> Document:
    document = Document(
        id=uuid4(),
        repository_id=repository.id,
        uploader_id=uploader.id,
        name="Rechnung.pdf",
        size_bytes=10,
        sha256="ab" * 32,
        uploaded_at=T0,
        processing_status=ProcessingStatus.INDEXED,
    )
    with unit_of_work() as uow:
        uow.documents.add(document)
        uow.commit()
    return document


VALUES = [
    FieldValue("number", FieldType.TEXT, "RE-1", page=1, source_text="RE 1"),
    FieldValue("total", FieldType.NUMBER, Decimal("1190.50"), page=2, manual=True),
    FieldValue("issued", FieldType.DATE, date(2024, 3, 1)),
    FieldValue("vendor", FieldType.CHOICE, "B", page=1),
]


# --- Templates --------------------------------------------------------------------------------


def test_templates_round_trip(unit_of_work: UnitOfWorkFactory, legal: Repository) -> None:
    template = _template(unit_of_work, repository=legal)

    with unit_of_work() as uow:
        assert uow.templates.get(template.id) == template
        assert uow.templates.get(uuid4()) is None
        assert uow.templates.get_many({template.id, uuid4()}) == {template.id: template}

    changed = replace(
        template,
        name="Rechnung",
        description=None,
        fields=template.fields[:1],
        version=2,
        active=False,
        updated_at=T0 + timedelta(hours=1),
    )
    with unit_of_work() as uow:
        uow.templates.update(changed)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.templates.get(template.id, for_update=True) == changed


def test_template_names_are_unique_per_scope_among_active_ones(
    unit_of_work: UnitOfWorkFactory, legal: Repository
) -> None:
    global_template = _template(unit_of_work)
    _template(unit_of_work, repository=legal)
    _template(unit_of_work, repository=_repository(unit_of_work, "HR"))

    with pytest.raises(TemplateNameTaken), unit_of_work() as uow:
        uow.templates.add(replace(global_template, id=uuid4(), name="INVOICE"))
    with pytest.raises(TemplateNameTaken), unit_of_work() as uow:
        uow.templates.add(replace(global_template, id=uuid4(), repository_id=legal.id))

    with unit_of_work() as uow:
        uow.templates.update(replace(global_template, active=False))
        uow.commit()
    _template(unit_of_work)


def test_available_templates_are_own_and_enabled_active_global_ones(
    unit_of_work: UnitOfWorkFactory, legal: Repository
) -> None:
    order = _template(unit_of_work, "order", repository=legal)
    invoice = _template(unit_of_work, "Invoice")
    receipt = _template(unit_of_work, "Receipt")
    _template(unit_of_work, "Contract")
    _template(unit_of_work, "Other", repository=_repository(unit_of_work, "HR"))
    _template(unit_of_work, "Old", repository=legal, active=False)

    with unit_of_work() as uow:
        uow.templates.enable(legal.id, invoice.id)
        uow.templates.enable(legal.id, invoice.id)
        uow.templates.enable(legal.id, receipt.id)
        uow.commit()
    with unit_of_work() as uow:
        uow.templates.update(replace(receipt, active=False))
        uow.commit()

    with unit_of_work() as uow:
        assert [t.name for t in uow.templates.list_available(legal.id)] == ["Invoice", "order"]
        assert uow.templates.enabled_ids(legal.id) == {invoice.id, receipt.id}
        assert [t.name for t in uow.templates.list_global()] == ["Contract", "Invoice"]
        uow.templates.disable(legal.id, invoice.id)
        uow.templates.disable(legal.id, invoice.id)
        uow.commit()
    with unit_of_work() as uow:
        assert [t.id for t in uow.templates.list_available(legal.id)] == [order.id]


def test_clear_default_of_every_repository_or_one(
    unit_of_work: UnitOfWorkFactory, legal: Repository
) -> None:
    hr = _repository(unit_of_work, "HR")
    template = _template(unit_of_work)
    with unit_of_work() as uow:
        for repository in (legal, hr):
            uow.repositories.update(replace(repository, default_template_id=template.id))
        uow.commit()

    with unit_of_work() as uow:
        uow.templates.clear_default(template.id, repository_id=hr.id)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.repositories.get(legal.id).default_template_id == template.id  # type: ignore[union-attr]
        assert uow.repositories.get(hr.id).default_template_id is None  # type: ignore[union-attr]
        uow.templates.clear_default(template.id)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.repositories.get(legal.id).default_template_id is None  # type: ignore[union-attr]


# --- Extractions and values -------------------------------------------------------------------


def test_extractions_and_values_round_trip(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    template = _template(unit_of_work)
    document = _document(unit_of_work, legal, bob)
    extraction = Extraction(
        document.id,
        template.id,
        status=ExtractionStatus.FAILED,
        template_version=1,
        enqueue_generation=3,
        attempt=2,
        recovery_count=1,
        error_message="the extraction model failed",
        extracted_at=T0,
    )

    with unit_of_work() as uow:
        assert uow.extractions.get(document.id) is None
        uow.extractions.save(extraction)
        uow.extractions.replace_values(document.id, template.id, VALUES)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.extractions.get(document.id, for_update=True) == extraction
        assert sorted(uow.extractions.values(document.id), key=lambda v: v.key) == sorted(
            VALUES, key=lambda v: v.key
        )
        uow.extractions.replace_values(document.id, template.id, VALUES[:1])
        uow.commit()
    with unit_of_work() as uow:
        assert uow.extractions.values(document.id) == VALUES[:1]
        uow.extractions.delete(document.id)
        uow.commit()
    with unit_of_work() as uow:
        assert uow.extractions.get(document.id) is None
        assert uow.extractions.values(document.id) == []


def test_removed_fields_lose_their_values_in_every_document(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    template, other = _template(unit_of_work), _template(unit_of_work, "Other")
    first, second, third = (_document(unit_of_work, legal, bob) for _ in range(3))
    with unit_of_work() as uow:
        for document, used in ((first, template), (second, template), (third, other)):
            uow.extractions.save(Extraction(document.id, used.id))
            uow.extractions.replace_values(document.id, used.id, VALUES)
        uow.commit()

    with unit_of_work() as uow:
        uow.extractions.delete_values_of_fields(template.id, ["total", "vendor"])
        uow.commit()

    with unit_of_work() as uow:
        for document in (first, second):
            assert {v.key for v in uow.extractions.values(document.id)} == {"number", "issued"}
        assert len(uow.extractions.values(third.id)) == 4


def test_lease_expired_lists_extracting_documents_oldest_first(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    template = _template(unit_of_work)
    documents = [_document(unit_of_work, legal, bob) for _ in range(4)]
    with unit_of_work() as uow:
        for minutes, document in zip((3, 1, 2, 0), documents, strict=True):
            uow.extractions.save(
                Extraction(
                    document.id,
                    template.id,
                    status=ExtractionStatus.EXTRACTING,
                    attempt=1,
                    started_at=T0 - timedelta(minutes=minutes),
                )
            )
        uow.extractions.save(Extraction(documents[3].id, template.id))
        uow.commit()

    with unit_of_work() as uow:
        assert uow.extractions.list_lease_expired(T0 - timedelta(minutes=1), limit=2) == [
            documents[0].id,
            documents[2].id,
        ]


# --- Chunks and outbox ------------------------------------------------------------------------


def _chunk(document_id: UUID, seq: int, text: str, kind: ChunkKind = ChunkKind.TEXT) -> Chunk:
    return Chunk(
        id=uuid4(),
        document_id=document_id,
        seq=seq,
        page=1,
        text=text,
        headings=(),
        text_search_config=TextSearchConfig.SIMPLE,
        embedding=hash_vector(text),
        embedding_model="test/model",
        kind=kind,
    )


def test_text_and_fields_chunks_are_replaced_separately(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    template = _template(unit_of_work)
    document, other = _document(unit_of_work, legal, bob), _document(unit_of_work, legal, bob)
    fields = _chunk(
        document.id, FIELDS_CHUNK_SEQ, "Invoice\nInvoice number: RE-1", ChunkKind.FIELDS
    )
    with unit_of_work() as uow:
        uow.extractions.save(Extraction(document.id, template.id))
        uow.chunks.replace(document.id, [_chunk(document.id, 0, "old")])
        uow.chunks.replace_fields(document.id, fields)
        uow.chunks.replace(other.id, [_chunk(other.id, 0, "other")])
        uow.chunks.replace_fields(
            other.id, _chunk(other.id, FIELDS_CHUNK_SEQ, "Other", ChunkKind.FIELDS)
        )
        uow.commit()

    with unit_of_work() as uow:
        uow.chunks.replace(document.id, [_chunk(document.id, 0, "new")])
        uow.commit()
    with unit_of_work() as uow:
        stored = uow.chunks.list_for_document(document.id)
        assert sorted((c.kind, c.text) for c in stored) == [
            (ChunkKind.FIELDS, fields.text),
            (ChunkKind.TEXT, "new"),
        ]
        uow.chunks.delete_fields_of_template(template.id)
        uow.commit()
    with unit_of_work() as uow:
        assert [c.kind for c in uow.chunks.list_for_document(document.id)] == [ChunkKind.TEXT]
        assert len(uow.chunks.list_for_document(other.id)) == 2
        uow.chunks.replace_fields(other.id, None)
        uow.commit()
    with unit_of_work() as uow:
        assert [c.text for c in uow.chunks.list_for_document(other.id)] == ["other"]


def test_processing_and_extraction_jobs_of_one_generation_are_separate(
    unit_of_work: UnitOfWorkFactory, legal: Repository, bob: User
) -> None:
    document = _document(unit_of_work, legal, bob)
    process = OutboxJob(document.id, 1)
    extract = OutboxJob(document.id, 1, kind=JobKind.EXTRACT)
    with unit_of_work() as uow:
        uow.outbox.add(process)
        uow.outbox.add(extract)
        uow.commit()

    with unit_of_work() as uow:
        uow.outbox.mark_published(extract.job, T0)
        uow.commit()

    with unit_of_work() as uow:
        assert uow.outbox.claim_unpublished(limit=10) == [process]
    assert extract.job == ProcessingJob(document.id, 1, JobKind.EXTRACT)
