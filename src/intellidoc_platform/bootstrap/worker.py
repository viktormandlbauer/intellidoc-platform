"""Composition root of the processing worker (ADR-0001, ADR-0007, ADR-0008).

Consumes processing and extraction jobs and dead-lettered jobs, and runs the recovery sweeps at
startup and periodically. Run with ``python -m intellidoc_platform.bootstrap.worker``.
"""

import functools
import logging
import signal
import sys
import threading
from datetime import timedelta
from pathlib import Path
from types import FrameType

from intellidoc_platform.adapters.inbound.worker.consumer import Handlers, JobConsumer
from intellidoc_platform.adapters.outbound.embedding.tei import TeiEmbedder
from intellidoc_platform.adapters.outbound.language.lingua_detector import LinguaLanguageDetector
from intellidoc_platform.adapters.outbound.parsing.child_process import (
    ChildProcessParser,
    docling_converter,
)
from intellidoc_platform.adapters.outbound.postgres.settings import PostgresSystemSettings
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import (
    PostgresUnitOfWork,
    create_database_engine,
)
from intellidoc_platform.adapters.outbound.queue.rabbitmq import decode_job
from intellidoc_platform.adapters.outbound.system.clock import SystemClock
from intellidoc_platform.application.extraction import ExtractionRecoverySweep, FieldExtractor
from intellidoc_platform.application.processing import (
    DocumentProcessor,
    ProcessingLimits,
    RecoverySweep,
)
from intellidoc_platform.bootstrap.background import PeriodicTask
from intellidoc_platform.bootstrap.config import WorkerSettings, broker, object_store
from intellidoc_platform.bootstrap.logs import configure_logging
from intellidoc_platform.bootstrap.providers import Purpose, models
from intellidoc_platform.domain.documents import JobKind, ProcessingJob

logger = logging.getLogger(__name__)


def run(settings: WorkerSettings, stop: threading.Event) -> None:
    engine = create_database_engine(settings.database_url.get_secret_value())

    def unit_of_work() -> PostgresUnitOfWork:
        return PostgresUnitOfWork(engine)

    clock = SystemClock()
    limits = ProcessingLimits(
        timeout=timedelta(seconds=settings.processing_timeout_seconds),
        lease_margin=timedelta(seconds=settings.lease_margin_seconds),
        max_recoveries=settings.max_recoveries,
    )
    parser = ChildProcessParser(
        functools.partial(
            docling_converter, settings.chunk_tokenizer_path, settings.chunk_max_tokens
        ),
        memory_limit_bytes=settings.parser_memory_limit_mb * 1024 * 1024,
        max_documents_per_child=settings.parser_max_documents,
    )
    # Loads the models while the worker connects, so the first document does not wait for it.
    parser.start()
    embedder = TeiEmbedder(
        settings.embedding_url,
        model=settings.embedding_model,
        batch_size=settings.embedding_batch_size,
    )
    processor = DocumentProcessor(
        unit_of_work,
        object_store(settings),
        parser,
        LinguaLanguageDetector(),
        embedder,
        clock,
        limits=limits,
        work_dir=Path(settings.work_dir) if settings.work_dir else None,
    )
    extraction_limits = settings.extraction_limits()
    # Providers with a configured connection; the extraction_provider setting chooses one per
    # job (ADR-0021).
    extraction_models = models(settings, Purpose.EXTRACTION)
    extractor = FieldExtractor(
        unit_of_work,
        PostgresSystemSettings(engine),
        extraction_models,
        embedder,
        clock,
        limits=extraction_limits,
    )
    processing_sweep = RecoverySweep(unit_of_work, clock, limits=limits)
    extraction_sweep = ExtractionRecoverySweep(unit_of_work, clock, limits=extraction_limits)

    def recover() -> int:
        return processing_sweep.run_once() + extraction_sweep.run_once()

    def handle(job: ProcessingJob) -> object:
        if job.kind is JobKind.EXTRACT:
            return extractor.extract(job)
        return processor.process(job)

    def fail_undelivered(job: ProcessingJob) -> object:
        if job.kind is JobKind.EXTRACT:
            return extractor.fail_undelivered(job)
        return processor.fail_undelivered(job)

    sweep = PeriodicTask("recovery sweep", recover, settings.recovery_sweep_seconds)
    queue_broker = broker(settings)
    consumer = JobConsumer(
        queue_broker.connect,
        queue=queue_broker.topology.queue,
        dead_letter_queue=queue_broker.topology.dead_letter_queue,
        decode=decode_job,
        handlers=Handlers(process=handle, fail_undelivered=fail_undelivered),
        stop=stop,
    )
    sweep.start()
    try:
        consumer.run()
    finally:
        sweep.stop()
        parser.close()
        embedder.close()
        for model in extraction_models.values():
            model.close()
        engine.dispose()


def main() -> int:
    settings = WorkerSettings()
    configure_logging(settings.log_level)
    stop = threading.Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        logger.info("Stopping the worker")
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    logger.info("Worker starting")
    run(settings, stop)
    logger.info("Worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
