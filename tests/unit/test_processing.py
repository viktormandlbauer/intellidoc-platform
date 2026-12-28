"""The processing pipeline with in-memory adapters (REQ-ING-1..4, NFR-7, ADR-0007..0009).

The confirmation tests of ADR-0007 that do not need a broker or real processes run here; the
parser is a scripted fake. Kills of real processes are in tests/contract and tests/integration.
"""

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from intellidoc_platform.adapters.outbound.memory.clock import ManualClock
from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.adapters.outbound.memory.objects import InMemoryObjectStore
from intellidoc_platform.adapters.outbound.memory.processing import (
    FixedLanguageDetector,
    HashingEmbedder,
    InMemoryJobPublisher,
    hash_vector,
)
from intellidoc_platform.application.ports import (
    EmbeddingFailed,
    ParsingFailed,
    ParsingMemoryExceeded,
    ParsingTimedOut,
    StatementTimedOut,
)
from intellidoc_platform.application.processing import (
    DocumentProcessor,
    OutboxRelay,
    ProcessingLimits,
    ProcessingOutcome,
    RecoverySweep,
)
from intellidoc_platform.domain.documents import (
    FIELDS_CHUNK_SEQ,
    INTERRUPTED_MESSAGE,
    Chunk,
    ChunkKind,
    Document,
    Embedding,
    JobKind,
    OutboxJob,
    ParsedChunk,
    ProcessingJob,
    ProcessingStatus,
    ProcessingStep,
    TextSearchConfig,
    original_key,
)
from intellidoc_platform.domain.extraction import (
    Extraction,
    ExtractionStatus,
    Template,
    template_field,
)
from intellidoc_platform.domain.fields import FieldType
from intellidoc_platform.domain.repositories import Repository, RepositoryName
from tests.helpers import add_users, make_user

ORIGINAL = b"%PDF-1.4 original bytes"
LIMITS = ProcessingLimits(
    timeout=timedelta(minutes=10), lease_margin=timedelta(minutes=1), max_recoveries=3
)


class WorkerCrashed(BaseException):
    """Simulates a worker process that dies: nothing after it runs, nothing is written."""


@dataclass
class FakeParser:
    """Returns ``chunks``; the hooks run before and after the conversion progress message."""

    chunks: list[ParsedChunk] = field(
        default_factory=lambda: [
            ParsedChunk("Rahmenvertrag 2024-117\nDie Laufzeit beträgt drei Jahre.", 1, ("R",)),
            ParsedChunk("Kündigung\nMit einer Frist von drei Monaten.", 2, ("Kündigung",)),
        ]
    )
    before_converted: Callable[[], None] | None = None
    after_converted: Callable[[], None] | None = None
    sources: list[bytes] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)

    def parse(
        self, source: Path, *, timeout: float, on_converted: Callable[[], None]
    ) -> list[ParsedChunk]:
        self.sources.append(source.read_bytes())
        self.timeouts.append(timeout)
        if self.before_converted:
            self.before_converted()
        on_converted()
        if self.after_converted:
            self.after_converted()
        return list(self.chunks)

    def close(self) -> None:
        pass


class HookedEmbedder(HashingEmbedder):
    def __init__(self, hook: Callable[[], None]) -> None:
        super().__init__()
        self._hook = hook

    def embed_passages(self, texts: Sequence[str], *, timeout: float) -> list[Embedding]:
        self._hook()
        return super().embed_passages(texts, timeout=timeout)


