"""Use cases of US-3 and US-4: repositories and their members (REQ-REP-1..3, REQ-ACL-1..4)."""

import logging
from dataclasses import dataclass
from uuid import UUID, uuid4

from intellidoc_platform.application.ports import UnitOfWork, UnitOfWorkFactory
from intellidoc_platform.domain.access import (
    effective_role,
    ensure_can_create_repository,
    ensure_can_revoke_member,
    ensure_can_set_member_role,
    require_repository_role,
)
from intellidoc_platform.domain.errors import InvalidValue, NotFound
from intellidoc_platform.domain.repositories import Member, Repository, RepositoryName, Role
from intellidoc_platform.domain.users import Principal, User, Username

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RepositoryView:
    """A repository with the Principal's effective role in it."""

    repository: Repository
    role: Role


@dataclass(frozen=True)
class RepositoryPage:
    items: list[RepositoryView]
    total: int
    offset: int
    limit: int


@dataclass(frozen=True)
class MemberPage:
    items: list[Member]
    total: int
    offset: int
    limit: int


def _user_not_found() -> NotFound:
    return NotFound("No active user has this username.")


def _member_not_found() -> NotFound:
    return NotFound("The user holds no role in this repository.")


def require_role(
    uow: UnitOfWork,
    principal: Principal,
    repository_id: UUID,
    needed: Role,
    *,
    for_update: bool = False,
) -> tuple[Repository, Role]:
    """Load the repository and the Principal's role in one unit of work, and check ``needed``."""
    repository = uow.repositories.get(repository_id, for_update=for_update)
    membership = uow.memberships.get_role(repository_id, principal.user_id)
    role = require_repository_role(principal, repository, membership, needed)
    assert repository is not None  # noqa: S101  # require_repository_role raised otherwise
    return repository, role


class RepositoryManagement:
    def __init__(self, unit_of_work: UnitOfWorkFactory) -> None:
        self._unit_of_work = unit_of_work

    def create(self, principal: Principal, *, name: str) -> RepositoryView:
        """A Global Admin creates a repository with a generated ID (REQ-REP-1, AC-3.1)."""
        ensure_can_create_repository(principal)
        repository = Repository(id=uuid4(), name=RepositoryName(name))
        with self._unit_of_work() as uow:
            uow.repositories.add(repository)
            uow.commit()
        logger.info("Repository %s created by %s", repository.id, principal.user_id)
        return RepositoryView(repository, Role.REPO_ADMIN)

    def list_page(self, principal: Principal, *, offset: int, limit: int) -> RepositoryPage:
        """Active repositories with a role; for a Global Admin all active ones (REQ-REP-3)."""
        all_active = principal.is_global_admin
        with self._unit_of_work() as uow:
            rows = uow.repositories.list_visible(
                principal.user_id, all_active=all_active, offset=offset, limit=limit
            )
            total = uow.repositories.count_visible(principal.user_id, all_active=all_active)
        items = []
        for repository, membership in rows:
            role = effective_role(principal, repository, membership)
            if role is not None:
                items.append(RepositoryView(repository, role))
        return RepositoryPage(items=items, total=total, offset=offset, limit=limit)

    def get(self, principal: Principal, repository_id: UUID) -> RepositoryView:
        """Every member reads a repository's name and ID (REQ-REP-2)."""
        with self._unit_of_work() as uow:
            repository, role = require_role(uow, principal, repository_id, Role.READER)
        return RepositoryView(repository, role)

    def rename(self, principal: Principal, repository_id: UUID, *, name: str) -> RepositoryView:
        """A Global Admin or the repository's Repo Admin renames it (REQ-REP-2)."""
        new_name = RepositoryName(name)
        with self._unit_of_work() as uow:
            repository, role = require_role(
                uow, principal, repository_id, Role.REPO_ADMIN, for_update=True
            )
            repository.name = new_name
            uow.repositories.update(repository)
            uow.commit()
        logger.info("Repository %s renamed by %s", repository.id, principal.user_id)
        return RepositoryView(repository, role)

    def list_members(
        self, principal: Principal, repository_id: UUID, *, offset: int, limit: int
    ) -> MemberPage:
        """A Repo Admin lists the members with their roles (REQ-ACL-2, AC-4.4)."""
        with self._unit_of_work() as uow:
            require_role(uow, principal, repository_id, Role.REPO_ADMIN)
            items = uow.memberships.list_page(repository_id, offset=offset, limit=limit)
            total = uow.memberships.count(repository_id)
        return MemberPage(items=items, total=total, offset=offset, limit=limit)

    def set_member_role(
        self, principal: Principal, repository_id: UUID, *, username: str, role: Role
    ) -> Member:
        """Grant or change a user's role, identified by username (REQ-ACL-1, REQ-ACL-2).

        An unknown or inactive username returns 404 (after the Principal's own role was checked,
        so a Reader cannot probe usernames).
        """
        with self._unit_of_work() as uow:
            require_role(uow, principal, repository_id, Role.REPO_ADMIN, for_update=True)
            user = self._active_user(uow, username)
            current = uow.memberships.get_role(repository_id, user.id)
            ensure_can_set_member_role(principal, current, role)
            uow.memberships.set_role(repository_id, user.id, role)
            uow.commit()
        logger.info(
            "Role %s in repository %s set for user %s by %s",
            role.value,
            repository_id,
            user.id,
            principal.user_id,
        )
        return Member(user_id=user.id, username=user.username.value, user_active=True, role=role)

    def revoke_member(self, principal: Principal, repository_id: UUID, *, username: str) -> None:
        """Revoke a user's role; effective with the next request (REQ-ACL-6)."""
        with self._unit_of_work() as uow:
            require_role(uow, principal, repository_id, Role.REPO_ADMIN, for_update=True)
            user = self._active_user(uow, username)
            current = uow.memberships.get_role(repository_id, user.id)
            if current is None:
                raise _member_not_found()
            ensure_can_revoke_member(principal, current)
            uow.memberships.remove(repository_id, user.id)
            uow.commit()
        logger.info(
            "Role in repository %s revoked for user %s by %s",
            repository_id,
            user.id,
            principal.user_id,
        )

    @staticmethod
    def _active_user(uow: UnitOfWork, username: str) -> User:
        try:
            name = Username(username)
        except InvalidValue:
            raise _user_not_found() from None
        user = uow.users.get_by_username(name)
        if user is None or not user.active:
            raise _user_not_found()
        return user
