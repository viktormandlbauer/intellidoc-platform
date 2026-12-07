"""Contract of the DocumentParser's child process (ADR-0008), with stub converters.

The real converter (Docling with Tesseract) needs its models and Tesseract; it is checked in the
integration tests against the compose stack.
"""

import hashlib
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from intellidoc_platform.adapters.outbound.embedding.noop import NoOpEmbedder
from intellidoc_platform.adapters.outbound.memory.clock import ManualClock
from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.adapters.outbound.memory.objects import InMemoryObjectStore
from intellidoc_platform.adapters.outbound.memory.processing import FixedLanguageDetector
from intellidoc_platform.adapters.outbound.parsing.child_process import ChildProcessParser
from intellidoc_platform.application.ports import (
    ParsingFailed,
    ParsingMemoryExceeded,
    ParsingTimedOut,
)
from intellidoc_platform.application.processing import (
    DocumentProcessor,
    ProcessingLimits,
    ProcessingOutcome,
)
from intellidoc_platform.domain.documents import (
    Document,
    ProcessingJob,
    ProcessingStatus,
    ProcessingStep,
    original_key,
)
from intellidoc_platform.domain.repositories import Repository, RepositoryName
from tests import parsing_stubs as stubs
from tests.helpers import add_users, make_user

TIMEOUT = 3.0
# Covers the poll interval, killing the child and joining it.
MARGIN = 2.0


@pytest.fixture
def parser() -> Iterator[ChildProcessParser]:
    parser = ChildProcessParser(
        stubs.stub_converter,
        memory_limit_bytes=256 * 1024 * 1024,
        max_documents_per_child=50,
        poll_seconds=0.05,
    )
    parser.start()
    yield parser
    parser.close()


@pytest.fixture
def document(tmp_path: Path) -> "StubFile":
    return StubFile(tmp_path)


