"""US-3 to US-6 and US-9 end to end against the compose stack: demo steps 2-5 and 11 (mvp.md §2).

Names get a unique suffix, because the stack's database outlives a test run.
"""

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import uuid4

import httpx2
import pytest

from tests.integration.conftest import REPOSITORY_ROOT, bearer, login
from tests.pdfs import TEXT_FILE_BYTES, password_protected_pdf_bytes, pdf_bytes

PASSWORD = "integration-password-1"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

# Run inside the API container, which has the database and object store configuration; prints
# what storage holds for a document, bypassing the API (AC-9.4).
_INSPECT_STORAGE = """
import json, sys
from sqlalchemy import text
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import create_database_engine
from intellidoc_platform.bootstrap.config import ApiSettings, object_store
from intellidoc_platform.domain.documents import original_key
settings = ApiSettings()
engine = create_database_engine(settings.database_url.get_secret_value())
with engine.connect() as connection:
    row = connection.execute(
        text("SELECT active, sha256 FROM documents WHERE id = :id"), {"id": sys.argv[1]}
    ).one()
size = object_store(settings).head(original_key(sys.argv[1]))
print(json.dumps({"active": row.active, "sha256": row.sha256, "object_size": size}))
"""


@dataclass
class Demo:
    """The actors and repositories of the demo scenario, created with unique names."""

    client: httpx2.Client
    headers: dict[str, dict[str, str]]
    usernames: dict[str, str]
    r1: str
    r2: str

    def documents(self, actor: str, repository: str) -> httpx2.Response:
        return self.client.get(f"/repositories/{repository}/documents", headers=self.headers[actor])

    def upload(self, actor: str, repository: str, content: bytes, filename: str) -> httpx2.Response:
        return self.client.post(
            f"/repositories/{repository}/documents",
            files={"file": (filename, content, "application/pdf")},
            headers=self.headers[actor],
        )

    def set_role(self, actor: str, repository: str, user: str, role: str) -> httpx2.Response:
        return self.client.put(
            f"/repositories/{repository}/members/{self.usernames[user]}",
            json={"role": role},
            headers=self.headers[actor],
        )


@pytest.fixture
def demo(client: httpx2.Client, admin: dict[str, str]) -> Demo:
    """Demo step 2: the Global Admin creates users and the repositories R1 and R2."""
    suffix = uuid4().hex[:8]
    usernames = {name: f"{name}-{suffix}" for name in ["alice", "bob", "carol", "dave"]}
    for username in usernames.values():
        response = client.post(
            "/users", json={"username": username, "password": PASSWORD}, headers=admin
        )
        assert response.status_code == 201, response.text
    headers = {"admin": admin} | {
        name: bearer(login(client, username, PASSWORD)) for name, username in usernames.items()
    }
    repositories = {}
    for key, name in [("r1", f"Legal {suffix}"), ("r2", f"HR {suffix}")]:
        response = client.post("/repositories", json={"name": name}, headers=admin)
        assert response.status_code == 201, response.text
        repositories[key] = response.json()["id"]
    listed = client.get("/repositories", params={"limit": 200}, headers=admin).json()
    assert {repositories["r1"], repositories["r2"]} <= {r["id"] for r in listed["items"]}
    return Demo(client, headers, usernames, **repositories)


def test_ac_3_2_duplicate_repository_name_returns_409(
    client: httpx2.Client, admin: dict[str, str]
) -> None:
    name = f"Finance {uuid4().hex[:8]}"
    assert client.post("/repositories", json={"name": name}, headers=admin).status_code == 201

    response = client.post("/repositories", json={"name": name.upper()}, headers=admin)

    assert response.status_code == 409
    assert response.json()["code"] == "repository_name_taken"