@dataclass
class Pipeline:
    store: InMemoryStore
    objects: InMemoryObjectStore
    clock: ManualClock
    parser: FakeParser
    publisher: InMemoryJobPublisher
    relay: OutboxRelay
    sweep: RecoverySweep
    repository: Repository
    uploader_id: UUID
    embedder: HashingEmbedder = field(default_factory=HashingEmbedder)

    @property
    def processor(self) -> DocumentProcessor:
        return DocumentProcessor(
            self.store.unit_of_work,
            self.objects,
            self.parser,
            FixedLanguageDetector(TextSearchConfig.GERMAN),
            self.embedder,
            self.clock,
            limits=LIMITS,
        )

    def upload(self) -> UUID:
        """What the upload use case commits: a pending document and its first outbox job."""
        document = Document(
            id=uuid4(),
            repository_id=self.repository.id,
            uploader_id=self.uploader_id,
            name="contract.pdf",
            size_bytes=len(ORIGINAL),
            sha256=hashlib.sha256(ORIGINAL).hexdigest(),
            uploaded_at=self.clock.now(),
        )
        self.objects.objects[original_key(document.id)] = ORIGINAL
        with self.store.unit_of_work() as uow:
            uow.documents.add(document)
            uow.outbox.add(OutboxJob(document.id, 1))
            uow.commit()
        return document.id

    def document(self, document_id: UUID) -> Document:
        return self.store.documents[document_id]

    def chunks(self, document_id: UUID) -> list[str]:
        return [c.text for c in self.store.chunks.get(document_id, [])]

    def deactivate(self, document_id: UUID) -> None:
        with self.store.unit_of_work() as uow:
            uow.documents.deactivate(document_id)
            uow.commit()

    def deliver(self) -> ProcessingJob:
        """Relay the outbox and take the next job, as the broker would deliver it."""
        self.relay.relay_once()
        job = self.publisher.take()
        assert job is not None
        return job


@pytest.fixture
def pipeline() -> Pipeline:
    store = InMemoryStore()
    clock = ManualClock()
    publisher = InMemoryJobPublisher()
    uploader = make_user("bob")
    add_users(store.unit_of_work, uploader)
    repository = Repository(id=uuid4(), name=RepositoryName("Legal"))
    with store.unit_of_work() as uow:
        uow.repositories.add(repository)
        uow.commit()
    return Pipeline(
        store=store,
        objects=InMemoryObjectStore(),
        clock=clock,
        parser=FakeParser(),
        publisher=publisher,
        relay=OutboxRelay(store.unit_of_work, publisher, clock, batch_size=10),
        sweep=RecoverySweep(store.unit_of_work, clock, limits=LIMITS),
        repository=repository,
        uploader_id=uploader.id,
    )


def test_ac_5_4_status_passes_through_processing_and_is_indexed(pipeline: Pipeline) -> None:
    document_id = pipeline.upload()
    seen: list[tuple[ProcessingStatus, str | None]] = []

    def observe() -> None:
        d = pipeline.document(document_id)
        seen.append((d.processing_status, d.processing_step))

    pipeline.parser.before_converted = observe
    pipeline.parser.after_converted = observe

    outcome = pipeline.processor.process(pipeline.deliver())

    assert outcome is ProcessingOutcome.INDEXED
    assert seen == [
        (ProcessingStatus.PROCESSING, ProcessingStep.EXTRACT),
        (ProcessingStatus.PROCESSING, ProcessingStep.CHUNK),
    ]
    document = pipeline.document(document_id)
    assert document.processing_status is ProcessingStatus.INDEXED
    assert document.processing_step == ProcessingStep.INDEX
    assert document.error_message is None
    stored = pipeline.store.chunks[document_id]
    assert [(c.seq, c.page, c.text_search_config) for c in stored] == [
        (0, 1, TextSearchConfig.GERMAN),
        (1, 2, TextSearchConfig.GERMAN),
    ]
    assert stored[1].headings == ("Kündigung",)
    assert stored[0].context_text == "contract.pdf\nR"
    assert stored[1].context_text == "contract.pdf"
    assert all(c.embedding_version == 2 for c in stored)
    assert pipeline.embedder.calls == [[f"{c.context_text}\n{c.text}" for c in stored]]
    assert [c.text for c in stored] == [p.text for p in pipeline.parser.chunks]
    assert [c.embedding for c in stored] == [
        hash_vector(f"{c.context_text}\n{c.text}") for c in stored
    ]
    assert {c.embedding_model for c in stored} == {HashingEmbedder.model}
    # The parser got the stored original and the whole timeout.
    assert pipeline.parser.sources == [ORIGINAL]
    assert pipeline.parser.timeouts == [LIMITS.timeout.total_seconds()]


