"""The HTTP API wired with in-memory adapters and the base state of requirements.md §3.2."""

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient

from intellidoc_platform.adapters.inbound.http.app import create_app
from intellidoc_platform.adapters.inbound.http.dependencies import ApiServices
from intellidoc_platform.adapters.inbound.http.paths import API_PREFIX
from intellidoc_platform.adapters.outbound.auth.jwt_tokens import JwtTokens
from intellidoc_platform.adapters.outbound.memory.clock import ManualClock
from intellidoc_platform.adapters.outbound.memory.health import InMemoryHealthProbe
from intellidoc_platform.adapters.outbound.memory.metadata import (
    InMemoryStore,
    InMemoryTransactionStatus,
)
from intellidoc_platform.adapters.outbound.memory.objects import InMemoryObjectStore
from intellidoc_platform.adapters.outbound.pdf.pdfium_validator import PdfiumValidator
from intellidoc_platform.application.auth import Login
from intellidoc_platform.application.documents import DocumentManagement
from intellidoc_platform.application.repositories import RepositoryManagement
from intellidoc_platform.application.users import UserManagement
from intellidoc_platform.domain.documents import Document, ProcessingStatus, original_key
from intellidoc_platform.domain.repositories import Repository, RepositoryName, Role
from intellidoc_platform.domain.users import User
from tests.helpers import JWT_SECRET, PASSWORD, add_users, fast_hasher, make_user
from tests.pdfs import pdf_bytes

# Absolute URLs below ROOT reach routes outside the API prefix, e.g. f"{ROOT}/openapi.json".
ROOT = "http://testserver"
# Small, so the size limit is cheap to exceed in tests.
MAX_UPLOAD_BYTES = 256 * 1024


class SpyHasher:
    """Argon2 with minimal cost that counts calls to ``verify``."""

    def __init__(self) -> None:
        self._hasher = fast_hasher()
        self.verify_calls = 0

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        self.verify_calls += 1
        return self._hasher.verify(password_hash, password)


@dataclass
class Api:
    client: TestClient
    store: InMemoryStore
    objects: InMemoryObjectStore
    transaction_status: InMemoryTransactionStatus
    clock: ManualClock
    hasher: SpyHasher
    health: InMemoryHealthProbe
    upload_dir: Path
    users: dict[str, User]
    repositories: dict[str, Repository]
    documents: dict[str, Document]

    def login(self, username: str, password: str = PASSWORD) -> str:
        response = self.client.post(
            "/auth/token", data={"username": username, "password": password}
        )
        assert response.status_code == 200, response.text
        token: str = response.json()["access_token"]
        return token

    def headers(self, username: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.login(username)}"}

    def stored(self, username: str) -> User:
        return self.store.users[self.users[username].id]

    def stored_document(self, document_id: UUID | str) -> Document:
        return self.store.documents[UUID(str(document_id))]

    def upload(
        self,
        username: str,
        repository: str,
        content: bytes,
        *,
        filename: str = "contract.pdf",
        content_type: str = "application/pdf",
    ) -> httpx2.Response:
        return self.client.post(
            f"/repositories/{self.repositories[repository].id}/documents",
            files={"file": (filename, content, content_type)},
            headers=self.headers(username),
        )


# Base state of requirements.md §3.2.
BASE_USERS = ["admin", "alice", "bob", "carol", "dave", "erin"]
D1_CONTENT = pdf_bytes(title="Rahmenvertrag 2024-117")


@pytest.fixture
def api(tmp_path: Path) -> Iterator[Api]:
    store = InMemoryStore()
    objects = InMemoryObjectStore()
    transaction_status = InMemoryTransactionStatus(store)
    clock = ManualClock()
    hasher = SpyHasher()
    health = InMemoryHealthProbe()
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    tokens = JwtTokens(
        secret=JWT_SECRET,
        lifetime=timedelta(minutes=60),
        clock=clock,
        unit_of_work=store.unit_of_work,
    )
    services = ApiServices(
        authenticator=tokens,
        clock=clock,
        health=health,
        login=Login(store.unit_of_work, hasher, tokens),
        users=UserManagement(store.unit_of_work, hasher),
        repositories=RepositoryManagement(store.unit_of_work),
        documents=DocumentManagement(
            store.unit_of_work,
            objects,
            PdfiumValidator(),
            transaction_status,
            clock,
            max_upload_bytes=MAX_UPLOAD_BYTES,
        ),
        upload_temp_dir=str(upload_dir),
    )
    users = {
        name: make_user(name, is_global_admin=name == "admin", hasher=hasher._hasher)
        for name in BASE_USERS
    }
    add_users(store.unit_of_work, *users.values())
    repositories = {
        "R1": Repository(id=uuid4(), name=RepositoryName("Legal")),
        "R2": Repository(id=uuid4(), name=RepositoryName("HR")),
    }
    d1 = Document(
        id=uuid4(),
        repository_id=repositories["R1"].id,
        uploader_id=users["bob"].id,
        name="Rahmenvertrag.pdf",
        size_bytes=len(D1_CONTENT),
        sha256=hashlib.sha256(D1_CONTENT).hexdigest(),
        uploaded_at=clock.now() - timedelta(days=1),
        processing_status=ProcessingStatus.INDEXED,
    )
    with store.unit_of_work() as uow:
        for repository in repositories.values():
            uow.repositories.add(repository)
        for username, repository, role in [
            ("alice", "R1", Role.REPO_ADMIN),
            ("bob", "R1", Role.CONTRIBUTOR),
            ("carol", "R1", Role.READER),
            ("dave", "R2", Role.READER),
        ]:
            uow.memberships.set_role(repositories[repository].id, users[username].id, role)
        uow.documents.add(d1)
        uow.commit()
    objects.objects[original_key(d1.id)] = D1_CONTENT
    # Relative request paths are resolved under the API prefix, e.g. "/users" -> "/api/v1/users".
    with TestClient(create_app(services), base_url=f"{ROOT}{API_PREFIX}") as client:
        yield Api(
            client=client,
            store=store,
            objects=objects,
            transaction_status=transaction_status,
            clock=clock,
            hasher=hasher,
            health=health,
            upload_dir=upload_dir,
            users=users,
            repositories=repositories,
            documents={"D1": d1},
        )
