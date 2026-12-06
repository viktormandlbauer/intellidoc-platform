"""In-memory metadata store for unit tests; behaves like the PostgreSQL adapter (read committed)."""

import threading
from dataclasses import replace
from types import TracebackType
from typing import Self
from uuid import UUID

from intellidoc_platform.domain.errors import UsernameTaken
from intellidoc_platform.domain.users import User, Username


class InMemoryStore:
    """Committed state shared by all units of work created from it."""

    def __init__(self) -> None:
        self.users: dict[UUID, User] = {}
        self.commit_lock = threading.Lock()
        self.global_admin_lock = threading.Lock()

    def unit_of_work(self) -> "InMemoryUnitOfWork":
        return InMemoryUnitOfWork(self)


class InMemoryUserRepository:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store
        self.pending: dict[UUID, User] = {}
        self.holds_global_admin_lock = False

    def _visible(self) -> dict[UUID, User]:
        with self._store.commit_lock:
            users = dict(self._store.users)
        users.update(self.pending)
        return users

    def get(self, user_id: UUID) -> User | None:
        user = self._visible().get(user_id)
        return replace(user) if user else None

    def get_by_username(self, username: Username) -> User | None:
        for user in self._visible().values():
            if user.username == username:
                return replace(user)
        return None

    def list_page(self, *, offset: int, limit: int) -> list[User]:
        users = sorted(self._visible().values(), key=lambda u: u.username.normalized)
        return [replace(u) for u in users[offset : offset + limit]]

    def count(self) -> int:
        return len(self._visible())

    def add(self, user: User) -> None:
        self._ensure_username_free(user, self._visible())
        self.pending[user.id] = replace(user)

    def update(self, user: User) -> None:
        self._ensure_username_free(user, self._visible())
        self.pending[user.id] = replace(user)

    def lock_global_admins(self) -> int:
        if not self.holds_global_admin_lock:
            self._store.global_admin_lock.acquire()
            self.holds_global_admin_lock = True
        return sum(1 for u in self._visible().values() if u.is_active_global_admin)

    @staticmethod
    def _ensure_username_free(user: User, users: dict[UUID, User]) -> None:
        if any(u.username == user.username and u.id != user.id for u in users.values()):
            raise UsernameTaken()


class InMemoryUnitOfWork:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store
        self._users = InMemoryUserRepository(store)

    @property
    def users(self) -> InMemoryUserRepository:
        return self._users

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._users.pending.clear()
        if self._users.holds_global_admin_lock:
            self._users.holds_global_admin_lock = False
            self._store.global_admin_lock.release()

    def commit(self) -> None:
        with self._store.commit_lock:
            committed = dict(self._store.users)
            for user in self._users.pending.values():
                InMemoryUserRepository._ensure_username_free(user, committed)
                committed[user.id] = user
            self._store.users = committed
        self._users.pending.clear()
