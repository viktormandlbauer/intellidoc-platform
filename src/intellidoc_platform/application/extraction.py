"""Use cases of US-21 and US-22: a document's template, its extraction and its values
(REQ-EXT-5..9, ADR-0019, diagrams/sequence.md §11).

- ``DocumentFields`` runs in the API: read a document's template, status and values, set or
  clear its template, restart extraction and correct values.
- ``FieldExtractor`` runs in the worker: it claims a document's extraction for a job, asks the
  model of the provider the ``extraction_provider`` setting names (ADR-0021) for the template's
  fields and stores the converted values and the ``fields``
  chunk with writes fenced by the claimed attempt.
- ``ExtractionRecoverySweep`` resets extractions whose worker stopped.

Lock order everywhere: document, then extraction, then template.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum, auto
from uuid import UUID, uuid4

from intellidoc_platform.application.ports import (
    Clock,
    Embedder,
    EmbeddingFailed,
    ExtractionModel,
    ExtractionModelFailed,
    SystemSettings,
    UnitOfWork,
    UnitOfWorkFactory,
)
from intellidoc_platform.application.providers import select_provider
from intellidoc_platform.application.templates import require_available
from intellidoc_platform.domain.access import (
    document_not_found,
    ensure_can_change_document,
    require_document_role,
)
from intellidoc_platform.domain.documents import (
    FIELDS_CHUNK_SEQ,
    TIMEOUT_MESSAGE,
    Chunk,
    ChunkKind,
    Document,
    JobKind,
    OutboxJob,
    ProcessingJob,
    ProcessingStatus,
    Recovery,
    TextSearchConfig,
)
from intellidoc_platform.domain.errors import Conflict, InvalidValue
from intellidoc_platform.domain.extraction import (
    DEFAULT_EXTRACTION_MAX_TOKENS,
    DEFAULT_TEXT_BUDGET,
    NO_EXTERNAL_MODEL_MESSAGE,
    NO_MODEL_MESSAGE,
    NO_PROVIDER_MESSAGE,
    Extraction,
    ExtractionStatus,
    FieldValue,
    InvalidModelResponse,
    PageText,
    Template,
    extraction_request,
    fields_chunk_text,
    format_value,
    manual_value,
    merge_values,
    outdated,
    parse_response,
)
from intellidoc_platform.domain.providers import EXTRACTION_PROVIDER_SETTING, ModelProvider
from intellidoc_platform.domain.repositories import Role
from intellidoc_platform.domain.users import Principal

logger = logging.getLogger(__name__)

DEFAULT_EXTRACTION_TIMEOUT = timedelta(minutes=5)


def queue_extraction(uow: UnitOfWork, extraction: Extraction) -> None:
    """Ask for a new extraction and add its job to the outbox; the caller holds the document's
    lock and knows it is ``indexed``."""
    generation = extraction.queue()
    uow.extractions.save(extraction)
    uow.outbox.add(OutboxJob(extraction.document_id, generation, kind=JobKind.EXTRACT))


def fields_chunk(
    uow: UnitOfWork,
    document_id: UUID,
    template: Template,
    values: list[FieldValue],
    embedder: Embedder | None,
    timeout: float,
) -> Chunk | None:
    """The document's ``fields`` chunk for its values (ADR-0019, rule 7), embedded if the
    embedding service answers in time; ``None`` without values."""
    text = fields_chunk_text(template, values)
    if text is None:
        return None
    text_chunks = [c for c in uow.chunks.list_for_document(document_id) if c.kind is ChunkKind.TEXT]
    config = text_chunks[0].text_search_config if text_chunks else TextSearchConfig.SIMPLE
    pages = [v.page for v in values if v.page is not None]
    embedding, model = None, None
    if embedder is not None and timeout > 0:
        try:
            # Keep labels and the template name searchable lexically, outside the vector.
            keywords = "\n".join(format_value(v.value) for v in values if template.field(v.key))
            (embedding,) = embedder.embed_passages([keywords], timeout=timeout)
            model = embedder.model
        except (EmbeddingFailed, ValueError) as error:
            logger.warning("Embedding the fields of document %s failed: %s", document_id, error)
            embedding = None
    return Chunk(
        id=uuid4(),
        document_id=document_id,
        seq=FIELDS_CHUNK_SEQ,
        page=min(pages, default=1),
        text=text,
        headings=(template.name,),
        text_search_config=config,
        embedding=embedding,
        embedding_model=model,
        kind=ChunkKind.FIELDS,
    )


@dataclass(frozen=True)
class FieldView:
    """A value with its field's label (REQ-EXT-8)."""

    value: FieldValue
    label: str


