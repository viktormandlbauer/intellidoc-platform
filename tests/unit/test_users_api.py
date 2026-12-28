"""US-2 user management and login through the HTTP API, with in-memory adapters."""

import logging
from datetime import timedelta
from uuid import uuid4

import pytest

from tests.helpers import PASSWORD
from tests.unit.conftest import BASE_USERS, Api

NEW_PASSWORD = "frank-has-a-long-password"


def _assert_error(response_json: dict[str, object], code: str) -> None:
    assert response_json["code"] == code
    assert isinstance(response_json["message"], str)
    assert response_json["message"]


def test_ac_1_3_create_user_without_token_returns_401(api: Api) -> None:
    response = api.client.post("/users", json={"username": "frank", "password": NEW_PASSWORD})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    _assert_error(response.json(), "unauthenticated")
    assert len(api.store.users) == len(BASE_USERS)


def test_ac_1_3_create_user_with_invalid_body_and_no_token_returns_401(api: Api) -> None:
    response = api.client.post("/users", json={"username": "x"})

    assert response.status_code == 401


@pytest.mark.parametrize("authorization", [None, "Bearer not-a-token"])
def test_ac_1_3_create_user_with_malformed_json_and_no_valid_token_returns_401(
    api: Api, authorization: str | None
) -> None:
    headers = {"Content-Type": "application/json"}
    if authorization:
        headers["Authorization"] = authorization

    response = api.client.post("/users", content=b"{not json", headers=headers)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    _assert_error(response.json(), "unauthenticated")


def test_malformed_json_with_valid_token_returns_422(api: Api) -> None:
    headers = {"Content-Type": "application/json", **api.headers("carol")}

    response = api.client.post("/users", content=b"{not json", headers=headers)

    assert response.status_code == 422
    _assert_error(response.json(), "validation_error")


