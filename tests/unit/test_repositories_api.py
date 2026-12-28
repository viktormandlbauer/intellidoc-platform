"""US-3 repositories and US-4 membership through the HTTP API, with in-memory adapters."""

from uuid import uuid4

import pytest

from intellidoc_platform.domain.repositories import Role
from tests.pdfs import pdf_bytes
from tests.unit.conftest import Api


def _members(api: Api, repository: str, username: str = "alice") -> dict[str, str]:
    response = api.client.get(
        f"/repositories/{api.repositories[repository].id}/members", headers=api.headers(username)
    )
    assert response.status_code == 200, response.text
    return {m["username"]: m["role"] for m in response.json()["items"]}


def _set_role(api: Api, actor: str, repository: str, username: str, role: str) -> int:
    response = api.client.put(
        f"/repositories/{api.repositories[repository].id}/members/{username}",
        json={"role": role},
        headers=api.headers(actor),
    )
    return response.status_code


def _repository_names(api: Api, username: str) -> list[str]:
    response = api.client.get("/repositories", headers=api.headers(username))
    assert response.status_code == 200, response.text
    return [r["name"] for r in response.json()["items"]]


def test_ac_3_1_created_repository_gets_an_id_and_is_listed(api: Api) -> None:
    admin = api.headers("admin")

    response = api.client.post("/repositories", json={"name": "Finance"}, headers=admin)

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Finance"
    assert body["role"] == "repo_admin"
    assert response.headers["Location"].endswith(f"/repositories/{body['id']}")
    listed = api.client.get("/repositories", headers=admin).json()
    assert body["id"] in [r["id"] for r in listed["items"]]


def test_ac_3_2_repository_name_is_unique_case_insensitively(api: Api) -> None:
    response = api.client.post(
        "/repositories", json={"name": "legal"}, headers=api.headers("admin")
    )

    assert response.status_code == 409
    assert response.json()["code"] == "repository_name_taken"
    assert len(api.store.repositories) == 2


def test_only_global_admin_creates_repositories(api: Api) -> None:
    response = api.client.post(
        "/repositories", json={"name": "Finance"}, headers=api.headers("alice")
    )

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_invalid_repository_name_returns_422(api: Api, name: str) -> None:
    response = api.client.post("/repositories", json={"name": name}, headers=api.headers("admin"))

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


def test_ac_3_3_appointed_repo_admin_grants_roles_only_in_that_repository(api: Api) -> None:
    assert _set_role(api, "admin", "R1", "erin", "repo_admin") == 200

    assert _set_role(api, "erin", "R1", "dave", "contributor") == 200
    assert _members(api, "R1", "erin")["dave"] == "contributor"
    assert _set_role(api, "erin", "R2", "carol", "reader") == 404


def test_global_admin_sees_all_active_repositories_without_a_role(api: Api) -> None:
    assert _repository_names(api, "admin") == ["HR", "Legal"]


def test_repository_list_contains_only_repositories_with_a_role(api: Api) -> None:
    assert _repository_names(api, "carol") == ["Legal"]
    assert _repository_names(api, "dave") == ["HR"]
    assert _repository_names(api, "erin") == []


def test_repository_list_shows_the_callers_role(api: Api) -> None:
    items = api.client.get("/repositories", headers=api.headers("bob")).json()["items"]

    assert [(r["name"], r["role"]) for r in items] == [("Legal", "contributor")]


def test_repository_list_is_paginated(api: Api) -> None:
    admin = api.headers("admin")

    page = api.client.get("/repositories", params={"limit": 1, "offset": 1}, headers=admin)

    assert page.json()["total"] == 2
    assert [r["name"] for r in page.json()["items"]] == ["Legal"]
    assert api.client.get("/repositories", headers=admin).json()["limit"] == 50


def test_member_reads_repository(api: Api) -> None:
    r1 = api.repositories["R1"]

    response = api.client.get(f"/repositories/{r1.id}", headers=api.headers("carol"))

    assert response.status_code == 200
    assert response.json() == {
        "id": str(r1.id),
        "name": "Legal",
        "role": "reader",
        "default_template_id": None,
    }