def test_the_same_job_delivered_twice_gives_one_set_of_chunks(pipeline: Pipeline) -> None:
    """REQ-ING-4: a duplicate during processing and one after it are both dropped."""
    document_id = pipeline.upload()
    job = pipeline.deliver()
    duplicates: list[ProcessingOutcome] = []
    pipeline.parser.before_converted = lambda: duplicates.append(pipeline.processor.process(job))

    assert pipeline.processor.process(job) is ProcessingOutcome.INDEXED
    pipeline.parser.before_converted = None
    duplicates.append(pipeline.processor.process(job))

    assert duplicates == [ProcessingOutcome.DROPPED, ProcessingOutcome.DROPPED]
    assert len(pipeline.chunks(document_id)) == 2
    assert pipeline.document(document_id).processing_attempt == 1


def test_reprocessing_replaces_the_chunks(pipeline: Pipeline) -> None:
    """REQ-ING-4: chunks left from an earlier run are replaced, not added to."""
    document_id = pipeline.upload()
    pipeline.parser.after_converted = _crash
    with pytest.raises(WorkerCrashed):
        pipeline.processor.process(pipeline.deliver())
    with pipeline.store.unit_of_work() as uow:
        uow.chunks.replace(
            document_id,
            [
                Chunk(
                    uuid4(),
                    document_id,
                    seq,
                    1,
                    f"old {seq}",
                    (),
                    TextSearchConfig.SIMPLE,
                    embedding=hash_vector(f"old {seq}"),
                    embedding_model="old/model",
                )
                for seq in range(5)
            ],
        )
        uow.commit()
    pipeline.clock.advance(LIMITS.lease)
    assert pipeline.sweep.run_once() == 1
    pipeline.parser.after_converted = None

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.INDEXED
    assert pipeline.chunks(document_id) == [c.text for c in pipeline.parser.chunks]
    stored = pipeline.store.chunks[document_id]
    assert {c.embedding_model for c in stored} == {HashingEmbedder.model}
    assert [c.embedding for c in stored] == [
        hash_vector(f"{c.context_text}\n{c.text}") for c in stored
    ]


def test_indexing_queues_the_extraction_and_keeps_the_fields_chunk(pipeline: Pipeline) -> None:
    """REQ-EXT-6, REQ-EXT-7: a document with a template is extracted after every indexing; the
    fields chunk of an earlier extraction stays until the extraction replaces it."""
    document_id = pipeline.upload()
    now = pipeline.clock.now()
    template = Template(
        id=uuid4(),
        repository_id=None,
        name="Invoice",
        description=None,
        fields=(template_field("number", "Invoice number", FieldType.TEXT),),
        created_at=now,
        updated_at=now,
    )
    fields = Chunk(
        uuid4(),
        document_id,
        FIELDS_CHUNK_SEQ,
        1,
        "Invoice number: RE-1",
        (),
        TextSearchConfig.SIMPLE,
        kind=ChunkKind.FIELDS,
    )
    with pipeline.store.unit_of_work() as uow:
        uow.templates.add(template)
        uow.extractions.save(Extraction(document_id, template.id))
        uow.chunks.replace_fields(document_id, fields)
        uow.commit()

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.INDEXED

    extraction = pipeline.store.extractions[document_id]
    assert extraction.status is ExtractionStatus.PENDING
    assert extraction.enqueue_generation == 1
    job = pipeline.deliver()
    assert (job.document_id, job.kind, job.enqueue_generation) == (
        document_id,
        JobKind.EXTRACT,
        1,
    )
    kinds = [c.kind for c in pipeline.store.chunks[document_id]]
    assert kinds.count(ChunkKind.FIELDS) == 1
    assert kinds.count(ChunkKind.TEXT) == len(pipeline.parser.chunks)


