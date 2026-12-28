"""Processing status transitions of REQ-ING-2 and the document's processing rules (ADR-0007)."""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from intellidoc_platform.domain.documents import (
    ALLOWED_TRANSITIONS,
    INTERRUPTED_MESSAGE,
    Document,
    InvalidTransition,
    ProcessingStatus,
    ProcessingStep,
    Recovery,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
LEASE = timedelta(minutes=11)

S = ProcessingStatus
REQUIRED = {
    (S.PENDING, S.PROCESSING),
    (S.PROCESSING, S.INDEXED),
    (S.PROCESSING, S.FAILED),
    (S.FAILED, S.PENDING),
    (S.PROCESSING, S.PENDING),
    (S.PENDING, S.FAILED),
}


def document(status: ProcessingStatus = S.PENDING, **fields: object) -> Document:
    return Document(
        id=uuid4(),
        repository_id=uuid4(),
        uploader_id=uuid4(),
        name="a.pdf",
        size_bytes=1,
        sha256=hashlib.sha256(b"a").hexdigest(),
        uploaded_at=NOW,
        processing_status=status,
        **fields,  # type: ignore[arg-type]  # test helper passes Document fields through
    )


def test_allowed_transitions_are_exactly_those_of_req_ing_2() -> None:
    allowed = {(a, b) for a, targets in ALLOWED_TRANSITIONS.items() for b in targets}
    assert allowed == REQUIRED


@pytest.mark.parametrize(
    ("current", "target"),
    [(a, b) for a in S for b in S if (a, b) not in REQUIRED],
)
def test_other_transitions_are_rejected(
    current: ProcessingStatus, target: ProcessingStatus
) -> None:
    with pytest.raises(InvalidTransition):
        document(current)._move(target)


def test_claim_starts_extract_and_increments_the_attempt() -> None:
    doc = document()

    assert doc.claim(1, NOW)
    assert doc.processing_status is S.PROCESSING
    assert doc.processing_attempt == 1
    assert doc.processing_started_at == NOW
    assert doc.processing_step == ProcessingStep.EXTRACT


@pytest.mark.parametrize(
    "doc",
    [
        document(S.PROCESSING),
        document(S.INDEXED),
        document(S.FAILED),
        document(active=False),
        document(enqueue_generation=2),
    ],
    ids=["processing", "indexed", "failed", "inactive", "older generation"],
)
def test_claim_fails_unless_pending_active_and_current(doc: Document) -> None:
    before = (doc.processing_status, doc.processing_attempt)

    assert not doc.claim(1, NOW)
    assert (doc.processing_status, doc.processing_attempt) == before


def test_writes_of_a_stale_attempt_change_nothing() -> None:
    doc = document()
    doc.claim(1, NOW)

    assert not doc.record_step(0, ProcessingStep.CHUNK)
    assert not doc.fail(2, ProcessingStep.CHUNK, "x")
    assert not doc.mark_indexed(2)
    assert doc.processing_status is S.PROCESSING
    assert doc.processing_step == ProcessingStep.EXTRACT


def test_an_inactive_document_is_never_indexed_or_failed() -> None:
    doc = document()
    doc.claim(1, NOW)
    doc.active = False

    assert not doc.mark_indexed(1)
    assert not doc.fail(1, ProcessingStep.INDEX, "x")
    assert doc.processing_status is S.PROCESSING


def test_dead_lettered_job_fails_a_pending_document_of_its_generation_only() -> None:
    stale = document(enqueue_generation=2)
    assert not stale.fail_undelivered(1)

    doc = document()
    assert doc.fail_undelivered(1)
    assert doc.processing_status is S.FAILED
    assert doc.processing_step == ProcessingStep.DELIVER


def test_dead_lettered_job_leaves_an_inactive_document_alone() -> None:
    doc = document()
    doc.active = False

    assert not doc.fail_undelivered(1)
    assert doc.processing_status is S.PENDING
    assert doc.processing_step is None


def test_recover_requeues_with_the_next_generation_until_the_maximum() -> None:
    doc = document()
    doc.claim(1, NOW)

    assert doc.recover(NOW + LEASE - timedelta(seconds=1), LEASE, 1) is Recovery.NOT_DUE
    assert doc.recover(NOW + LEASE, LEASE, 1) is Recovery.REQUEUED
    assert doc.processing_status is S.PENDING
    assert (doc.enqueue_generation, doc.recovery_count) == (2, 1)

    doc.claim(2, NOW)
    doc.record_step(2, ProcessingStep.CHUNK)
    assert doc.recover(NOW + LEASE, LEASE, 1) is Recovery.FAILED
    assert doc.processing_status is S.FAILED
    assert doc.processing_step == ProcessingStep.CHUNK
    assert doc.error_message == INTERRUPTED_MESSAGE
    # The fencing number is never reset.
    assert doc.processing_attempt == 2