class StubFile:
    """Writes a stub instruction as the "PDF" to parse."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._count = 0

    def __call__(self, instruction: bytes) -> Path:
        self._count += 1
        path = self._directory / f"{self._count}.pdf"
        path.write_bytes(instruction)
        return path


class Progress:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1


def _parse(parser: ChildProcessParser, path: Path, progress: Progress | None = None) -> list[str]:
    chunks = parser.parse(path, timeout=TIMEOUT, on_converted=progress or Progress())
    return [chunk.text for chunk in chunks]


def test_returns_chunks_and_reports_the_end_of_conversion(
    parser: ChildProcessParser, document: StubFile
) -> None:
    progress = Progress()

    chunks = parser.parse(document(stubs.OK), timeout=TIMEOUT, on_converted=progress)

    assert [(c.text, c.page, c.headings) for c in chunks] == [
        ("Rahmenvertrag 2024-117", 1, ("Rahmenvertrag",))
    ]
    assert progress.calls == 1


def test_a_hanging_conversion_is_killed_at_the_deadline_and_the_next_document_works(
    parser: ChildProcessParser, document: StubFile
) -> None:
    """ADR-0008: the document fails within timeout plus a small margin."""
    progress = Progress()
    started = time.monotonic()

    with pytest.raises(ParsingTimedOut):
        parser.parse(document(stubs.HANG_IN_EXTRACT), timeout=TIMEOUT, on_converted=progress)

    assert time.monotonic() - started < TIMEOUT + MARGIN
    assert progress.calls == 0
    assert _parse(parser, document(stubs.OK)) == ["Rahmenvertrag 2024-117"]


def test_a_hang_after_conversion_times_out_after_the_progress_report(
    parser: ChildProcessParser, document: StubFile
) -> None:
    """ADR-0008: the caller has recorded step ``chunk`` when the timeout hits."""
    progress = Progress()

    with pytest.raises(ParsingTimedOut):
        parser.parse(document(stubs.HANG_IN_CHUNK), timeout=TIMEOUT, on_converted=progress)

    assert progress.calls == 1
    assert _parse(parser, document(stubs.OK)) == ["Rahmenvertrag 2024-117"]


def test_a_child_above_the_memory_limit_is_killed_and_the_next_document_works(
    parser: ChildProcessParser, document: StubFile
) -> None:
    with pytest.raises(ParsingMemoryExceeded):
        parser.parse(document(stubs.ALLOCATE), timeout=30, on_converted=Progress())

    assert _parse(parser, document(stubs.OK)) == ["Rahmenvertrag 2024-117"]


def test_a_crashing_child_fails_the_document_and_is_replaced(
    parser: ChildProcessParser, document: StubFile
) -> None:
    with pytest.raises(ParsingFailed, match=r"exited unexpectedly \(exit code 3\)"):
        _parse(parser, document(stubs.CRASH))

    assert _parse(parser, document(stubs.OK)) == ["Rahmenvertrag 2024-117"]


def test_an_error_in_the_converter_is_reported_and_the_child_is_kept(
    parser: ChildProcessParser, document: StubFile
) -> None:
    before = _parse(parser, document(stubs.PID))

    with pytest.raises(ParsingFailed, match="ValueError: broken xref table"):
        _parse(parser, document(stubs.RAISE))

    assert _parse(parser, document(stubs.PID)) == before


def test_the_child_is_replaced_after_the_configured_number_of_documents(
    document: StubFile,
) -> None:
    parser = ChildProcessParser(stubs.stub_converter, max_documents_per_child=2, poll_seconds=0.05)
    try:
        pids = [_parse(parser, document(stubs.PID))[0] for _ in range(3)]
    finally:
        parser.close()

    assert pids[0] == pids[1] != pids[2]


def test_a_converter_that_cannot_start_fails_every_document(document: StubFile) -> None:
    parser = ChildProcessParser(stubs.failing_converter, poll_seconds=0.05)
    try:
        with pytest.raises(ParsingFailed, match="could not start: RuntimeError: models not found"):
            _parse(parser, document(stubs.OK))
    finally:
        parser.close()


def test_an_error_in_the_progress_callback_propagates_and_the_child_is_replaced(
    parser: ChildProcessParser, document: StubFile
) -> None:
    class Abandoned(Exception):
        pass

    def abandon() -> None:
        raise Abandoned()

    before = _parse(parser, document(stubs.PID))
    with pytest.raises(Abandoned):
        parser.parse(document(stubs.HANG_IN_CHUNK), timeout=TIMEOUT, on_converted=abandon)

    assert _parse(parser, document(stubs.PID)) != before


def test_adr_0008_timeout_in_chunk_fails_the_document_and_the_worker_takes_the_next(
    parser: ChildProcessParser,
) -> None:
    """The pipeline with a real child: step ``chunk``, message "timeout", then the next one."""
    store, objects, clock = InMemoryStore(), InMemoryObjectStore(), ManualClock()
    uploader = make_user("bob")
    add_users(store.unit_of_work, uploader)
    repository = Repository(id=uuid4(), name=RepositoryName("Legal"))
    documents = []
    with store.unit_of_work() as uow:
        uow.repositories.add(repository)
        for content in (stubs.HANG_IN_CHUNK, stubs.OK):
            document = Document(
                id=uuid4(),
                repository_id=repository.id,
                uploader_id=uploader.id,
                name="a.pdf",
                size_bytes=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                uploaded_at=clock.now(),
            )
            uow.documents.add(document)
            objects.objects[original_key(document.id)] = content
            documents.append(document.id)
        uow.commit()
    processor = DocumentProcessor(
        store.unit_of_work,
        objects,
        parser,
        FixedLanguageDetector(),
        NoOpEmbedder(),
        clock,
        limits=ProcessingLimits(timeout=timedelta(seconds=TIMEOUT)),
    )

    hanging, next_one = (processor.process(ProcessingJob(d, 1)) for d in documents)

    assert (hanging, next_one) == (ProcessingOutcome.FAILED, ProcessingOutcome.INDEXED)
    failed = store.documents[documents[0]]
    assert failed.processing_status is ProcessingStatus.FAILED
    assert (failed.processing_step, failed.error_message) == (ProcessingStep.CHUNK, "timeout")
    assert store.documents[documents[1]].processing_status is ProcessingStatus.INDEXED
