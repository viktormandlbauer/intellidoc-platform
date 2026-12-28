"""The processing pipeline against the compose stack (REQ-ING-1..4, NFR-7, ADR-0007, ADR-0008).

Uploads go through the API; processing fields and chunks are read from PostgreSQL inside a
container, because the API exposes only the status (step and message: REQ-ING-5, later). The
kill tests stop and restart services of the stack and restore them before they return.
"""

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import httpx2
import pytest

from tests.integration.conftest import REPOSITORY_ROOT, IntegrationSettings
from tests.pdfs import scanned_pdf_bytes, text_pdf_bytes

# Generous: the first document also waits for the parser to load its models, and OCR on a CI
# runner is slow. NFR-2 is measured separately.
PROCESSING_WAIT_SECONDS = 600

# Run inside a container of the stack; prints a document's processing fields and its chunks.
_INSPECT = """
import json, sys
from sqlalchemy import text
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import create_database_engine
from intellidoc_platform.bootstrap.config import _Settings
engine = create_database_engine(_Settings().database_url.get_secret_value())
with engine.connect() as connection:
    document = connection.execute(text(
        "SELECT processing_status, processing_step, error_message, processing_attempt,"
        " recovery_count, enqueue_generation FROM documents WHERE id = :id"
    ), {"id": sys.argv[1]}).one()
    chunks = connection.execute(text(
        "SELECT seq, page, text, headings, text_search_config, embedding_model,"
        " vector_dims(embedding) AS dimensions, vector_norm(embedding) AS norm FROM chunks"
        " WHERE document_id = :id ORDER BY seq"
    ), {"id": sys.argv[1]}).all()
print(json.dumps({
    **document._asdict(),
    "chunks": [{**c._asdict(), "headings": list(c.headings)} for c in chunks],
}))
"""


def _docker() -> str:
    docker = shutil.which("docker")
    if docker is None:
        if os.environ.get("CI"):
            pytest.fail("docker is needed for the processing integration tests")
        pytest.skip("docker is not available")
    return docker


