"""Bootstrap of the first Global Admin (US-1, REQ-USR-1).

Runs in the one-shot migration job before the API starts (architecture.md §3).
"""

import logging
from dataclasses import dataclass, field
from uuid import uuid4

from intellidoc_platform.application.ports import PasswordHasher, UnitOfWorkFactory
from intellidoc_platform.domain.errors import BootstrapNotConfigured
from intellidoc_platform.domain.users import User, Username, validate_password

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BootstrapCredentials:
    username: str
    password: str = field(repr=False)


class BootstrapGlobalAdmin:
    def __init__(self, unit_of_work: UnitOfWorkFactory, hasher: PasswordHasher) -> None:
        self._unit_of_work = unit_of_work
        self._hasher = hasher

    def run(self, credentials: BootstrapCredentials | None) -> bool:
        """Create the Global Admin if no active one exists; return whether one was created.

        Creation happens in one transaction that holds the Global Admin lock, so concurrent runs
        create at most one user. If a Global Admin exists, nothing changes, whatever the
        credentials (AC-1.2).
        """
        with self._unit_of_work() as uow:
            if uow.users.lock_global_admins() > 0:
                logger.info("Bootstrap skipped: a Global Admin exists")
                return False
            if credentials is None:
                raise BootstrapNotConfigured()
            name = Username(credentials.username)
            validate_password(credentials.password)
            user = User(
                id=uuid4(),
                username=name,
                password_hash=self._hasher.hash(credentials.password),
                is_global_admin=True,
            )
            uow.users.add(user)
            uow.commit()
        logger.info("Bootstrap created Global Admin %s", user.id)
        return True
