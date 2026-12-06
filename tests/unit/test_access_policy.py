"""The access policy of the domain (requirements.md §2, REQ-ACL-1..4, ADR-0005)."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from intellidoc_platform.domain.access import (
    RepositoryScope,
    effective_role,
    ensure_can_create_repository,
    ensure_can_deactivate_document,
    ensure_can_revoke_member,
    ensure_can_set_member_role,
    repository_scope,
    require_document_role,
    require_repository_role,
)
from intellidoc_platform.domain.documents import Document
from intellidoc_platform.domain.errors import Forbidden, NotFound
from intellidoc_platform.domain.repositories import Repository, RepositoryName, Role
from intellidoc_platform.domain.users import Principal

ADMIN = Principal(user_id=uuid4(), username="admin", is_global_admin=True)
USER = Principal(user_id=uuid4(), username="bob", is_global_admin=False)


def _repository(*, active: bool = True) -> Repository:
    return Repository(id=uuid4(), name=RepositoryName("Legal"), active=active)


def _document(repository: Repository, uploader: Principal, *, active: bool = True) -> Document:
    return Document(
        id=uuid4(),
        repository_id=repository.id,
        uploader_id=uploader.user_id,
        name="a.pdf",
        size_bytes=1,
        sha256="0" * 64,
        uploaded_at=datetime(2026, 1, 1, tzinfo=UTC),
        active=active,
    )


def test_roles_are_hierarchical() -> None:
    assert Role.REPO_ADMIN.includes(Role.CONTRIBUTOR)
    assert Role.CONTRIBUTOR.includes(Role.READER)
    assert Role.READER.includes(Role.READER)
    assert not Role.READER.includes(Role.CONTRIBUTOR)
    assert not Role.CONTRIBUTOR.includes(Role.REPO_ADMIN)


def test_ac_3_3_global_admin_acts_as_repo_admin_in_every_active_repository() -> None:
    assert effective_role(ADMIN, _repository(), None) is Role.REPO_ADMIN
    assert effective_role(ADMIN, _repository(), Role.READER) is Role.REPO_ADMIN


def test_no_role_in_inactive_or_missing_repository() -> None:
    assert effective_role(ADMIN, _repository(active=False), None) is None
    assert effective_role(USER, _repository(active=False), Role.REPO_ADMIN) is None
    assert effective_role(USER, None, Role.REPO_ADMIN) is None


def test_ac_4_5_without_role_the_repository_is_not_found() -> None:
    with pytest.raises(NotFound):
        require_repository_role(USER, _repository(), None, Role.READER)


@pytest.mark.parametrize(
    ("membership", "needed", "allowed"),
    [
        (Role.READER, Role.READER, True),
        (Role.READER, Role.CONTRIBUTOR, False),
        (Role.CONTRIBUTOR, Role.CONTRIBUTOR, True),
        (Role.CONTRIBUTOR, Role.REPO_ADMIN, False),
        (Role.REPO_ADMIN, Role.REPO_ADMIN, True),
    ],
)
def test_role_below_the_needed_one_is_forbidden(
    membership: Role, needed: Role, *, allowed: bool
) -> None:
    if allowed:
        assert require_repository_role(USER, _repository(), membership, needed) is membership
    else:
        with pytest.raises(Forbidden):
            require_repository_role(USER, _repository(), membership, needed)


def test_inactive_document_is_not_found_even_for_global_admin() -> None:
    repository = _repository()
    document = _document(repository, USER, active=False)

    with pytest.raises(NotFound):
        require_document_role(ADMIN, document, repository, None, Role.READER)


def test_only_global_admin_creates_repositories() -> None:
    ensure_can_create_repository(ADMIN)
    with pytest.raises(Forbidden):
        ensure_can_create_repository(USER)


def test_ac_9_2_contributor_deactivates_only_own_documents() -> None:
    repository = _repository()
    other = Principal(user_id=uuid4(), username="alice", is_global_admin=False)

    ensure_can_deactivate_document(USER, Role.CONTRIBUTOR, _document(repository, USER))
    with pytest.raises(Forbidden):
        ensure_can_deactivate_document(USER, Role.CONTRIBUTOR, _document(repository, other))
    with pytest.raises(Forbidden):
        ensure_can_deactivate_document(USER, Role.READER, _document(repository, USER))
    ensure_can_deactivate_document(USER, Role.REPO_ADMIN, _document(repository, other))


@pytest.mark.parametrize(
    ("current", "new", "allowed"),
    [
        (None, Role.READER, True),
        (Role.READER, Role.CONTRIBUTOR, True),
        (Role.CONTRIBUTOR, Role.READER, True),
        (None, Role.REPO_ADMIN, False),
        (Role.READER, Role.REPO_ADMIN, False),
        (Role.REPO_ADMIN, Role.READER, False),
    ],
)
def test_repo_admin_manages_only_contributor_and_reader_roles(
    current: Role | None, new: Role, *, allowed: bool
) -> None:
    if allowed:
        ensure_can_set_member_role(USER, current, new)
    else:
        with pytest.raises(Forbidden):
            ensure_can_set_member_role(USER, current, new)
    ensure_can_set_member_role(ADMIN, current, new)


def test_only_global_admin_revokes_a_repo_admin() -> None:
    ensure_can_revoke_member(USER, Role.CONTRIBUTOR)
    ensure_can_revoke_member(ADMIN, Role.REPO_ADMIN)
    with pytest.raises(Forbidden):
        ensure_can_revoke_member(USER, Role.REPO_ADMIN)


def test_repository_scope_is_created_only_by_the_policy_and_never_empty() -> None:
    first, second = uuid4(), uuid4()

    scope = repository_scope([first, second])
    assert scope is not None
    assert scope.repository_ids == {first, second}
    assert repository_scope([]) is None
    with pytest.raises(TypeError):
        RepositoryScope(frozenset({first}))


def test_repository_scope_restricted_to_requested_repositories() -> None:
    first, second = uuid4(), uuid4()

    scope = repository_scope([first, second], requested=[second])
    assert scope is not None
    assert scope.repository_ids == {second}
    with pytest.raises(NotFound):
        repository_scope([first], requested=[second])