def compose(*args: str) -> str:
    result = subprocess.run(  # noqa: S603  # fixed docker compose commands
        [_docker(), "compose", *args],
        cwd=REPOSITORY_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def inspect(document_id: str, *, service: str = "api") -> dict[str, Any]:
    output = compose("exec", "-T", service, "python", "-c", _INSPECT, document_id)
    result: dict[str, Any] = json.loads(output)
    return result


def wait_for(condition: Callable[[], bool], seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"Timed out after {seconds} s waiting for {what}")
        time.sleep(1)


@pytest.fixture
def repository(client: httpx2.Client, admin: dict[str, str]) -> str:
    response = client.post(
        "/repositories", json={"name": f"Processing {uuid4().hex[:8]}"}, headers=admin
    )
    assert response.status_code == 201, response.text
    repository_id: str = response.json()["id"]
    return repository_id


class Uploads:
    def __init__(self, client: httpx2.Client, admin: dict[str, str], repository: str) -> None:
        self.client = client
        self.admin = admin
        self.repository = repository

    def upload(self, content: bytes, filename: str = "contract.pdf") -> str:
        response = self.client.post(
            f"/repositories/{self.repository}/documents",
            files={"file": (filename, content, "application/pdf")},
            headers=self.admin,
        )
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "pending"
        document_id: str = response.json()["id"]
        return document_id

    def status(self, document_id: str) -> str | None:
        try:
            response = self.client.get(f"/documents/{document_id}", headers=self.admin)
        except httpx2.TransportError:
            return None  # the API is restarting
        status: str = response.json()["status"]
        return status

    def wait_until_finished(
        self, document_id: str, seconds: float = PROCESSING_WAIT_SECONDS
    ) -> str:
        wait_for(
            lambda: self.status(document_id) in {"indexed", "failed"},
            seconds,
            f"document {document_id} to finish processing",
        )
        status = self.status(document_id)
        assert status is not None
        return status


@pytest.fixture
def uploads(client: httpx2.Client, admin: dict[str, str], repository: str) -> Uploads:
    return Uploads(client, admin, repository)


CONTRACT_PAGES = [
    [
        "Rahmenvertrag 2024-117",
        "Dieser Vertrag regelt die Lieferung von Waren zwischen den Parteien.",
        "Die Laufzeit des Vertrages betraegt drei Jahre ab Unterzeichnung.",
    ],
    [
        "Kuendigung",
        "Der Vertrag kann mit einer Frist von drei Monaten zum Quartalsende gekuendigt werden.",
    ],
]


def test_ac_5_4_uploaded_pdf_passes_through_processing_and_is_indexed(uploads: Uploads) -> None:
    document_id = uploads.upload(text_pdf_bytes(CONTRACT_PAGES))

    assert uploads.wait_until_finished(document_id) == "indexed"

    stored = inspect(document_id)
    # Claimed once (pending -> processing), then indexed with step index recorded.
    assert stored["processing_attempt"] == 1
    assert stored["processing_step"] == "index"
    assert stored["error_message"] is None
    chunks = stored["chunks"]
    assert chunks, "an indexed document with text has chunks"
    assert {c["text_search_config"] for c in chunks} == {"german"}
    text = "\n".join(c["text"] for c in chunks)
    assert "Rahmenvertrag 2024-117" in text
    assert "Quartalsende" in text
    assert {c["page"] for c in chunks} == {1, 2}
    termination = next(c for c in chunks if "Quartalsende" in c["text"])
    assert termination["page"] == 2
    # Every chunk has a unit-length bge-m3 vector (ADR-0014).
    assert {(c["embedding_model"], c["dimensions"]) for c in chunks} == {("BAAI/bge-m3", 1024)}
    assert all(abs(c["norm"] - 1) < 1e-3 for c in chunks)


def test_ac_5_5_scanned_pdf_is_found_by_a_word_of_its_first_page(uploads: Uploads) -> None:
    """REQ-ING-1: the text of a scan without a text layer is extracted with OCR and searchable."""
    document_id = uploads.upload(scanned_pdf_bytes(CONTRACT_PAGES[:1]), "scan.pdf")

    assert uploads.wait_until_finished(document_id) == "indexed"

    text = "\n".join(c["text"] for c in inspect(document_id)["chunks"])
    assert "Rahmenvertrag" in text
    assert "2024-117" in text
    assert "Lieferung" in text
    response = uploads.client.post(
        "/search",
        json={"query": "Lieferung", "repository_ids": [uploads.repository]},
        headers=uploads.admin,
    )
    assert response.status_code == 200, response.text
    hits = response.json()["items"]
    assert [hit["document_id"] for hit in hits] == [document_id]
    assert hits[0]["page"] == 1


def test_short_scan_read_as_headings_only_keeps_its_text(uploads: Uploads) -> None:
    """Layout analysis reads short scanned lines as headings; their words must still be indexed."""
    pages = [["Lieferschein", "Kundennummer 4711 Hamburg"]]
    document_id = uploads.upload(scanned_pdf_bytes(pages), "short-scan.pdf")

    assert uploads.wait_until_finished(document_id) == "indexed"

    text = "\n".join(c["text"] for c in inspect(document_id)["chunks"])
    assert "Lieferschein" in text
    assert "4711" in text


def test_api_killed_after_commit_before_publishing_is_processed_after_restart(
    uploads: Uploads,
) -> None:
    """ADR-0007: with the broker down, the upload commits its outbox job; the API dies before
    publishing it; after the restart the relay publishes it and the document is processed.
    """
    compose("stop", "rabbitmq")
    try:
        document_id = uploads.upload(text_pdf_bytes(CONTRACT_PAGES))
        time.sleep(3)  # several relay runs fail to publish
        assert uploads.status(document_id) == "pending"
        compose("kill", "api")
    finally:
        compose("up", "--detach", "--wait", "rabbitmq", "api")

    assert uploads.wait_until_finished(document_id) == "indexed"


@pytest.fixture
def restore_worker() -> Iterator[None]:
    yield
    compose("up", "--detach", "worker")


def test_nfr_7_worker_killed_during_processing_finishes_after_restart(
    uploads: Uploads, settings: IntegrationSettings, restore_worker: None
) -> None:
    """ADR-0007: the document reaches indexed or failed within three processing timeouts."""
    timeout = settings.intellidoc_processing_timeout_seconds
    pages = [[f"Seite {n}", *CONTRACT_PAGES[0][1:]] for n in range(1, 7)]
    document_id = uploads.upload(scanned_pdf_bytes(pages), "long-scan.pdf")
    wait_for(
        lambda: uploads.status(document_id) != "pending",
        PROCESSING_WAIT_SECONDS,
        "the worker to claim the document",
    )
    compose("kill", "worker")
    killed_while_processing = uploads.status(document_id) == "processing"
    compose("up", "--detach", "worker")

    status = uploads.wait_until_finished(document_id, seconds=3 * timeout + 60)

    assert status in {"indexed", "failed"}
    if killed_while_processing:
        stored = inspect(document_id)
        assert stored["recovery_count"] == 1
        assert stored["enqueue_generation"] == 2