@dataclass(frozen=True)
class DocumentFieldsView:
    """A document's template, extraction state and values (REQ-EXT-8)."""

    document_id: UUID
    template: Template | None
    extraction: Extraction | None
    values: list[FieldView]
    outdated: bool


def no_template() -> Conflict:
    return Conflict("The document has no template.")


class DocumentFields:
    def __init__(
        self,
        unit_of_work: UnitOfWorkFactory,
        embedder: Embedder | None,
        *,
        embedding_timeout: float = 1.0,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._embedder = embedder
        self._embedding_timeout = embedding_timeout

    def get(self, principal: Principal, document_id: UUID) -> DocumentFieldsView:
        """For every member of the document's repository (REQ-EXT-8)."""
        with self._unit_of_work() as uow:
            self._document(uow, principal, document_id, change=False)
            return self._view(uow, document_id)

    def set_template(
        self, principal: Principal, document_id: UUID, template_id: UUID | None
    ) -> DocumentFieldsView:
        """Set, change or clear the template (REQ-EXT-7); a new template starts extraction if
        the document is indexed, clearing it deletes the values."""
        with self._unit_of_work() as uow:
            document = self._document(uow, principal, document_id, change=True)
            extraction = uow.extractions.get(document_id, for_update=True)
            if template_id is None:
                if extraction is not None:
                    uow.extractions.delete(document_id)
                    uow.chunks.replace_fields(document_id, None)
            else:
                require_available(uow, document.repository_id, template_id)
                if extraction is None:
                    extraction = Extraction(document_id, template_id)
                elif extraction.template_id != template_id:
                    uow.extractions.replace_values(document_id, template_id, [])
                    uow.chunks.replace_fields(document_id, None)
                    extraction.template_id = template_id
                    extraction.template_version = None
                    extraction.extracted_at = None
                self._start(uow, document, extraction)
            uow.commit()
        logger.info("Template of document %s set by %s", document_id, principal.user_id)
        return self.get(principal, document_id)

    def restart(self, principal: Principal, document_id: UUID) -> DocumentFieldsView:
        """Extract again, e.g. after the template changed (REQ-EXT-7)."""
        with self._unit_of_work() as uow:
            document = self._document(uow, principal, document_id, change=True)
            extraction = uow.extractions.get(document_id, for_update=True)
            if extraction is None:
                raise no_template()
            self._start(uow, document, extraction)
            uow.commit()
        return self.get(principal, document_id)

    def set_value(
        self, principal: Principal, document_id: UUID, key: str, raw: object
    ) -> DocumentFieldsView:
        """Set a field's value manually (REQ-EXT-9); ``raw`` ``None`` clears it."""
        with self._unit_of_work() as uow:
            self._document(uow, principal, document_id, change=True)
            extraction = uow.extractions.get(document_id, for_update=True)
            if extraction is None:
                raise no_template()
            template = uow.templates.get(extraction.template_id, for_update=True)
            assert template is not None  # noqa: S101  # foreign key
            spec = template.field(key)
            if spec is None:
                raise InvalidValue(f"The template has no field '{key}'.")
            values = [v for v in uow.extractions.values(document_id) if v.key != key]
            if raw is not None:
                values.append(FieldValue(key, spec.type, manual_value(spec, raw), manual=True))
            order = {f.key: i for i, f in enumerate(template.fields)}
            values.sort(key=lambda v: order.get(v.key, len(order)))
            uow.extractions.replace_values(document_id, template.id, values)
            uow.chunks.replace_fields(
                document_id,
                fields_chunk(
                    uow, document_id, template, values, self._embedder, self._embedding_timeout
                ),
            )
            uow.commit()
        logger.info("Field %s of document %s set by %s", key, document_id, principal.user_id)
        return self.get(principal, document_id)

    @staticmethod
    def _start(uow: UnitOfWork, document: Document, extraction: Extraction) -> None:
        if document.processing_status is ProcessingStatus.INDEXED:
            queue_extraction(uow, extraction)
        else:
            # Queued by processing once the document is indexed.
            extraction.status = ExtractionStatus.PENDING
            extraction.error_message = None
            uow.extractions.save(extraction)

    @staticmethod
    def _document(
        uow: UnitOfWork, principal: Principal, document_id: UUID, *, change: bool
    ) -> Document:
        document = uow.documents.get(document_id, for_update=change)
        if document is None or not document.active:
            raise document_not_found()
        repository = uow.repositories.get(document.repository_id)
        membership = uow.memberships.get_role(document.repository_id, principal.user_id)
        role = require_document_role(
            principal,
            document,
            repository,
            membership,
            Role.CONTRIBUTOR if change else Role.READER,
        )
        if change:
            ensure_can_change_document(principal, role, document)
        return document

    @staticmethod
    def _view(uow: UnitOfWork, document_id: UUID) -> DocumentFieldsView:
        extraction = uow.extractions.get(document_id)
        if extraction is None:
            return DocumentFieldsView(document_id, None, None, [], outdated=False)
        template = uow.templates.get(extraction.template_id)
        assert template is not None  # noqa: S101  # foreign key
        labels = {f.key: f.label for f in template.fields}
        order = {f.key: i for i, f in enumerate(template.fields)}
        values = sorted(
            (v for v in uow.extractions.values(document_id) if v.key in labels),
            key=lambda v: order[v.key],
        )
        return DocumentFieldsView(
            document_id,
            template,
            extraction,
            [FieldView(v, labels[v.key]) for v in values],
            outdated=outdated(extraction, template),
        )


# --- Worker -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExtractionLimits:
    timeout: timedelta = DEFAULT_EXTRACTION_TIMEOUT
    """One deadline per extraction, counted from the claim."""
    lease_margin: timedelta = timedelta(minutes=1)
    max_recoveries: int = 3
    text_budget: int = DEFAULT_TEXT_BUDGET
    max_tokens: int = DEFAULT_EXTRACTION_MAX_TOKENS

    @property
    def lease(self) -> timedelta:
        return self.timeout + self.lease_margin


class ExtractionOutcome(Enum):
    DROPPED = auto()
    EXTRACTED = auto()
    FAILED = auto()
    ABANDONED = auto()


def _lock_indexed(uow: UnitOfWork, document_id: UUID) -> Document | None:
    """The document, locked, if it and its repository are active and it is indexed."""
    document = uow.documents.get(document_id, for_update=True)
    if document is None or not document.active:
        return None
    if document.processing_status is not ProcessingStatus.INDEXED:
        return None
    repository = uow.repositories.get(document.repository_id)
    if repository is None or not repository.active:
        return None
    return document


@dataclass(frozen=True)
class _Claimed:
    attempt: int
    started_at: datetime
    template: Template
    pages: list[PageText]


class FieldExtractor:
    """Runs extraction jobs in the worker (diagrams/sequence.md §11)."""

    def __init__(
        self,
        unit_of_work: UnitOfWorkFactory,
        settings: SystemSettings,
        models: Mapping[ModelProvider, ExtractionModel],
        embedder: Embedder,
        clock: Clock,
        *,
        limits: ExtractionLimits | None = None,
    ) -> None:
        """``models`` holds the providers whose connection is configured; a job while the
        setting names a missing one fails, and the other provider is never used instead."""
        self._unit_of_work = unit_of_work
        self._settings = settings
        self._models = dict(models)
        self._embedder = embedder
        self._clock = clock
        self._limits = limits or ExtractionLimits()

    def extract(self, job: ProcessingJob) -> ExtractionOutcome:
        claimed = self._claim(job)
        if claimed is None:
            logger.info("Dropped extraction job for document %s", job.document_id)
            return ExtractionOutcome.DROPPED
        deadline = claimed.started_at + self._limits.timeout
        try:
            values = self._ask(job.document_id, claimed, deadline)
        except _Failed as failure:
            if not self._fail(job.document_id, claimed.attempt, failure.message):
                return ExtractionOutcome.ABANDONED
            logger.warning("Extraction of document %s failed: %s", job.document_id, failure)
            return ExtractionOutcome.FAILED
        if not self._store(job.document_id, claimed, values, deadline):
            return ExtractionOutcome.ABANDONED
        logger.info("Fields of document %s extracted", job.document_id)
        return ExtractionOutcome.EXTRACTED

    def fail_undelivered(self, job: ProcessingJob) -> bool:
        with self._unit_of_work() as uow:
            document = uow.documents.get(job.document_id, for_update=True)
            if document is None or not document.active:
                return False
            extraction = uow.extractions.get(job.document_id, for_update=True)
            if extraction is None or not extraction.fail_undelivered(job.enqueue_generation):
                return False
            uow.extractions.save(extraction)
            uow.commit()
        logger.warning("Extraction of document %s failed: job not delivered", job.document_id)
        return True

    def _claim(self, job: ProcessingJob) -> _Claimed | None:
        with self._unit_of_work() as uow:
            if _lock_indexed(uow, job.document_id) is None:
                return None
            extraction = uow.extractions.get(job.document_id, for_update=True)
            now = self._clock.now()
            if extraction is None or not extraction.claim(job.enqueue_generation, now):
                return None
            template = uow.templates.get(extraction.template_id)
            assert template is not None  # noqa: S101  # foreign key
            uow.extractions.save(extraction)
            chunks = uow.chunks.list_for_document(job.document_id)
            uow.commit()
        pages: dict[int, list[str]] = {}
        for chunk in chunks:
            if chunk.kind is ChunkKind.TEXT:
                pages.setdefault(chunk.page, []).append(chunk.text)
        return _Claimed(
            attempt=extraction.attempt,
            started_at=now,
            template=template,
            pages=[PageText(page, "\n".join(texts)) for page, texts in sorted(pages.items())],
        )

    def _ask(self, document_id: UUID, claimed: _Claimed, deadline: datetime) -> list[FieldValue]:
        model = self._select_model(document_id)
        request = extraction_request(
            claimed.template, claimed.pages, text_budget=self._limits.text_budget
        )
        remaining = (deadline - self._clock.now()).total_seconds()
        if remaining <= 0:
            raise _Failed(TIMEOUT_MESSAGE)
        try:
            content = model.extract(
                request.prompt,
                request.schema,
                max_tokens=self._limits.max_tokens,
                timeout=remaining,
            )
            return parse_response(claimed.template, content, request.pages)
        except ExtractionModelFailed as error:
            raise _Failed(str(error) or "the extraction model failed") from None
        except InvalidModelResponse:
            raise _Failed("the extraction model sent no JSON object") from None

    def _select_model(self, document_id: UUID) -> ExtractionModel:
        """The model of the provider the setting names, read for every job without a cache
        (ADR-0021). Fails closed: nothing is sent if the setting cannot be read or names a
        provider without a connection."""
        provider = select_provider(self._settings, EXTRACTION_PROVIDER_SETTING)
        if provider is None:
            raise _Failed(NO_PROVIDER_MESSAGE)
        model = self._models.get(provider)
        if model is None:
            if provider is ModelProvider.EXTERNAL:
                raise _Failed(NO_EXTERNAL_MODEL_MESSAGE)
            raise _Failed(NO_MODEL_MESSAGE)
        logger.info(
            "Extracting the fields of document %s with the %s provider",
            document_id,
            provider,
        )
        return model

    def _store(
        self, document_id: UUID, claimed: _Claimed, extracted: list[FieldValue], deadline: datetime
    ) -> bool:
        with self._unit_of_work() as uow:
            if _lock_indexed(uow, document_id) is None:
                return False
            extraction = uow.extractions.get(document_id, for_update=True)
            if extraction is None or not extraction.holds(claimed.attempt):
                return False
            if extraction.template_id != claimed.template.id:
                return False
            template = uow.templates.get(claimed.template.id, for_update=True)
            assert template is not None  # noqa: S101  # foreign key
            values = merge_values(template, extracted, uow.extractions.values(document_id))
            remaining = (deadline - self._clock.now()).total_seconds()
            chunk = fields_chunk(uow, document_id, template, values, self._embedder, remaining)
            extraction.complete(claimed.attempt, claimed.template.version, self._clock.now())
            uow.extractions.replace_values(document_id, template.id, values)
            uow.chunks.replace_fields(document_id, chunk)
            uow.extractions.save(extraction)
            uow.commit()
        return True

    def _fail(self, document_id: UUID, attempt: int, message: str) -> bool:
        with self._unit_of_work() as uow:
            uow.documents.get(document_id, for_update=True)
            extraction = uow.extractions.get(document_id, for_update=True)
            if extraction is None or not extraction.fail(attempt, message):
                return False
            uow.extractions.save(extraction)
            uow.commit()
        return True


class _Failed(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ExtractionRecoverySweep:
    """Resets extractions whose worker stopped (REQ-EXT-6 with NFR-7)."""

    def __init__(
        self,
        unit_of_work: UnitOfWorkFactory,
        clock: Clock,
        *,
        limits: ExtractionLimits | None = None,
        batch_size: int = 100,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock
        self._limits = limits or ExtractionLimits()
        self._batch_size = batch_size

    def run_once(self) -> int:
        now = self._clock.now()
        lease = self._limits.lease
        with self._unit_of_work() as uow:
            expired = uow.extractions.list_lease_expired(now - lease, limit=self._batch_size)
        changed = 0
        for document_id in expired:
            with self._unit_of_work() as uow:
                document = uow.documents.get(document_id, for_update=True)
                extraction = uow.extractions.get(document_id, for_update=True)
                if document is None or extraction is None:
                    continue
                recovery = extraction.recover(now, lease, self._limits.max_recoveries)
                if recovery is Recovery.NOT_DUE:
                    continue
                uow.extractions.save(extraction)
                if recovery is Recovery.REQUEUED and document.active:
                    uow.outbox.add(
                        OutboxJob(document_id, extraction.enqueue_generation, kind=JobKind.EXTRACT)
                    )
                uow.commit()
            changed += 1
            logger.warning("Extraction of document %s was interrupted: %s", document_id, recovery)
        return changed