@pytest.mark.parametrize("when", ["during extraction", "during chunking", "before indexing"])
def test_a_document_deactivated_during_processing_never_becomes_indexed(
    pipeline: Pipeline, when: str
) -> None:
    """REQ-DOC-7, ADR-0007: nothing is written, the job is acknowledged, the status is frozen."""
    document_id = pipeline.upload()

    def deactivate() -> None:
        pipeline.deactivate(document_id)

    if when == "during extraction":
        pipeline.parser.before_converted = deactivate
    elif when == "during chunking":
        pipeline.parser.after_converted = deactivate
    else:
        pipeline.embedder = HookedEmbedder(deactivate)

    outcome = pipeline.processor.process(pipeline.deliver())

    assert outcome is ProcessingOutcome.ABANDONED
    document = pipeline.document(document_id)
    assert not document.active
    assert document.processing_status is ProcessingStatus.PROCESSING
    assert pipeline.chunks(document_id) == []


def test_documents_of_an_inactive_repository_are_not_processed(pipeline: Pipeline) -> None:
    document_id = pipeline.upload()
    with pipeline.store.unit_of_work() as uow:
        repository = uow.repositories.get(pipeline.repository.id)
        assert repository is not None
        repository.active = False
        uow.repositories.update(repository)
        uow.commit()

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.DROPPED
    assert pipeline.document(document_id).processing_status is ProcessingStatus.PENDING


def test_a_stale_generation_neither_starts_nor_fails_a_requeued_document(
    pipeline: Pipeline,
) -> None:
    """ADR-0007: messages of an older generation are dropped, the current one processes."""
    document_id = pipeline.upload()
    old_job = pipeline.deliver()
    pipeline.parser.after_converted = _crash
    with pytest.raises(WorkerCrashed):
        pipeline.processor.process(old_job)
    pipeline.clock.advance(LIMITS.lease)
    assert pipeline.sweep.run_once() == 1
    pipeline.parser.after_converted = None

    # The redelivered and the dead-lettered message of generation 1 change nothing.
    assert pipeline.processor.process(old_job) is ProcessingOutcome.DROPPED
    assert not pipeline.processor.fail_undelivered(old_job)
    assert pipeline.document(document_id).processing_status is ProcessingStatus.PENDING

    current = pipeline.deliver()
    assert current.enqueue_generation == 2
    assert pipeline.processor.process(current) is ProcessingOutcome.INDEXED


def test_a_dead_lettered_job_fails_its_pending_document_with_step_deliver(
    pipeline: Pipeline,
) -> None:
    document_id = pipeline.upload()

    assert pipeline.processor.fail_undelivered(pipeline.deliver())

    document = pipeline.document(document_id)
    assert document.processing_status is ProcessingStatus.FAILED
    assert document.processing_step == ProcessingStep.DELIVER
    assert document.error_message


def test_a_dead_lettered_job_leaves_a_processing_document_alone(pipeline: Pipeline) -> None:
    document_id = pipeline.upload()
    job = pipeline.deliver()
    pipeline.parser.before_converted = lambda: _assert(not pipeline.processor.fail_undelivered(job))

    assert pipeline.processor.process(job) is ProcessingOutcome.INDEXED
    assert pipeline.document(document_id).processing_status is ProcessingStatus.INDEXED


def test_a_dead_lettered_job_leaves_an_inactive_document_alone(pipeline: Pipeline) -> None:
    """REQ-DOC-7, ADR-0007: the status of an inactive document is frozen."""
    document_id = pipeline.upload()
    pipeline.deactivate(document_id)

    assert not pipeline.processor.fail_undelivered(pipeline.deliver())
    assert pipeline.document(document_id).processing_status is ProcessingStatus.PENDING


