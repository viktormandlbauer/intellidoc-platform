"""Integration tests run against the compose stack (`docker compose up`).

The API URL and the bootstrap credentials come from the environment or the repository's .env.
Tests create users with unique names, because the stack's database outlives a test run.
"""

import time
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from pydantic_settings import BaseSettings, SettingsConfigDict

from intellidoc_platform.adapters.inbound.http.paths import API_PREFIX

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


class IntegrationSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPOSITORY_ROOT / ".env", extra="ignore")

    intellidoc_api_url: str = "http://127.0.0.1:8000"
    intellidoc_bootstrap_admin_username: str
    intellidoc_bootstrap_admin_password: str
    intellidoc_processing_timeout_seconds: int = 600


@pytest.fixture(scope="session")
def settings() -> IntegrationSettings:
    return IntegrationSettings()  # type: ignore[call-arg]  # values come from the environment


@pytest.fixture(scope="session")
def client(settings: IntegrationSettings) -> Iterator[httpx2.Client]:
    # Relative request paths are resolved under the API prefix, e.g. "/users" -> "/api/v1/users".
    base_url = f"{settings.intellidoc_api_url}{API_PREFIX}"
    with httpx2.Client(base_url=base_url, timeout=10) as client:
        deadline = time.monotonic() + 60
        while True:
            try:
                if client.get("/health").status_code == 200:
                    break
            except httpx2.TransportError:
                pass
            if time.monotonic() > deadline:
                pytest.fail(f"The API at {settings.intellidoc_api_url} is not up; run the stack")
            time.sleep(1)
        yield client


def login(client: httpx2.Client, username: str, password: str) -> httpx2.Response:
    return client.post("/auth/token", data={"username": username, "password": password})


def bearer(response: httpx2.Response) -> dict[str, str]:
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture(scope="session")
def admin(client: httpx2.Client, settings: IntegrationSettings) -> dict[str, str]:
    """Headers of the bootstrapped Global Admin."""
    return bearer(
        login(
            client,
            settings.intellidoc_bootstrap_admin_username,
            settings.intellidoc_bootstrap_admin_password,
        )
    )
