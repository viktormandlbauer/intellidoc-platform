"""Login with username and password (REQ-AUT-1, ADR-0004)."""

import logging
import secrets

from intellidoc_platform.application.ports import (
    IssuedToken,
    PasswordHasher,
    TokenIssuer,
    UnitOfWorkFactory,
)
from intellidoc_platform.domain.errors import InvalidCredentials, InvalidValue
from intellidoc_platform.domain.users import User, Username

logger = logging.getLogger(__name__)


class Login:
    """Every failed login raises the same ``InvalidCredentials``.

    For an unknown username the password is verified against a dummy hash created with the same
    hasher, so the response time does not reveal whether the username exists.
    """

    def __init__(
        self, unit_of_work: UnitOfWorkFactory, hasher: PasswordHasher, issuer: TokenIssuer
    ) -> None:
        self._unit_of_work = unit_of_work
        self._hasher = hasher
        self._issuer = issuer
        self._dummy_hash = hasher.hash(secrets.token_urlsafe(32))

    def login(self, username: str, password: str) -> IssuedToken:
        user = self._find(username)
        if user is None:
            self._hasher.verify(self._dummy_hash, password)
            logger.info("Login failed: unknown username")
            raise InvalidCredentials()
        if not self._hasher.verify(user.password_hash, password):
            logger.info("Login failed for user %s: wrong password", user.id)
            raise InvalidCredentials()
        if not user.active:
            logger.info("Login failed for user %s: user is inactive", user.id)
            raise InvalidCredentials()
        return self._issuer.issue(user)

    def _find(self, username: str) -> User | None:
        try:
            name = Username(username)
        except InvalidValue:
            return None
        with self._unit_of_work() as uow:
            return uow.users.get_by_username(name)