def test_a_dead_lettered_job_leaves_a_document_of_an_inactive_repository_alone(
    pipeline: Pipeline,
) -> None:
    document_id = pipeline.upload()
    with pipeline.store.unit_of_work() as uow:
        repository = uow.repositories.get(pipeline.repository.id)
        assert repository is not None
        repository.active = False
        uow.repositories.update(repository)
        uow.commit()

    assert not pipeline.processor.fail_undelivered(pipeline.deliver())
    assert pipeline.document(document_id).processing_status is ProcessingStatus.PENDING


@pytest.mark.parametrize(
    ("error", "after_converted", "step", "message"),
    [
        (ParsingTimedOut(), False, ProcessingStep.EXTRACT, "timeout"),
        (ParsingMemoryExceeded(), False, ProcessingStep.EXTRACT, "memory limit"),
        (ParsingFailed("broken xref table"), False, ProcessingStep.EXTRACT, "broken xref table"),
        (ParsingTimedOut(), True, ProcessingStep.CHUNK, "timeout"),
        (ParsingMemoryExceeded(), True, ProcessingStep.CHUNK, "memory limit"),
    ],
)
def test_parser_errors_fail_the_document_with_the_current_step(
    pipeline: Pipeline,
    error: ParsingFailed,
    after_converted: bool,
    step: ProcessingStep,
    message: str,
) -> None:
    """REQ-ING-3, ADR-0008."""
    document_id = pipeline.upload()

    def fail() -> None:
        raise error

    if after_converted:
        pipeline.parser.after_converted = fail
    else:
        pipeline.parser.before_converted = fail

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.FAILED
    document = pipeline.document(document_id)
    assert document.processing_status is ProcessingStatus.FAILED
    assert (document.processing_step, document.error_message) == (step, message)
    assert pipeline.chunks(document_id) == []


def test_a_missing_original_fails_extract(pipeline: Pipeline) -> None:
    document_id = pipeline.upload()
    del pipeline.objects.objects[original_key(document_id)]

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.FAILED
    document = pipeline.document(document_id)
    assert document.processing_step == ProcessingStep.EXTRACT
    assert document.error_message == "the original is missing"


def test_an_embedding_failure_fails_embed(pipeline: Pipeline) -> None:
    document_id = pipeline.upload()

    def fail() -> None:
        raise EmbeddingFailed("embedding service unavailable")

    pipeline.embedder = HookedEmbedder(fail)

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.FAILED
    document = pipeline.document(document_id)
    assert document.processing_step == ProcessingStep.EMBED
    assert document.error_message == "embedding service unavailable"


class ShortVectorEmbedder(HashingEmbedder):
    def embed_passages(self, texts: Sequence[str], *, timeout: float) -> list[Embedding]:
        return [vector[:-1] for vector in super().embed_passages(texts, timeout=timeout)]


def test_vectors_of_a_wrong_dimension_fail_embed_and_store_nothing(pipeline: Pipeline) -> None:
    document_id = pipeline.upload()
    pipeline.embedder = ShortVectorEmbedder()

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.FAILED
    document = pipeline.document(document_id)
    assert document.processing_step == ProcessingStep.EMBED
    assert document.error_message == "the embedder returned vectors of a wrong dimension"
    assert pipeline.chunks(document_id) == []


def test_a_statement_timeout_fails_index_and_keeps_old_chunks_out(pipeline: Pipeline) -> None:
    document_id = pipeline.upload()
    pipeline.store.chunk_write_fault = StatementTimedOut()

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.FAILED
    document = pipeline.document(document_id)
    assert (document.processing_step, document.error_message) == (ProcessingStep.INDEX, "timeout")
    assert pipeline.chunks(document_id) == []
    # The indexing transaction got the remaining time as its statement limit.
    assert pipeline.store.statement_limits == [LIMITS.timeout.total_seconds()]


def test_one_deadline_covers_all_steps(pipeline: Pipeline) -> None:
    """REQ-ING-3: time used by extraction is missing for the later steps."""
    document_id = pipeline.upload()
    pipeline.parser.after_converted = lambda: pipeline.clock.advance(LIMITS.timeout)

    assert pipeline.processor.process(pipeline.deliver()) is ProcessingOutcome.FAILED
    document = pipeline.document(document_id)
    assert (document.processing_step, document.error_message) == (ProcessingStep.CHUNK, "timeout")