def test_ac_2_1_created_user_can_log_in(api: Api) -> None:
    response = api.client.post(
        "/users",
        json={"username": "frank", "password": NEW_PASSWORD},
        headers=api.headers("admin"),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["username"] == "frank"
    assert body["active"] is True
    assert body["is_global_admin"] is False
    assert set(body) == {"id", "username", "active", "is_global_admin"}
    assert response.headers["Location"] == f"/api/v1/users/{body['id']}"

    token = api.login("frank", NEW_PASSWORD)
    me = api.client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["id"] == body["id"]


def test_ac_2_2_reader_cannot_create_users(api: Api) -> None:
    response = api.client.post(
        "/users",
        json={"username": "frank", "password": NEW_PASSWORD},
        headers=api.headers("carol"),
    )

    assert response.status_code == 403
    _assert_error(response.json(), "forbidden")
    assert len(api.store.users) == len(BASE_USERS)


@pytest.mark.parametrize(
    ("method", "path_template"),
    [
        ("GET", "/users"),
        ("GET", "/users/{id}"),
        ("PATCH", "/users/{id}"),
        ("POST", "/users/{id}/deactivate"),
    ],
)
def test_only_global_admin_manages_users(api: Api, method: str, path_template: str) -> None:
    path = path_template.format(id=api.users["bob"].id)
    response = api.client.request(method, path, json={}, headers=api.headers("carol"))

    assert response.status_code == 403
    _assert_error(response.json(), "forbidden")


def test_ac_2_3_deactivated_user_is_rejected_from_next_request_and_login(api: Api) -> None:
    bob = api.headers("bob")
    assert api.client.get("/users/me", headers=bob).status_code == 200

    response = api.client.post(
        f"/users/{api.users['bob'].id}/deactivate", headers=api.headers("admin")
    )
    assert response.status_code == 204

    next_request = api.client.get("/users/me", headers=bob)
    assert next_request.status_code == 401
    _assert_error(next_request.json(), "unauthenticated")
    login = api.client.post("/auth/token", data={"username": "bob", "password": PASSWORD})
    assert login.status_code == 401
    assert not api.stored("bob").active
    listing = api.client.get(
        f"/repositories/{api.repositories['R1'].id}/documents", headers=api.headers("carol")
    ).json()
    d1 = next(d for d in listing["items"] if d["id"] == str(api.documents["D1"].id))
    assert d1["uploader"] == {"id": str(api.users["bob"].id), "username": "bob"}


def test_ac_2_4_last_global_admin_cannot_be_deactivated(api: Api) -> None:
    admin_id = api.users["admin"].id
    before = api.stored("admin")

    response = api.client.post(f"/users/{admin_id}/deactivate", headers=api.headers("admin"))

    assert response.status_code == 409
    _assert_error(response.json(), "last_global_admin")
    assert api.stored("admin") == before


def test_last_global_admin_cannot_be_demoted(api: Api) -> None:
    admin_id = api.users["admin"].id

    response = api.client.patch(
        f"/users/{admin_id}", json={"is_global_admin": False}, headers=api.headers("admin")
    )

    assert response.status_code == 409
    _assert_error(response.json(), "last_global_admin")
    assert api.stored("admin").is_global_admin


def test_global_admin_can_be_deactivated_while_another_remains(api: Api) -> None:
    admin = api.headers("admin")
    api.client.patch(f"/users/{api.users['bob'].id}", json={"is_global_admin": True}, headers=admin)

    response = api.client.post(f"/users/{api.users['admin'].id}/deactivate", headers=admin)

    assert response.status_code == 204
    assert api.client.get("/users/me", headers=admin).status_code == 401


def test_deactivating_an_inactive_user_changes_nothing(api: Api) -> None:
    admin = api.headers("admin")
    path = f"/users/{api.users['bob'].id}/deactivate"
    api.client.post(path, headers=admin)
    version = api.stored("bob").token_version

    assert api.client.post(path, headers=admin).status_code == 204
    assert api.stored("bob").token_version == version


def test_read_user(api: Api) -> None:
    bob = api.users["bob"]

    response = api.client.get(f"/users/{bob.id}", headers=api.headers("admin"))

    assert response.status_code == 200
    assert response.json() == {
        "id": str(bob.id),
        "username": "bob",
        "active": True,
        "is_global_admin": False,
    }


def test_unknown_user_returns_404(api: Api) -> None:
    response = api.client.get(f"/users/{uuid4()}", headers=api.headers("admin"))

    assert response.status_code == 404
    _assert_error(response.json(), "not_found")


def test_list_users_is_paginated_and_ordered(api: Api) -> None:
    admin = api.headers("admin")

    first = api.client.get("/users", params={"limit": 2}, headers=admin).json()
    second = api.client.get("/users", params={"offset": 2, "limit": 2}, headers=admin).json()

    assert [u["username"] for u in first["items"]] == ["admin", "alice"]
    assert [u["username"] for u in second["items"]] == ["bob", "carol"]
    assert first["total"] == second["total"] == len(BASE_USERS)
    assert (first["offset"], first["limit"]) == (0, 2)


def test_list_users_default_page_size_is_50(api: Api) -> None:
    body = api.client.get("/users", headers=api.headers("admin")).json()

    assert body["limit"] == 50


def test_rename_user(api: Api) -> None:
    response = api.client.patch(
        f"/users/{api.users['bob'].id}", json={"username": "Robert"}, headers=api.headers("admin")
    )

    assert response.status_code == 200
    assert response.json()["username"] == "Robert"
    api.login("robert")


def test_username_is_unique_case_insensitively(api: Api) -> None:
    admin = api.headers("admin")

    created = api.client.post(
        "/users", json={"username": "BOB", "password": NEW_PASSWORD}, headers=admin
    )
    renamed = api.client.patch(
        f"/users/{api.users['carol'].id}", json={"username": "Bob"}, headers=admin
    )

    assert created.status_code == renamed.status_code == 409
    _assert_error(created.json(), "username_taken")
    assert api.stored("carol").username.value == "carol"


@pytest.mark.parametrize(
    "body",
    [
        {"username": "fr", "password": NEW_PASSWORD},
        {"username": "frank smith", "password": NEW_PASSWORD},
        {"username": "frank", "password": "short"},
        {"username": "frank"},
        {"username": "frank", "password": NEW_PASSWORD, "role": "admin"},
    ],
)
def test_invalid_user_returns_422_in_error_format(api: Api, body: dict[str, str]) -> None:
    response = api.client.post("/users", json=body, headers=api.headers("admin"))

    assert response.status_code == 422
    _assert_error(response.json(), "validation_error")
    assert response.json()["details"]


def test_user_response_never_contains_secrets(api: Api) -> None:
    body = api.client.get("/users", headers=api.headers("admin")).text

    assert "argon2" not in body
    assert "password" not in body
    assert "token_version" not in body


def test_login_returns_bearer_token_with_lifetime(api: Api) -> None:
    response = api.client.post("/auth/token", data={"username": "bob", "password": PASSWORD})

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 3600
    assert body["access_token"]


def test_login_is_case_insensitive_for_the_username(api: Api) -> None:
    api.login("BOB")


def test_failed_logins_are_indistinguishable(api: Api) -> None:
    admin = api.headers("admin")
    api.client.post(f"/users/{api.users['carol'].id}/deactivate", headers=admin)
    attempts = {
        "unknown username": ("nobody", PASSWORD),
        "invalid username": ("x", PASSWORD),
        "inactive user": ("carol", PASSWORD),
        "wrong password": ("bob", "wrong-password-123"),
    }

    responses = {}
    for case, (username, password) in attempts.items():
        calls_before = api.hasher.verify_calls
        response = api.client.post("/auth/token", data={"username": username, "password": password})
        # The password is verified exactly once in every case, so timing does not differ.
        assert api.hasher.verify_calls == calls_before + 1, case
        responses[case] = (response.status_code, response.json())

    assert len(set(map(str, responses.values()))) == 1
    status, body = responses["unknown username"]
    assert status == 401
    _assert_error(body, "invalid_credentials")


def test_expired_token_returns_401(api: Api) -> None:
    bob = api.headers("bob")
    api.clock.advance(timedelta(minutes=60))

    response = api.client.get("/users/me", headers=bob)

    assert response.status_code == 401
    _assert_error(response.json(), "unauthenticated")


def test_tampered_token_returns_401(api: Api) -> None:
    token = api.login("bob")

    response = api.client.get("/users/me", headers={"Authorization": f"Bearer {token}x"})

    assert response.status_code == 401


def test_login_and_requests_do_not_log_passwords_or_tokens(
    api: Api, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    token = api.login("bob")
    api.client.post("/auth/token", data={"username": "bob", "password": "wrong-password-123"})
    api.client.post(
        "/users",
        json={"username": "frank", "password": NEW_PASSWORD},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert caplog.records
    for secret in (PASSWORD, "wrong-password-123", NEW_PASSWORD, token):
        assert secret not in caplog.text
