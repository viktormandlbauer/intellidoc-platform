"""US-1 and US-2 end to end against the compose stack."""

import shutil
import subprocess
from uuid import uuid4

import httpx2
import pytest
from openapi_spec_validator import validate

from tests.integration.conftest import (
    REPOSITORY_ROOT,
    IntegrationSettings,
    bearer,
    login,
)

PASSWORD = "integration-password-1"


def _create_user(
    client: httpx2.Client, admin: dict[str, str], *, is_global_admin: bool = False
) -> tuple[str, str]:
    """Create a user with a unique name; return its ID and username."""
    username = f"user-{uuid4().hex[:12]}"
    response = client.post(
        "/users",
        json={"username": username, "password": PASSWORD, "is_global_admin": is_global_admin},
        headers=admin,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"], username


def test_health_needs_no_authentication(client: httpx2.Client) -> None:
    body = client.get("/health").json()

    assert body["status"] == "ok"
    assert body["answer_provider"] in {"local", "external"}
    assert body["extraction_provider"] in {"local", "external"}


def test_ac_1_1_bootstrap_created_an_active_global_admin(
    client: httpx2.Client, admin: dict[str, str], settings: IntegrationSettings
) -> None:
    me = client.get("/users/me", headers=admin).json()

    assert me["username"].lower() == settings.intellidoc_bootstrap_admin_username.lower()
    assert me["active"] is True
    assert me["is_global_admin"] is True


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs the docker CLI")
def test_ac_1_2_rerunning_the_migration_job_changes_no_user(
    client: httpx2.Client, admin: dict[str, str], settings: IntegrationSettings
) -> None:
    users_before = client.get("/users", params={"limit": 200}, headers=admin).json()

    subprocess.run(
        ["docker", "compose", "run", "--rm", "migrate"],  # noqa: S607  # docker from PATH
        cwd=REPOSITORY_ROOT,
        check=True,
        capture_output=True,
    )

    users_after = client.get("/users", params={"limit": 200}, headers=admin).json()
    assert users_after["total"] == users_before["total"]
    assert users_after["items"] == users_before["items"]
    bearer(
        login(
            client,
            settings.intellidoc_bootstrap_admin_username,
            settings.intellidoc_bootstrap_admin_password,
        )
    )


def test_ac_1_3_create_user_without_token_returns_401(client: httpx2.Client) -> None:
    response = client.post("/users", json={"username": "frank", "password": PASSWORD})

    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


def test_ac_1_3_create_user_with_malformed_json_and_no_token_returns_401(
    client: httpx2.Client,
) -> None:
    response = client.post(
        "/users", content=b"{not json", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


def test_ac_2_1_created_user_can_log_in(client: httpx2.Client, admin: dict[str, str]) -> None:
    user_id, username = _create_user(client, admin)

    frank = bearer(login(client, username, PASSWORD))

    assert client.get("/users/me", headers=frank).json()["id"] == user_id


def test_ac_2_2_user_without_global_admin_role_cannot_create_users(
    client: httpx2.Client, admin: dict[str, str]
) -> None:
    _, username = _create_user(client, admin)
    carol = bearer(login(client, username, PASSWORD))

    response = client.post(
        "/users", json={"username": f"x-{uuid4().hex[:8]}", "password": PASSWORD}, headers=carol
    )

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


def test_ac_2_3_deactivated_user_is_rejected_from_next_request_and_login(
    client: httpx2.Client, admin: dict[str, str]
) -> None:
    # The part "D1 remains listed with bob as uploader" needs documents and follows in phase 3.
    user_id, username = _create_user(client, admin)
    bob = bearer(login(client, username, PASSWORD))
    assert client.get("/users/me", headers=bob).status_code == 200

    assert client.post(f"/users/{user_id}/deactivate", headers=admin).status_code == 204

    assert client.get("/users/me", headers=bob).status_code == 401
    assert login(client, username, PASSWORD).status_code == 401


def test_global_admin_flag_and_rename(client: httpx2.Client, admin: dict[str, str]) -> None:
    user_id, _ = _create_user(client, admin, is_global_admin=True)
    new_name = f"renamed-{uuid4().hex[:8]}"

    response = client.patch(
        f"/users/{user_id}",
        json={"username": new_name.upper(), "is_global_admin": False},
        headers=admin,
    )

    assert response.status_code == 200
    assert response.json()["is_global_admin"] is False
    bearer(login(client, new_name, PASSWORD))
    client.post(f"/users/{user_id}/deactivate", headers=admin)


def test_openapi_specification_is_published_and_valid(
    client: httpx2.Client, settings: IntegrationSettings
) -> None:
    root = settings.intellidoc_api_url
    validate(client.get(f"{root}/openapi.json").json())
    assert client.get(f"{root}/docs").status_code == 200


def test_errors_use_the_json_error_format(client: httpx2.Client, admin: dict[str, str]) -> None:
    response = client.get(f"/users/{uuid4()}", headers=admin)

    assert response.status_code == 404
    assert response.json() == {"code": "not_found", "message": "The user does not exist."}