def test_a_stale_worker_writes_nothing_after_another_claimed_the_document(
    pipeline: Pipeline,
) -> None:
    """Fencing (ADR-0007): the first worker was presumed dead and the document reclaimed."""
    document_id = pipeline.upload()
    first_job = pipeline.deliver()
    second: list[ProcessingOutcome] = []

    def recover_and_reclaim() -> None:
        pipeline.clock.advance(LIMITS.lease)
        pipeline.sweep.run_once()
        pipeline.parser.after_converted = None
        second.append(pipeline.processor.process(pipeline.deliver()))

    pipeline.parser.after_converted = recover_and_reclaim

    assert pipeline.processor.process(first_job) is ProcessingOutcome.ABANDONED
    assert second == [ProcessingOutcome.INDEXED]
    document = pipeline.document(document_id)
    assert document.processing_status is ProcessingStatus.INDEXED
    assert document.processing_attempt == 2
    assert len(pipeline.chunks(document_id)) == 2


def test_a_document_that_crashes_the_worker_every_time_fails_after_the_maximum(
    pipeline: Pipeline,
) -> None:
    """ADR-0007: recovery requeues up to max_recoveries, then fails with the recorded step."""
    document_id = pipeline.upload()
    pipeline.parser.after_converted = _crash

    for recovery in range(1, LIMITS.max_recoveries + 1):
        with pytest.raises(WorkerCrashed):
            pipeline.processor.process(pipeline.deliver())
        pipeline.clock.advance(LIMITS.lease)
        assert pipeline.sweep.run_once() == 1
        document = pipeline.document(document_id)
        assert document.processing_status is ProcessingStatus.PENDING
        assert document.recovery_count == recovery
        assert document.enqueue_generation == recovery + 1

    with pytest.raises(WorkerCrashed):
        pipeline.processor.process(pipeline.deliver())
    pipeline.clock.advance(LIMITS.lease)
    assert pipeline.sweep.run_once() == 1

    document = pipeline.document(document_id)
    assert document.processing_status is ProcessingStatus.FAILED
    assert document.processing_step == ProcessingStep.CHUNK
    assert document.error_message == INTERRUPTED_MESSAGE
    assert pipeline.publisher.published == []


def test_the_sweep_waits_for_the_lease_and_ignores_inactive_documents(pipeline: Pipeline) -> None:
    running = pipeline.upload()
    deactivated = pipeline.upload()
    pipeline.parser.after_converted = _crash
    for _ in range(2):
        with pytest.raises(WorkerCrashed):
            pipeline.processor.process(pipeline.deliver())
    pipeline.deactivate(deactivated)

    pipeline.clock.advance(LIMITS.lease - timedelta(seconds=1))
    assert pipeline.sweep.run_once() == 0
    pipeline.clock.advance(timedelta(seconds=1))
    assert pipeline.sweep.run_once() == 1

    assert pipeline.document(running).processing_status is ProcessingStatus.PENDING
    assert pipeline.document(deactivated).processing_status is ProcessingStatus.PROCESSING


def test_a_job_whose_api_stopped_before_publishing_is_published_later(
    pipeline: Pipeline,
) -> None:
    """ADR-0007: the upload committed its outbox job, but no relay published it."""
    document_id = pipeline.upload()
    assert pipeline.publisher.published == []

    # A relay of a restarted (or another) API instance publishes the job.
    restarted = OutboxRelay(pipeline.store.unit_of_work, pipeline.publisher, pipeline.clock)
    assert restarted.relay_once() == 1
    job = pipeline.publisher.take()
    assert job == ProcessingJob(document_id, 1)
    assert pipeline.processor.process(job) is ProcessingOutcome.INDEXED


