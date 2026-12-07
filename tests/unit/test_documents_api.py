"""US-5 upload, US-6 list and download, US-9 deactivate through the HTTP API (in-memory).

Upload failure handling follows ADR-0012; processing (AC-5.4, AC-5.5) follows in phase 4.
"""

import hashlib
from collections.abc import Iterator
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from intellidoc_platform.adapters.inbound.http.routers.documents import content_disposition
from intellidoc_platform.adapters.outbound.memory.metadata import CommitFault
from intellidoc_platform.domain.documents import OutboxJob, ProcessingStatus, original_key
from tests.pdfs import (
    TEXT_FILE_BYTES,
    owner_password_only_pdf_bytes,
    password_protected_pdf_bytes,
    pdf_bytes,
    zero_page_pdf_bytes,
)
from tests.unit.conftest import D1_CONTENT, MAX_UPLOAD_BYTES, Api

BOUNDARY = "intellidoc-test-boundary"


def _documents_path(api: Api, repository: str = "R1") -> str:
    return f"/repositories/{api.repositories[repository].id}/documents"


def _assert_nothing_stored(api: Api) -> None:
    """Only D1 exists, in the database and in the object store, and no temporary file is left."""
    assert list(api.store.documents) == [api.documents["D1"].id]
    assert list(api.store.outbox) == []
    assert list(api.objects.objects) == [original_key(api.documents["D1"].id)]
    assert list(api.upload_dir.iterdir()) == []


