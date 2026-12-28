"""Use cases of US-2: a Global Admin manages users (REQ-USR-2, REQ-USR-3, REQ-USR-4)."""

import logging
from dataclasses import dataclass
from uuid import UUID, uuid4

from intellidoc_platform.application.ports import PasswordHasher, UnitOfWorkFactory
from intellidoc_platform.domain.access import ensure_can_manage_users
from intellidoc_platform.domain.errors import LastGlobalAdmin, NotFound
from intellidoc_platform.domain.users import Principal, User, Username, validate_password

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UserPage:
    items: list[User]
    total: int
    offset: int
    limit: int


def _user_not_found() -> NotFound:
    return NotFound("The user does not exist.")


class UserManagement:
    def __init__(self, unit_of_work: UnitOfWorkFactory, hasher: PasswordHasher) -> None:
        self._unit_of_work = unit_of_work
        self._hasher = hasher

    def create(
        self, principal: Principal, *, username: str, password: str, is_global_admin: bool
    ) -> User:
        ensure_can_manage_users(principal)
        name = Username(username)
        validate_password(password)
        user = User(
            id=uuid4(),
            username=name,
            password_hash=self._hasher.hash(password),
            is_global_admin=is_global_admin,
        )
        with self._unit_of_work() as uow:
            uow.users.add(user)
            uow.commit()
        logger.info("User %s created by %s", user.id, principal.user_id)
        return user

    def get(self, principal: Principal, user_id: UUID) -> User:
        ensure_can_manage_users(principal)
        with self._unit_of_work() as uow:
            user = uow.users.get(user_id)
        if user is None:
            raise _user_not_found()
        return user

    def get_own(self, principal: Principal) -> User:
        """The Principal's own user record; needs no Global Admin role."""
        with self._unit_of_work() as uow:
            user = uow.users.get(principal.user_id)
        if user is None:
            raise _user_not_found()
        return user

    def list_page(self, principal: Principal, *, offset: int, limit: int) -> UserPage:
        ensure_can_manage_users(principal)
        with self._unit_of_work() as uow:
            items = uow.users.list_page(offset=offset, limit=limit)
            total = uow.users.count()
        return UserPage(items=items, total=total, offset=offset, limit=limit)

    def update(
        self,
        principal: Principal,
        user_id: UUID,
        *,
        username: str | None = None,
        is_global_admin: bool | None = None,
    ) -> User:
        """Rename a user or change their Global Admin flag; ``None`` leaves a field unchanged."""
        ensure_can_manage_users(principal)
        name = Username(username) if username is not None else None
        with self._unit_of_work() as uow:
            active_admins = uow.users.lock_global_admins() if is_global_admin is False else None
            user = uow.users.get(user_id)
            if user is None:
                raise _user_not_found()
            if name is not None:
                user.username = name
            if is_global_admin is not None:
                if active_admins is not None and user.is_active_global_admin and active_admins <= 1:
                    raise LastGlobalAdmin()
                user.is_global_admin = is_global_admin
            uow.users.update(user)
            uow.commit()
        logger.info("User %s updated by %s", user.id, principal.user_id)
        return user

    def deactivate(self, principal: Principal, user_id: UUID) -> User:
        """Deactivate a user; their tokens are rejected from the next request on (REQ-USR-4).

        Deactivating an inactive user changes nothing.
        """
        ensure_can_manage_users(principal)
        with self._unit_of_work() as uow:
            active_admins = uow.users.lock_global_admins()
            user = uow.users.get(user_id)
            if user is None:
                raise _user_not_found()
            if not user.active:
                return user
            if user.is_global_admin and active_admins <= 1:
                raise LastGlobalAdmin()
            user.deactivate()
            uow.users.update(user)
            uow.commit()
        logger.info("User %s deactivated by %s", user.id, principal.user_id)
        return user
