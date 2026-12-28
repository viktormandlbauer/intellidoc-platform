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
from intellidoc_platform.adapters.outbound.memory.answers import (
    InMemorySystemSettings,
    RecordingAnswerModel,
)
from intellidoc_platform.adapters.outbound.memory.clock import ManualClock
from intellidoc_platform.adapters.outbound.memory.health import InMemoryHealthProbe
from intellidoc_platform.adapters.outbound.memory.layout import InMemoryLayout
from intellidoc_platform.adapters.outbound.memory.metadata import (
    InMemoryStore,
    InMemoryTransactionStatus,
)
from intellidoc_platform.adapters.outbound.memory.objects import InMemoryObjectStore
from intellidoc_platform.adapters.outbound.memory.processing import HashingEmbedder, hash_vector
from intellidoc_platform.adapters.outbound.memory.search import InMemorySearchIndex
from intellidoc_platform.adapters.outbound.pdf.pdfium_validator import PdfiumValidator
from intellidoc_platform.application.answers import AnswerLimits, QuestionAnswering
from intellidoc_platform.application.auth import Login
from intellidoc_platform.application.contexts import ContextManagement
from intellidoc_platform.application.documents import DocumentManagement
from intellidoc_platform.application.extraction import DocumentFields
from intellidoc_platform.application.maps import MapThresholds, PassageMapping
from intellidoc_platform.application.ports import UnitOfWork
from intellidoc_platform.application.providers import ProviderConnection, ProviderSettings
from intellidoc_platform.application.repositories import RepositoryManagement
from intellidoc_platform.application.search import DocumentSearch
from intellidoc_platform.application.templates import TemplateManagement
from intellidoc_platform.application.users import UserManagement
from intellidoc_platform.domain.documents import (
    FIELDS_CHUNK_SEQ,
    Chunk,
    ChunkKind,
    Document,
    ProcessingStatus,
    TextSearchConfig,
    original_key,
)
from intellidoc_platform.domain.providers import (
    ANSWER_PROVIDER_SETTING,
    EXTRACTION_PROVIDER_SETTING,
    ModelProvider,
)
from intellidoc_platform.domain.repositories import Repository, RepositoryName, Role
from intellidoc_platform.domain.users import User
from tests.helpers import JWT_SECRET, PASSWORD, add_users, fast_hasher, make_user
from tests.pdfs import pdf_bytes

# Absolute URLs below ROOT reach routes outside the API prefix, e.g. f"{ROOT}/openapi.json".
ROOT = "http://testserver"
# Small, so the size limit is cheap to exceed in tests.
MAX_UPLOAD_BYTES = 256 * 1024
# Answers generated at the same time (ADR-0010).
ANSWER_CONCURRENCY = 2
# The connections the operator configured in tests (US-16, US-25).
LOCAL_CONNECTION = ProviderConnection(model="qwen3-4b-instruct-2507", host="answer-model")
EXTERNAL_CONNECTION = ProviderConnection(model="mistral-small", host="api.deepinfra.com")
EXTERNAL_EXTRACTION_CONNECTION = ProviderConnection(model="qwen3-235b", host="api.deepinfra.com")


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


class SwitchableUnitOfWork:
    """The store's unit of work; ``available = False`` makes opening one fail, as an unreachable
    database would.
    """

    def __init__(self, store: InMemoryStore) -> None:
        self._store = store
        self.available = True

    def __call__(self) -> UnitOfWork:
        if not self.available:
            raise ConnectionError("simulated database failure")
        return self._store.unit_of_work()


@dataclass
class Api:
    client: TestClient
    store: InMemoryStore
    objects: InMemoryObjectStore
    transaction_status: InMemoryTransactionStatus
    clock: ManualClock
    hasher: SpyHasher
    health: InMemoryHealthProbe
    search_index: InMemorySearchIndex
    embedder: HashingEmbedder
    search_metadata: SwitchableUnitOfWork
    layout: InMemoryLayout
    answer_model: RecordingAnswerModel
    external_model: RecordingAnswerModel
    """Configured only if the ``external_configured`` fixture is true (US-16, US-25)."""
    system_settings: InMemorySystemSettings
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


# Passages in one map in tests, small enough to test the cap (REQ-MAP-2).
MAP_MAX_PASSAGES = 5