def test_demo_steps_2_to_5_and_11(demo: Demo) -> None:
    # Step 3: alice becomes Repo Admin of R1, dave Reader in R2.
    assert demo.set_role("admin", demo.r1, "alice", "repo_admin").status_code == 200
    assert demo.set_role("admin", demo.r2, "dave", "reader").status_code == 200
    alice_r2 = demo.client.get(f"/repositories/{demo.r2}", headers=demo.headers["alice"])
    assert alice_r2.status_code == 404

    # Step 4: alice makes bob Contributor and carol Reader in R1; members are listed with roles.
    assert demo.set_role("alice", demo.r1, "bob", "contributor").status_code == 200
    assert demo.set_role("alice", demo.r1, "carol", "reader").status_code == 200
    members = demo.client.get(
        f"/repositories/{demo.r1}/members", headers=demo.headers["alice"]
    ).json()
    assert {(m["username"], m["role"]) for m in members["items"]} == {
        (demo.usernames["alice"], "repo_admin"),
        (demo.usernames["bob"], "contributor"),
        (demo.usernames["carol"], "reader"),
    }

    # Step 5: bob uploads five PDFs and a renamed text file.
    contents = [pdf_bytes(pages=i + 1, title=f"Demo document {i}") for i in range(5)]
    uploaded = []
    for index, content in enumerate(contents):
        response = demo.upload("bob", demo.r1, content, f"document-{index}.pdf")
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "pending"
        assert body["sha256"] == hashlib.sha256(content).hexdigest()
        assert body["uploader"]["username"] == demo.usernames["bob"]
        uploaded.append(body)
    fake = demo.upload("bob", demo.r1, TEXT_FILE_BYTES, "notes.pdf")
    assert fake.status_code == 415
    assert fake.json()["code"] == "unsupported_document"

    listing = demo.documents("carol", demo.r1).json()
    assert listing["total"] == 5
    assert {d["id"] for d in listing["items"]} == {d["id"] for d in uploaded}

    # AC-6.2 and AC-6.3: carol downloads the original; dave gets 404.
    first = uploaded[0]
    download = demo.client.get(f"/documents/{first['id']}/content", headers=demo.headers["carol"])
    assert download.status_code == 200
    assert hashlib.sha256(download.content).hexdigest() == first["sha256"]
    assert download.content == contents[0]
    dave = demo.client.get(f"/documents/{first['id']}/content", headers=demo.headers["dave"])
    assert dave.status_code == 404
    assert demo.documents("dave", demo.r1).status_code == 404

    # Step 11: bob deactivates one of his documents; it is gone from list and download.
    response = demo.client.post(f"/documents/{first['id']}/deactivate", headers=demo.headers["bob"])
    assert response.status_code == 204
    listing = demo.documents("carol", demo.r1).json()
    assert listing["total"] == 4
    assert first["id"] not in {d["id"] for d in listing["items"]}
    gone = demo.client.get(f"/documents/{first['id']}/content", headers=demo.headers["carol"])
    assert gone.status_code == 404

    docker = shutil.which("docker")
    if docker:
        # AC-9.4: original and metadata are still in storage.
        command = [docker, "compose", "exec", "-T", "api", "python", "-c", _INSPECT_STORAGE]
        result = subprocess.run(  # noqa: S603  # fixed command; the argument is a document ID
            [*command, first["id"]],
            cwd=REPOSITORY_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        stored = json.loads(result.stdout)
        assert stored == {
            "active": False,
            "sha256": first["sha256"],
            "object_size": len(contents[0]),
        }


def test_ac_4_2_reader_cannot_upload_and_ac_9_2_contributor_only_own(demo: Demo) -> None:
    demo.set_role("admin", demo.r1, "alice", "repo_admin")
    demo.set_role("alice", demo.r1, "bob", "contributor")
    demo.set_role("alice", demo.r1, "carol", "reader")

    assert demo.upload("carol", demo.r1, pdf_bytes(), "a.pdf").status_code == 403
    alices = demo.upload("alice", demo.r1, pdf_bytes(), "a.pdf").json()["id"]
    response = demo.client.post(f"/documents/{alices}/deactivate", headers=demo.headers["bob"])
    assert response.status_code == 403
    response = demo.client.post(f"/documents/{alices}/deactivate", headers=demo.headers["alice"])
    assert response.status_code == 204


def test_large_pdf_round_trip_keeps_every_byte(demo: Demo) -> None:
    """A 20 MB original is streamed into RustFS and back unchanged (ADR-0011, ADR-0012)."""
    content = pdf_bytes() + b"%" + os.urandom(20 * 1024 * 1024)

    uploaded = demo.upload("admin", demo.r1, content, "large.pdf")

    assert uploaded.status_code == 201, uploaded.text
    document_id = uploaded.json()["id"]
    digest = hashlib.sha256()
    with demo.client.stream(
        "GET", f"/documents/{document_id}/content", headers=demo.headers["admin"]
    ) as download:
        assert download.status_code == 200
        assert download.headers["Content-Length"] == str(len(content))
        for chunk in download.iter_bytes():
            digest.update(chunk)
    assert digest.hexdigest() == hashlib.sha256(content).hexdigest() == uploaded.json()["sha256"]


def test_password_protected_pdf_returns_415(demo: Demo) -> None:
    response = demo.upload("admin", demo.r1, password_protected_pdf_bytes(), "secret.pdf")

    assert response.status_code == 415


def test_ac_5_3_upload_above_the_limit_streamed_without_length_returns_413(demo: Demo) -> None:
    boundary = "intellidoc-integration"
    head = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="big.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n%PDF-1.7\n"
    ).encode()

    def body() -> Iterator[bytes]:
        yield head
        chunk = b"x" * (1024 * 1024)
        for _ in range(MAX_UPLOAD_BYTES // len(chunk) + 1):
            yield chunk
        yield f"\r\n--{boundary}--\r\n".encode()

    response = demo.client.post(
        f"/repositories/{demo.r1}/documents",
        content=body(),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            **demo.headers["admin"],
        },
    )

    assert response.status_code == 413
    assert response.json()["code"] == "document_too_large"
    assert demo.documents("admin", demo.r1).json()["total"] == 0
