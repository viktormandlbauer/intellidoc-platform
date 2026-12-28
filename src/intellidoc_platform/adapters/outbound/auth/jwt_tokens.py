"""Access tokens as HS256-signed JWTs with a per-request user check (ADR-0004)."""

from datetime import timedelta
from uuid import UUID

import jwt

from intellidoc_platform.application.ports import Clock, IssuedToken, UnitOfWorkFactory
from intellidoc_platform.domain.errors import AuthenticationFailed
from intellidoc_platform.domain.users import Principal, User

_ALGORITHM = "HS256"
MIN_SECRET_BYTES = 32


class JwtTokens:
    """Implements the ``TokenIssuer`` and ``Authenticator`` ports.

    Claims: ``sub`` (user ID), ``iat``, ``exp`` and ``ver`` (the user's token version). Expiry is
    checked against the injected clock instead of PyJWT's wall clock.
    """

    def __init__(
        self,
        *,
        secret: str,
        lifetime: timedelta,
        clock: Clock,
        unit_of_work: UnitOfWorkFactory,
    ) -> None:
        if len(secret.encode()) < MIN_SECRET_BYTES:
            raise ValueError(f"The signing secret needs at least {MIN_SECRET_BYTES} bytes.")
        self._secret = secret
        self._lifetime = lifetime
        self._clock = clock
        self._unit_of_work = unit_of_work

    def issue(self, user: User) -> IssuedToken:
        now = self._clock.now()
        expires_at = now + self._lifetime
        claims = {
            "sub": str(user.id),
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
            "ver": user.token_version,
        }
        token = jwt.encode(claims, self._secret, algorithm=_ALGORITHM)
        return IssuedToken(access_token=token, expires_at=expires_at)

    def authenticate(self, credential: str) -> Principal:
        user_id, version = self._verify(credential)
        with self._unit_of_work() as uow:
            user = uow.users.get(user_id)
        if user is None or not user.accepts_token_version(version):
            raise AuthenticationFailed()
        return Principal.from_user(user)

    def _verify(self, token: str) -> tuple[UUID, int]:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[_ALGORITHM],
                options={"require": ["sub", "iat", "exp", "ver"], "verify_exp": False},
            )
        except jwt.InvalidTokenError:
            raise AuthenticationFailed() from None
        expires = claims["exp"]
        version = claims["ver"]
        if not isinstance(expires, int) or expires <= self._clock.now().timestamp():
            raise AuthenticationFailed()
        if not isinstance(version, int) or isinstance(version, bool):
            raise AuthenticationFailed()
        try:
            user_id = UUID(claims["sub"])
        except (TypeError, ValueError):
            raise AuthenticationFailed() from None
        return user_id, version