def test_repo_admin_renames_repository(api: Api) -> None:
    r1 = api.repositories["R1"]

    response = api.client.patch(
        f"/repositories/{r1.id}", json={"name": "Legal & Compliance"}, headers=api.headers("alice")
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Legal & Compliance"
    assert api.store.repositories[r1.id].name.value == "Legal & Compliance"


def test_renaming_to_another_active_name_returns_409(api: Api) -> None:
    response = api.client.patch(
        f"/repositories/{api.repositories['R1'].id}",
        json={"name": "hr"},
        headers=api.headers("admin"),
    )

    assert response.status_code == 409


def test_renaming_only_changes_the_case(api: Api) -> None:
    response = api.client.patch(
        f"/repositories/{api.repositories['R1'].id}",
        json={"name": "LEGAL"},
        headers=api.headers("alice"),
    )

    assert response.status_code == 200


@pytest.mark.parametrize("username", ["bob", "carol"])
def test_contributor_and_reader_cannot_rename(api: Api, username: str) -> None:
    response = api.client.patch(
        f"/repositories/{api.repositories['R1'].id}",
        json={"name": "Other"},
        headers=api.headers(username),
    )

    assert response.status_code == 403


def test_ac_4_1_granted_reader_sees_repository_and_its_documents(api: Api) -> None:
    assert _set_role(api, "alice", "R1", "erin", "reader") == 200

    assert _repository_names(api, "erin") == ["Legal"]
    documents = api.client.get(
        f"/repositories/{api.repositories['R1'].id}/documents", headers=api.headers("erin")
    )
    assert documents.status_code == 200
    assert documents.json()["total"] == 1


def test_ac_4_2_reader_cannot_upload(api: Api) -> None:
    response = api.upload("carol", "R1", pdf_bytes())

    assert response.status_code == 403
    assert len(api.store.documents) == 1
    assert len(api.objects.objects) == 1


def test_ac_4_3_role_change_takes_effect_with_the_next_request(api: Api) -> None:
    carol = api.headers("carol")
    path = f"/repositories/{api.repositories['R1'].id}/documents"
    files = {"file": ("a.pdf", pdf_bytes(), "application/pdf")}
    assert api.client.post(path, files=files, headers=carol).status_code == 403

    assert _set_role(api, "alice", "R1", "carol", "contributor") == 200

    assert api.client.post(path, files=files, headers=carol).status_code == 201


def test_ac_4_4_members_are_listed_with_exactly_one_role(api: Api) -> None:
    response = api.client.get(
        f"/repositories/{api.repositories['R1'].id}/members", headers=api.headers("alice")
    )

    body = response.json()
    assert [(m["username"], m["role"]) for m in body["items"]] == [
        ("alice", "repo_admin"),
        ("bob", "contributor"),
        ("carol", "reader"),
    ]
    assert body["total"] == 3
    assert all(m["user_active"] for m in body["items"])


def test_ac_4_4_changing_a_role_keeps_one_role_per_member(api: Api) -> None:
    assert _set_role(api, "alice", "R1", "carol", "contributor") == 200

    assert _members(api, "R1") == {
        "alice": "repo_admin",
        "bob": "contributor",
        "carol": "contributor",
    }


@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("get", ""),
        ("patch", ""),
        ("get", "/members"),
        ("put", "/members/erin"),
        ("delete", "/members/carol"),
        ("get", "/documents"),
        ("post", "/documents"),
    ],
)
def test_ac_4_5_requests_to_a_repository_without_role_return_404(
    api: Api, method: str, suffix: str
) -> None:
    path = f"/repositories/{api.repositories['R1'].id}{suffix}"
    kwargs: dict[str, object] = {"headers": api.headers("dave")}
    if method in {"patch", "put"}:
        kwargs["json"] = {"name": "x"} if method == "patch" else {"role": "reader"}
    if method == "post":
        kwargs["files"] = {"file": ("a.pdf", pdf_bytes(), "application/pdf")}

    response = getattr(api.client, method)(path, **kwargs)

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_ac_4_5_unknown_repository_and_one_without_role_look_the_same(api: Api) -> None:
    dave = api.headers("dave")
    unknown = api.client.get(f"/repositories/{uuid4()}", headers=dave)
    hidden = api.client.get(f"/repositories/{api.repositories['R1'].id}", headers=dave)

    assert unknown.status_code == hidden.status_code == 404
    assert unknown.json() == hidden.json()