# Base state of requirements.md §3.2.
BASE_USERS = ["admin", "alice", "bob", "carol", "dave", "erin"]
D1_CONTENT = pdf_bytes(title="Rahmenvertrag 2024-117")
# D1's indexed text: the term on pages 1 and 3 (AC-7.6), other text on page 2.
D1_PAGES = [
    "Rahmenvertrag 2024-117 zwischen der Muster GmbH und der Beispiel AG.",
    "Die Kündigungsfrist beträgt drei Monate zum Ende eines Kalenderquartals.",
    "Anlage zum Rahmenvertrag 2024-117: Preisliste für Ersatzteile.",
]


def d1_chunks(document_id: UUID, embedder: HashingEmbedder) -> list[Chunk]:
    """D1's chunks as the worker would store them, with the embedder's passage vectors."""
    return [
        Chunk(
            id=uuid4(),
            document_id=document_id,
            seq=seq,
            page=seq + 1,
            text=text,
            headings=(),
            text_search_config=TextSearchConfig.GERMAN,
            embedding=hash_vector(text),
            embedding_model=embedder.model,
        )
        for seq, text in enumerate(D1_PAGES)
    ]


@pytest.fixture
def external_configured() -> bool:
    """Whether the operator configured an external provider; overridden by US-16 tests."""
    return False


@pytest.fixture
def api(tmp_path: Path, external_configured: bool) -> Iterator[Api]:
    store = InMemoryStore()
    objects = InMemoryObjectStore()
    transaction_status = InMemoryTransactionStatus(store)
    clock = ManualClock()
    hasher = SpyHasher()
    health = InMemoryHealthProbe()
    embedder = HashingEmbedder()
    search_index = InMemorySearchIndex(store, embedding_model=embedder.model)
    search_metadata = SwitchableUnitOfWork(store)
    search = DocumentSearch(search_metadata, search_index, embedder)
    layout = InMemoryLayout()
    answer_model = RecordingAnswerModel()
    system_settings = InMemorySystemSettings()
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    tokens = JwtTokens(
        secret=JWT_SECRET,
        lifetime=timedelta(minutes=60),
        clock=clock,
        unit_of_work=store.unit_of_work,
    )
    external_model = RecordingAnswerModel()
    models = {ModelProvider.LOCAL: answer_model}
    connections = {ModelProvider.LOCAL: LOCAL_CONNECTION}
    if external_configured:
        models[ModelProvider.EXTERNAL] = external_model
        connections[ModelProvider.EXTERNAL] = EXTERNAL_CONNECTION
    extraction_connections = {
        **connections,
        **({ModelProvider.EXTERNAL: EXTERNAL_EXTRACTION_CONNECTION} if external_configured else {}),
    }
    answers = QuestionAnswering(
        search,
        system_settings,
        models,
        AnswerLimits(concurrency=ANSWER_CONCURRENCY),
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
        search=search,
        answers=answers,
        answer_provider=ProviderSettings(
            system_settings,
            clock,
            connections,
            setting=ANSWER_PROVIDER_SETTING,
            purpose="answers",
        ),
        extraction_provider=ProviderSettings(
            system_settings,
            clock,
            extraction_connections,
            setting=EXTRACTION_PROVIDER_SETTING,
            purpose="extraction",
        ),
        contexts=ContextManagement(store.unit_of_work, clock, answers),
        maps=PassageMapping(
            search_metadata,
            search_index,
            embedder,
            layout,
            MapThresholds(search=0.5, answer=0.55),
            max_passages=MAP_MAX_PASSAGES,
        ),
        templates=TemplateManagement(store.unit_of_work, clock),
        fields=DocumentFields(store.unit_of_work, embedder),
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
        uow.chunks.replace(d1.id, d1_chunks(d1.id, embedder))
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
            search_index=search_index,
            embedder=embedder,
            search_metadata=search_metadata,
            layout=layout,
            answer_model=answer_model,
            external_model=external_model,
            system_settings=system_settings,
            upload_dir=upload_dir,
            users=users,
            repositories=repositories,
            documents={"D1": d1},
        )


def add_d1_keywords(api: Api, query: str) -> None:
    """Give D1 a field vector distinct from all its passage vectors."""
    keywords = "Kündigung, Frist, Vertragsende"
    api.embedder.aliases[query] = keywords
    document_id = api.documents["D1"].id
    with api.store.unit_of_work() as uow:
        uow.chunks.replace_fields(
            document_id,
            Chunk(
                id=uuid4(),
                document_id=document_id,
                seq=FIELDS_CHUNK_SEQ,
                page=2,
                text=f"Thema: {keywords}",
                headings=(),
                text_search_config=TextSearchConfig.GERMAN,
                embedding=hash_vector(keywords),
                embedding_model=api.embedder.model,
                kind=ChunkKind.FIELDS,
            ),
        )
        uow.commit()