def _multipart(content: bytes, filename: str = "a.pdf") -> bytes:
    return (
        (
            f"--{BOUNDARY}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{BOUNDARY}--\r\n".encode()
    )


# --- Upload (US-5) ---------------------------------------------------------------------------


def test_ac_5_1_valid_pdf_is_accepted_as_pending(api: Api) -> None:
    content = pdf_bytes(title="Vertrag")

    response = api.upload("bob", "R1", content, filename="Vertrag 2024.pdf")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "pending"
    assert body["name"] == "Vertrag 2024.pdf"
    assert body["size_bytes"] == len(content)
    assert body["sha256"] == hashlib.sha256(content).hexdigest()
    assert body["uploader"] == {"id": str(api.users["bob"].id), "username": "bob"}
    assert body["uploaded_at"] == api.clock.now().isoformat().replace("+00:00", "Z")
    assert body["repository_id"] == str(api.repositories["R1"].id)
    assert response.headers["Location"].endswith(f"/documents/{body['id']}")


def test_ac_5_1_upload_stores_original_document_and_outbox_job(api: Api) -> None:
    content = pdf_bytes(title="Vertrag")

    document_id = api.upload("bob", "R1", content).json()["id"]

    stored = api.stored_document(document_id)
    assert stored.processing_status is ProcessingStatus.PENDING
    assert stored.enqueue_generation == 1
    assert stored.active
    assert api.objects.objects[original_key(stored.id)] == content
    assert api.objects.content_types[original_key(stored.id)] == "application/pdf"
    assert list(api.store.outbox.values()) == [OutboxJob(stored.id, 1)]
    assert list(api.upload_dir.iterdir()) == []


def test_ac_5_2_text_file_renamed_to_pdf_is_rejected(api: Api) -> None:
    response = api.upload("bob", "R1", TEXT_FILE_BYTES, filename="notes.pdf")

    assert response.status_code == 415
    assert response.json()["code"] == "unsupported_document"
    _assert_nothing_stored(api)


@pytest.mark.parametrize(
    "content",
    [
        password_protected_pdf_bytes(),
        zero_page_pdf_bytes(),
        b"%PDF-1.7\nnot really a PDF\n",
        b"",
        b"garbage" + pdf_bytes(),
    ],
    ids=["password", "no-pages", "header-only", "empty", "header-not-at-start"],
)
def test_invalid_pdfs_are_rejected_with_415(api: Api, content: bytes) -> None:
    response = api.upload("bob", "R1", content)

    assert response.status_code == 415
    _assert_nothing_stored(api)


def test_pdf_with_owner_password_only_is_accepted(api: Api) -> None:
    assert api.upload("bob", "R1", owner_password_only_pdf_bytes()).status_code == 201


def test_ac_5_3_pdf_above_the_limit_is_rejected_with_413(api: Api) -> None:
    content = pdf_bytes() + b"\n%" + b"x" * MAX_UPLOAD_BYTES

    response = api.upload("bob", "R1", content)

    assert response.status_code == 413
    assert response.json()["code"] == "document_too_large"
    _assert_nothing_stored(api)


def test_ac_5_3_chunked_upload_without_content_length_above_the_limit_returns_413(
    api: Api,
) -> None:
    body = _multipart(b"%PDF-1.7\n" + b"x" * (MAX_UPLOAD_BYTES + 1))

    def chunks() -> Iterator[bytes]:
        for start in range(0, len(body), 8192):
            yield body[start : start + 8192]

    response = api.client.post(
        _documents_path(api),
        content=chunks(),
        headers={
            "Content-Type": f"multipart/form-data; boundary={BOUNDARY}",
            **api.headers("bob"),
        },
    )

    assert response.status_code == 413
    assert response.json()["code"] == "document_too_large"
    _assert_nothing_stored(api)


def test_declared_content_length_above_the_limit_returns_413_before_reading(api: Api) -> None:
    response = api.client.post(
        _documents_path(api),
        content=_multipart(pdf_bytes()),
        headers={
            "Content-Type": f"multipart/form-data; boundary={BOUNDARY}",
            "Content-Length": str(10 * MAX_UPLOAD_BYTES),
            **api.headers("bob"),
        },
    )

    assert response.status_code == 413


def test_file_of_exactly_the_limit_is_accepted(api: Api) -> None:
    base = pdf_bytes()
    content = base + b"\n%" + b"x" * (MAX_UPLOAD_BYTES - len(base) - 2)
    assert len(content) == MAX_UPLOAD_BYTES

    assert api.upload("bob", "R1", content).status_code == 201


def test_every_upload_creates_a_new_document(api: Api) -> None:
    content = pdf_bytes()

    first = api.upload("bob", "R1", content).json()
    second = api.upload("bob", "R1", content).json()

    assert first["id"] != second["id"]
    assert first["sha256"] == second["sha256"]


@pytest.mark.parametrize("username", ["alice", "admin"])
def test_repo_admin_and_global_admin_upload(api: Api, username: str) -> None:
    assert api.upload(username, "R1", pdf_bytes()).status_code == 201


def test_upload_without_token_returns_401(api: Api) -> None:
    response = api.client.post(
        _documents_path(api), files={"file": ("a.pdf", pdf_bytes(), "application/pdf")}
    )

    assert response.status_code == 401
    _assert_nothing_stored(api)


def test_upload_to_unknown_repository_returns_404(api: Api) -> None:
    response = api.client.post(
        f"/repositories/{uuid4()}/documents",
        files={"file": ("a.pdf", pdf_bytes(), "application/pdf")},
        headers=api.headers("admin"),
    )

    assert response.status_code == 404


def test_file_name_is_stored_without_path_components(api: Api) -> None:
    response = api.upload("bob", "R1", pdf_bytes(), filename="../../secret/Vertrag.pdf")

    assert response.json()["name"] == "Vertrag.pdf"


@pytest.mark.parametrize(
    ("data", "files"),
    [
        (None, None),
        ({"note": "x"}, {"file": ("a.pdf", pdf_bytes(), "application/pdf")}),
        (None, {"other": ("a.pdf", pdf_bytes(), "application/pdf")}),
        (
            None,
            [
                ("file", ("a.pdf", pdf_bytes(), "application/pdf")),
                ("file", ("b.pdf", pdf_bytes(), "application/pdf")),
            ],
        ),
    ],
    ids=["no-file", "extra-field", "wrong-field", "two-files"],
)
def test_malformed_upload_request_returns_422(api: Api, data: object, files: object) -> None:
    kwargs: dict[str, object] = {"headers": api.headers("bob")}
    if data is not None:
        kwargs["data"] = data
    if files is not None:
        kwargs["files"] = files
    else:
        kwargs["content"] = f"--{BOUNDARY}--\r\n".encode()
        kwargs["headers"] = {
            "Content-Type": f"multipart/form-data; boundary={BOUNDARY}",
            **api.headers("bob"),
        }

    response = api.client.post(_documents_path(api), **kwargs)  # type: ignore[arg-type]  # kwargs per case

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    _assert_nothing_stored(api)


def test_json_body_instead_of_multipart_returns_422(api: Api) -> None:
    response = api.client.post(_documents_path(api), json={"file": "x"}, headers=api.headers("bob"))

    assert response.status_code == 422


def test_unreachable_object_store_returns_503_and_creates_no_document(api: Api) -> None:
    api.objects.available = False

    response = api.upload("bob", "R1", pdf_bytes())

    assert response.status_code == 503
    assert list(api.store.documents) == [api.documents["D1"].id]
    assert list(api.upload_dir.iterdir()) == []


def test_failed_transaction_deletes_the_original(api: Api) -> None:
    api.store.commit_fault = CommitFault.REJECTED
    client = TestClient(
        api.client.app, base_url=str(api.client.base_url), raise_server_exceptions=False
    )

    response = client.post(
        _documents_path(api),
        files={"file": ("a.pdf", pdf_bytes(), "application/pdf")},
        headers=api.headers("bob"),
    )

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    _assert_nothing_stored(api)


def test_role_revoked_while_receiving_deletes_the_original(api: Api) -> None:
    """The role is checked again in the transaction; a revocation in between wins."""
    headers = api.headers("bob")
    documents = api.client.app.state.services.documents  # type: ignore[attr-defined]  # Starlette app
    original_upload = documents.upload

    def revoke_then_upload(*args: object) -> object:
        api.store.memberships.pop((api.repositories["R1"].id, api.users["bob"].id))
        return original_upload(*args)

    documents.upload = revoke_then_upload
    try:
        response = api.client.post(
            _documents_path(api),
            files={"file": ("a.pdf", pdf_bytes(), "application/pdf")},
            headers=headers,
        )
    finally:
        documents.upload = original_upload

    assert response.status_code == 404
    _assert_nothing_stored(api)


def test_unknown_commit_outcome_that_committed_returns_201_and_keeps_the_original(
    api: Api,
) -> None:
    api.store.commit_fault = CommitFault.LOST_AFTER_COMMIT

    response = api.upload("bob", "R1", pdf_bytes())

    assert response.status_code == 201
    document_id = response.json()["id"]
    assert api.stored_document(document_id).processing_status is ProcessingStatus.PENDING
    assert original_key(api.stored_document(document_id).id) in api.objects.objects


def test_unknown_commit_outcome_in_progress_returns_503_and_keeps_the_original(
    api: Api,
) -> None:
    api.store.commit_fault = CommitFault.LOST_IN_PROGRESS

    response = api.upload("bob", "R1", pdf_bytes())

    assert response.status_code == 503
    assert response.json()["code"] == "upload_not_completed"
    assert len(api.objects.objects) == 2
    assert list(api.store.documents) == [api.documents["D1"].id]
    assert list(api.upload_dir.iterdir()) == []


def test_unknown_commit_outcome_aborted_returns_503_and_deletes_the_original(api: Api) -> None:
    api.store.commit_fault = CommitFault.LOST_ABORTED

    response = api.upload("bob", "R1", pdf_bytes())

    assert response.status_code == 503
    _assert_nothing_stored(api)


def test_failed_status_check_returns_503_and_keeps_the_original(api: Api) -> None:
    api.store.commit_fault = CommitFault.LOST_ABORTED
    api.transaction_status.fail = True

    response = api.upload("bob", "R1", pdf_bytes())

    assert response.status_code == 503
    assert len(api.objects.objects) == 2


# --- List, metadata and download (US-6) ------------------------------------------------------


def test_ac_6_1_reader_lists_active_documents_with_metadata(api: Api) -> None:
    d1 = api.documents["D1"]

    response = api.client.get(_documents_path(api), headers=api.headers("carol"))

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["limit"] == 50
    assert body["items"] == [
        {
            "id": str(d1.id),
            "repository_id": str(d1.repository_id),
            "name": "Rahmenvertrag.pdf",
            "size_bytes": d1.size_bytes,
            "sha256": d1.sha256,
            "uploader": {"id": str(api.users["bob"].id), "username": "bob"},
            "uploaded_at": d1.uploaded_at.isoformat().replace("+00:00", "Z"),
            "status": "indexed",
        }
    ]


def test_ac_6_1_listing_is_paginated_newest_first(api: Api) -> None:
    ids = []
    for title in ["first", "second", "third"]:
        api.clock.advance(timedelta(minutes=1))
        ids.append(api.upload("bob", "R1", pdf_bytes(title=title)).json()["id"])
    carol = api.headers("carol")

    page = api.client.get(_documents_path(api), params={"limit": 2}, headers=carol).json()
    rest = api.client.get(_documents_path(api), params={"offset": 2}, headers=carol).json()

    assert page["total"] == rest["total"] == 4
    assert [d["id"] for d in page["items"]] == [ids[2], ids[1]]
    assert [d["id"] for d in rest["items"]] == [ids[0], str(api.documents["D1"].id)]


def test_document_metadata_for_members(api: Api) -> None:
    d1 = api.documents["D1"]

    response = api.client.get(f"/documents/{d1.id}", headers=api.headers("carol"))

    assert response.status_code == 200
    assert response.json()["sha256"] == d1.sha256


def test_ac_6_2_downloaded_bytes_have_the_stored_checksum(api: Api) -> None:
    d1 = api.documents["D1"]

    response = api.client.get(f"/documents/{d1.id}/content", headers=api.headers("carol"))

    assert response.status_code == 200
    assert hashlib.sha256(response.content).hexdigest() == d1.sha256
    assert response.content == D1_CONTENT
    assert response.headers["Content-Type"] == "application/pdf"
    assert response.headers["Content-Length"] == str(len(D1_CONTENT))
    assert response.headers["Content-Disposition"] == (
        "attachment; filename=\"Rahmenvertrag.pdf\"; filename*=UTF-8''Rahmenvertrag.pdf"
    )


def test_download_of_a_pending_upload_returns_the_original(api: Api) -> None:
    content = pdf_bytes(title="pending")
    document_id = api.upload("bob", "R1", content, filename="Vertrag Müller.pdf").json()["id"]

    response = api.client.get(f"/documents/{document_id}/content", headers=api.headers("carol"))

    assert response.content == content
    assert response.headers["Content-Disposition"] == (
        "attachment; filename=\"Vertrag M_ller.pdf\"; filename*=UTF-8''Vertrag%20M%C3%BCller.pdf"
    )


def test_content_disposition_escapes_quotes_and_backslashes() -> None:
    assert content_disposition('a "b"\\c.pdf') == (
        "attachment; filename=\"a _b__c.pdf\"; filename*=UTF-8''a%20%22b%22%5Cc.pdf"
    )


@pytest.mark.parametrize("username", ["dave", "erin"])
def test_ac_6_3_download_without_role_returns_404(api: Api, username: str) -> None:
    d1 = api.documents["D1"].id
    headers = api.headers(username)

    download = api.client.get(f"/documents/{d1}/content", headers=headers)
    metadata = api.client.get(f"/documents/{d1}", headers=headers)

    assert download.status_code == metadata.status_code == 404
    assert download.json() == {"code": "not_found", "message": "The document does not exist."}


def test_global_admin_downloads_without_a_role(api: Api) -> None:
    d1 = api.documents["D1"].id

    response = api.client.get(f"/documents/{d1}/content", headers=api.headers("admin"))

    assert response.status_code == 200


def test_unknown_document_returns_404(api: Api) -> None:
    assert api.client.get(f"/documents/{uuid4()}", headers=api.headers("admin")).status_code == 404


def test_unreachable_object_store_on_download_returns_503(api: Api) -> None:
    api.objects.available = False

    response = api.client.get(
        f"/documents/{api.documents['D1'].id}/content", headers=api.headers("carol")
    )

    assert response.status_code == 503


# --- Deactivate (US-9) ----------------------------------------------------------------------


def test_ac_9_1_deactivated_document_is_gone_from_listing_and_download(api: Api) -> None:
    d1 = api.documents["D1"].id
    carol = api.headers("carol")

    response = api.client.post(f"/documents/{d1}/deactivate", headers=api.headers("bob"))

    assert response.status_code == 204
    assert api.client.get(_documents_path(api), headers=carol).json()["total"] == 0
    assert api.client.get(f"/documents/{d1}/content", headers=carol).status_code == 404
    assert api.client.get(f"/documents/{d1}", headers=carol).status_code == 404


def test_ac_9_2_contributor_cannot_deactivate_others_documents(api: Api) -> None:
    document_id = api.upload("alice", "R1", pdf_bytes()).json()["id"]

    response = api.client.post(f"/documents/{document_id}/deactivate", headers=api.headers("bob"))

    assert response.status_code == 403
    assert api.stored_document(document_id).active


def test_ac_9_3_repo_admin_deactivates_any_document(api: Api) -> None:
    d1 = api.documents["D1"].id

    response = api.client.post(f"/documents/{d1}/deactivate", headers=api.headers("alice"))

    assert response.status_code == 204


def test_ac_9_4_deactivated_document_stays_in_storage(api: Api) -> None:
    d1 = api.documents["D1"]

    api.client.post(f"/documents/{d1.id}/deactivate", headers=api.headers("bob"))

    stored = api.stored_document(d1.id)
    assert not stored.active
    assert stored.sha256 == d1.sha256
    assert api.objects.objects[original_key(d1.id)] == D1_CONTENT


def test_global_admin_deactivates_without_a_role(api: Api) -> None:
    d1 = api.documents["D1"].id

    assert (
        api.client.post(f"/documents/{d1}/deactivate", headers=api.headers("admin")).status_code
        == 204
    )


def test_reader_cannot_deactivate(api: Api) -> None:
    d1 = api.documents["D1"].id

    assert (
        api.client.post(f"/documents/{d1}/deactivate", headers=api.headers("carol")).status_code
        == 403
    )


def test_deactivate_without_role_returns_404(api: Api) -> None:
    d1 = api.documents["D1"].id

    assert (
        api.client.post(f"/documents/{d1}/deactivate", headers=api.headers("dave")).status_code
        == 404
    )


def test_deactivating_twice_returns_404(api: Api) -> None:
    d1 = api.documents["D1"].id
    bob = api.headers("bob")
    api.client.post(f"/documents/{d1}/deactivate", headers=bob)

    assert api.client.post(f"/documents/{d1}/deactivate", headers=bob).status_code == 404