def test_jobs_that_the_broker_did_not_confirm_stay_in_the_outbox(pipeline: Pipeline) -> None:
    first, second, third = pipeline.upload(), pipeline.upload(), pipeline.upload()
    pipeline.publisher.fail_after = 1

    assert pipeline.relay.relay_once() == 1
    with pipeline.store.unit_of_work() as uow:
        unpublished = {j.document_id for j in uow.outbox.list_unpublished(limit=10)}
    assert len(unpublished) == 2

    pipeline.publisher.fail_after = None
    assert pipeline.relay.relay_once() == 2
    assert {j.document_id for j in pipeline.publisher.published} == {first, second, third}


def test_published_jobs_are_deleted_after_the_retention_period(pipeline: Pipeline) -> None:
    relay = OutboxRelay(
        pipeline.store.unit_of_work, pipeline.publisher, pipeline.clock, retention=timedelta(days=7)
    )
    old = pipeline.upload()
    relay.relay_once()
    pipeline.clock.advance(timedelta(days=6))
    recent = pipeline.upload()
    relay.relay_once()
    unpublished = pipeline.upload()
    pipeline.clock.advance(timedelta(days=1, seconds=1))

    assert relay.clean_up_once() == 1
    assert {key[0] for key in pipeline.store.outbox} == {recent, unpublished}
    assert old not in {key[0] for key in pipeline.store.outbox}


def _crash() -> None:
    raise WorkerCrashed()


def _assert(condition: bool) -> None:
    assert condition


def test_local_summary_only_enriches_embeddings(pipeline: Pipeline) -> None:
    from intellidoc_platform.adapters.outbound.memory.extraction import RecordingExtractionModel

    model = RecordingExtractionModel(lambda _: {"summary": "A contract about spare parts"})
    processor = DocumentProcessor(
        pipeline.store.unit_of_work,
        pipeline.objects,
        pipeline.parser,
        FixedLanguageDetector(TextSearchConfig.GERMAN),
        pipeline.embedder,
        pipeline.clock,
        limits=LIMITS,
        context_model=model,
    )
    document = pipeline.upload()
    assert processor.process(pipeline.deliver()) is ProcessingOutcome.INDEXED
    assert len(model.calls) == 1
    assert model.schemas[0]["properties"] == {
        "summary": {"type": "string", "minLength": 1, "maxLength": 240}
    }
    for chunk in pipeline.store.chunks[document]:
        assert chunk.embedding_version == 3
        assert "spare parts" in chunk.context_text
        assert "spare parts" not in chunk.text
    model.available = False
    second = pipeline.upload()
    assert processor.process(pipeline.deliver()) is ProcessingOutcome.INDEXED
    original = pipeline.store.chunks[second]
    assert all("spare parts" not in c.context_text for c in original)
    assert not processor.refresh_passages(second)
    assert pipeline.store.chunks[second] == original
    model.available = True
    assert processor.refresh_passages(second)
    assert all(c.embedding_version == 3 for c in pipeline.store.chunks[second])
    assert not processor.refresh_passages(second)


def test_legacy_refresh_swaps_only_after_success_and_only_once(pipeline: Pipeline) -> None:
    document = pipeline.upload()
    processor = pipeline.processor
    assert not processor.refresh_passages(document)
    assert processor.process(pipeline.deliver()) is ProcessingOutcome.INDEXED
    legacy = [replace(c, embedding_version=1) for c in pipeline.store.chunks[document]]
    with pipeline.store.unit_of_work() as uow:
        uow.chunks.replace(document, legacy)
        uow.commit()
    pipeline.embedder.available = False
    assert not processor.refresh_passages(document)
    assert pipeline.store.chunks[document] == legacy
    pipeline.embedder.available = True
    assert processor.refresh_passages(document)
    assert all(c.embedding_version == 2 for c in pipeline.store.chunks[document])
    assert not processor.refresh_passages(document)
    assert pipeline.document(document).processing_status is ProcessingStatus.INDEXED
