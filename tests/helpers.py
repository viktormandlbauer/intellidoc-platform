"""Shared test helpers."""

from uuid import uuid4

from intellidoc_platform.adapters.outbound.auth.argon2_hasher import Argon2PasswordHasher
from intellidoc_platform.application.ports import UnitOfWorkFactory
from intellidoc_platform.domain.users import User, Username

PASSWORD = "correct-horse-battery"
JWT_SECRET = "test-signing-secret-with-at-least-32-bytes"


def fast_hasher() -> Argon2PasswordHasher:
    """Argon2id with minimal cost, so tests stay fast; production uses the defaults."""
    return Argon2PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


def make_user(
    username: str,
    *,
    password: str = PASSWORD,
    is_global_admin: bool = False,
    active: bool = True,
    hasher: Argon2PasswordHasher | None = None,
) -> User:
    return User(
        id=uuid4(),
        username=Username(username),
        password_hash=(hasher or fast_hasher()).hash(password),
        active=active,
        is_global_admin=is_global_admin,
    )


def add_users(unit_of_work: UnitOfWorkFactory, *users: User) -> None:
    with unit_of_work() as uow:
        for user in users:
            uow.users.add(user)
        uow.commit()
