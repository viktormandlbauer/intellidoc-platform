"""The HTTP API wired with in-memory adapters and the base users of requirements.md §3.2."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from intellidoc_platform.adapters.inbound.http.app import create_app
from intellidoc_platform.adapters.inbound.http.dependencies import ApiServices
from intellidoc_platform.adapters.inbound.http.paths import API_PREFIX
from intellidoc_platform.adapters.outbound.auth.jwt_tokens import JwtTokens
from intellidoc_platform.adapters.outbound.memory.clock import ManualClock
from intellidoc_platform.adapters.outbound.memory.health import InMemoryHealthProbe
from intellidoc_platform.adapters.outbound.memory.metadata import InMemoryStore
from intellidoc_platform.application.auth import Login
from intellidoc_platform.application.users import UserManagement
from intellidoc_platform.domain.users import User
from tests.helpers import JWT_SECRET, PASSWORD, add_users, fast_hasher, make_user

# Absolute URLs below ROOT reach routes outside the API prefix, e.g. f"{ROOT}/openapi.json".
ROOT = "http://testserver"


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
    clock: ManualClock
    hasher: SpyHasher
    health: InMemoryHealthProbe
    users: dict[str, User]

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


@pytest.fixture
def api() -> Iterator[Api]:
    store = InMemoryStore()
    clock = ManualClock()
    hasher = SpyHasher()
    health = InMemoryHealthProbe()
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
    )
    # Test data of requirements.md §3.2 that exists in phase 2: users without repository roles.
    users = {
        "admin": make_user("admin", is_global_admin=True),
        "bob": make_user("bob"),
        "carol": make_user("carol"),
    }
    add_users(store.unit_of_work, *users.values())
    # Relative request paths are resolved under the API prefix, e.g. "/users" -> "/api/v1/users".
    with TestClient(create_app(services), base_url=f"{ROOT}{API_PREFIX}") as client:
        yield Api(
            client=client, store=store, clock=clock, hasher=hasher, health=health, users=users
        )
