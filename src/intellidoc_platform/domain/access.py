"""Access policy: which Principal may do what (requirements.md §2, REQ-ACL-1..4, ADR-0005).

Every permission decision of the use cases is made here, from the Principal, the repository
and the Principal's membership role, all read in the same request (REQ-ACL-6):

* A repository role is effective only in an active repository.
* A Global Admin acts as Repo Admin in every active repository without holding a role
  (REQ-ACL-4).
* Without an effective role the repository and its documents do not exist for the Principal:
  404, so their existence is not disclosed. With a role that does not permit the operation:
  403 (REQ-ACL-3).
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from uuid import UUID

from intellidoc_platform.domain.documents import Document
from intellidoc_platform.domain.errors import Forbidden, NotFound
from intellidoc_platform.domain.repositories import Repository, Role
from intellidoc_platform.domain.users import Principal


def repository_not_found() -> NotFound:
    return NotFound("The repository does not exist.")


def document_not_found() -> NotFound:
    return NotFound("The document does not exist.")


def ensure_can_manage_users(principal: Principal) -> None:
    """Only a Global Admin creates, reads, lists, updates and deactivates users (REQ-USR-2, -3)."""
    if not principal.is_global_admin:
        raise Forbidden("Only a Global Admin can manage users.")


def ensure_can_manage_model_providers(principal: Principal) -> None:
    """Only a Global Admin reads and changes the providers of answers and extraction
    (REQ-ANS-5, REQ-EXT-10)."""
    if not principal.is_global_admin:
        raise Forbidden("Only a Global Admin can manage the model providers.")


def ensure_can_create_repository(principal: Principal) -> None:
    """Only a Global Admin creates repositories (REQ-REP-1)."""
    if not principal.is_global_admin:
        raise Forbidden("Only a Global Admin can create repositories.")


def effective_role(
    principal: Principal, repository: Repository | None, membership: Role | None
) -> Role | None:
    """The Principal's role in ``repository``, or ``None`` if they have none there."""
    if repository is None or not repository.active:
        return None
    if principal.is_global_admin:
        return Role.REPO_ADMIN
    return membership


def require_repository_role(
    principal: Principal,
    repository: Repository | None,
    membership: Role | None,
    needed: Role,
) -> Role:
    """Return the Principal's effective role if it includes ``needed``.

    Raises ``NotFound`` without an effective role and ``Forbidden`` if the role is too low.
    """
    role = effective_role(principal, repository, membership)
    if role is None:
        raise repository_not_found()
    if not role.includes(needed):
        raise Forbidden("Your role in this repository does not permit this operation.")
    return role


def require_document_role(
    principal: Principal,
    document: Document | None,
    repository: Repository | None,
    membership: Role | None,
    needed: Role,
) -> Role:
    """Like ``require_repository_role`` for a document; an inactive document does not exist."""
    if document is None or not document.active:
        raise document_not_found()
    role = effective_role(principal, repository, membership)
    if role is None:
        raise document_not_found()
    if not role.includes(needed):
        raise Forbidden("Your role in this repository does not permit this operation.")
    return role


def ensure_can_deactivate_document(principal: Principal, role: Role, document: Document) -> None:
    """A Contributor deactivates documents they uploaded, a Repo Admin any (REQ-DOC-6)."""
    if role.includes(Role.REPO_ADMIN):
        return
    if role is Role.CONTRIBUTOR and document.uploader_id == principal.user_id:
        return
    raise Forbidden("Only the uploader or a Repo Admin can deactivate this document.")


def ensure_can_change_document(principal: Principal, role: Role, document: Document) -> None:
    """A Contributor changes the template and values of documents they uploaded, a Repo Admin
    of any (REQ-EXT-7, REQ-EXT-9); the same rule as deactivation (REQ-DOC-6)."""
    if role.includes(Role.REPO_ADMIN):
        return
    if role is Role.CONTRIBUTOR and document.uploader_id == principal.user_id:
        return
    raise Forbidden("Only the uploader or a Repo Admin can change this document.")


def template_not_found() -> NotFound:
    return NotFound("The template does not exist.")


def ensure_can_manage_global_templates(principal: Principal) -> None:
    """Only a Global Admin creates and changes global templates (REQ-EXT-1, REQ-EXT-2)."""
    if not principal.is_global_admin:
        raise Forbidden("Only a Global Admin can manage global templates.")


def ensure_can_set_member_role(principal: Principal, current: Role | None, new: Role) -> None:
    """Rules for granting or changing a role, for a Principal who acts as Repo Admin.

    A Global Admin assigns every role (REQ-ACL-1). A Repo Admin grants and changes only the
    Contributor and Reader roles, and cannot change the role of a Repo Admin (REQ-ACL-2).
    """
    if principal.is_global_admin:
        return
    if new is Role.REPO_ADMIN:
        raise Forbidden("Only a Global Admin can appoint Repo Admins.")
    if current is Role.REPO_ADMIN:
        raise Forbidden("Only a Global Admin can change the role of a Repo Admin.")


def ensure_can_revoke_member(principal: Principal, current: Role) -> None:
    """A Repo Admin revokes Contributor and Reader roles; only a Global Admin a Repo Admin's."""
    if not principal.is_global_admin and current is Role.REPO_ADMIN:
        raise Forbidden("Only a Global Admin can revoke the role of a Repo Admin.")


_SCOPE_ISSUER = object()


@dataclass(frozen=True)
class RepositoryScope:
    """The non-empty set of repositories a search may look into (ADR-0005).

    Created only by ``repository_scope``, so a search can never run with a scope that the
    access policy did not compute from the Principal's current roles.
    """

    repository_ids: frozenset[UUID]
    _issuer: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._issuer is not _SCOPE_ISSUER:
            raise TypeError("A RepositoryScope is created only by the access policy.")
        if not self.repository_ids:
            raise ValueError("A RepositoryScope is never empty.")


def repository_scope(
    accessible: Iterable[UUID], requested: Collection[UUID] | None = None
) -> RepositoryScope | None:
    """The search scope from the IDs of the active repositories the Principal has a role in.

    ``requested`` optionally restricts the scope; a requested repository that is not accessible
    raises ``NotFound`` (REQ-ACL-3). Returns ``None`` for an empty scope, so the caller returns an
    empty result without querying the index (ADR-0005, rule 3).
    """
    ids = frozenset(accessible)
    if requested is not None:
        if any(repository_id not in ids for repository_id in requested):
            raise repository_not_found()
        ids = frozenset(requested)
    if not ids:
        return None
    return RepositoryScope(ids, _SCOPE_ISSUER)