@pytest.mark.parametrize("actor", ["bob", "carol"])
def test_contributor_and_reader_cannot_manage_members(api: Api, actor: str) -> None:
    r1 = api.repositories["R1"].id
    headers = api.headers(actor)

    assert api.client.get(f"/repositories/{r1}/members", headers=headers).status_code == 403
    assert _set_role(api, actor, "R1", "erin", "reader") == 403
    response = api.client.delete(f"/repositories/{r1}/members/carol", headers=headers)
    assert response.status_code == 403


def test_reader_cannot_probe_usernames(api: Api) -> None:
    assert _set_role(api, "carol", "R1", "no-such-user", "reader") == 403


def test_unknown_or_inactive_username_returns_404(api: Api) -> None:
    api.client.post(f"/users/{api.users['erin'].id}/deactivate", headers=api.headers("admin"))

    assert _set_role(api, "alice", "R1", "no-such-user", "reader") == 404
    assert _set_role(api, "alice", "R1", "erin", "reader") == 404


def test_username_is_matched_case_insensitively(api: Api) -> None:
    assert _set_role(api, "alice", "R1", "ERIN", "reader") == 200
    assert _members(api, "R1")["erin"] == "reader"


def test_repo_admin_cannot_appoint_or_change_repo_admins(api: Api) -> None:
    assert _set_role(api, "alice", "R1", "erin", "repo_admin") == 403
    assert _set_role(api, "alice", "R1", "alice", "reader") == 403
    response = api.client.delete(
        f"/repositories/{api.repositories['R1'].id}/members/alice", headers=api.headers("alice")
    )
    assert response.status_code == 403
    assert _members(api, "R1")["alice"] == "repo_admin"


def test_global_admin_assigns_and_revokes_repo_admin(api: Api) -> None:
    r1 = api.repositories["R1"].id
    admin = api.headers("admin")

    assert _set_role(api, "admin", "R1", "alice", "reader") == 200
    assert _set_role(api, "admin", "R1", "erin", "repo_admin") == 200
    response = api.client.delete(f"/repositories/{r1}/members/erin", headers=admin)

    assert response.status_code == 204
    assert _members(api, "R1", "admin") == {
        "alice": "reader",
        "bob": "contributor",
        "carol": "reader",
    }


def test_revoked_role_takes_effect_with_the_next_request(api: Api) -> None:
    r1 = api.repositories["R1"].id
    carol = api.headers("carol")
    assert api.client.get(f"/repositories/{r1}", headers=carol).status_code == 200

    response = api.client.delete(f"/repositories/{r1}/members/carol", headers=api.headers("alice"))

    assert response.status_code == 204
    assert api.client.get(f"/repositories/{r1}", headers=carol).status_code == 404
    document = api.documents["D1"].id
    assert api.client.get(f"/documents/{document}/content", headers=carol).status_code == 404


def test_revoking_a_user_without_role_returns_404(api: Api) -> None:
    response = api.client.delete(
        f"/repositories/{api.repositories['R1'].id}/members/erin", headers=api.headers("alice")
    )

    assert response.status_code == 404


def test_invalid_role_returns_422(api: Api) -> None:
    assert _set_role(api, "alice", "R1", "erin", "owner") == 422


def test_membership_of_deactivated_user_is_kept_and_marked(api: Api) -> None:
    api.client.post(f"/users/{api.users['carol'].id}/deactivate", headers=api.headers("admin"))

    response = api.client.get(
        f"/repositories/{api.repositories['R1'].id}/members", headers=api.headers("alice")
    )

    carol = next(m for m in response.json()["items"] if m["username"] == "carol")
    assert carol["role"] == Role.READER
    assert carol["user_active"] is False


def test_inactive_repository_is_hidden_from_everyone(api: Api) -> None:
    r1 = api.repositories["R1"]
    api.store.repositories[r1.id] = type(r1)(id=r1.id, name=r1.name, active=False)

    assert _repository_names(api, "admin") == ["HR"]
    assert api.client.get(f"/repositories/{r1.id}", headers=api.headers("admin")).status_code == 404
    document = api.documents["D1"].id
    response = api.client.get(f"/documents/{document}", headers=api.headers("carol"))
    assert response.status_code == 404
