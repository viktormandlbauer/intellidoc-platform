"""Contract of the TokenIssuer and Authenticator ports (ADR-0004, NFR-4)."""

from dataclasses import replace
from datetime import timedelta

import jwt
import pytest

from intellidoc_platform.adapters.outbound.auth.jwt_tokens import JwtTokens
from intellidoc_platform.adapters.outbound.memory.clock import ManualClock
from intellidoc_platform.application.ports import UnitOfWorkFactory
from intellidoc_platform.domain.errors import AuthenticationFailed
from intellidoc_platform.domain.users import Principal, User
from tests.helpers import JWT_SECRET, add_users, make_user

LIFETIME = timedelta(minutes=60)


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock()


@pytest.fixture
def tokens(unit_of_work: UnitOfWorkFactory, clock: ManualClock) -> JwtTokens:
    return JwtTokens(secret=JWT_SECRET, lifetime=LIFETIME, clock=clock, unit_of_work=unit_of_work)


@pytest.fixture
def bob(unit_of_work: UnitOfWorkFactory) -> User:
    user = make_user("bob")
    add_users(unit_of_work, user)
    return user


def _store(unit_of_work: UnitOfWorkFactory, user: User) -> None:
    with unit_of_work() as uow:
        uow.users.update(user)
        uow.commit()


def test_issued_token_authenticates_its_user(tokens: JwtTokens, bob: User) -> None:
    issued = tokens.issue(bob)

    assert tokens.authenticate(issued.access_token) == Principal.from_user(bob)


def test_token_expires_after_the_configured_lifetime(
    tokens: JwtTokens, bob: User, clock: ManualClock
) -> None:
    issued = tokens.issue(bob)
    assert issued.expires_at == clock.now() + LIFETIME

    clock.advance(LIFETIME - timedelta(seconds=1))
    tokens.authenticate(issued.access_token)
    clock.advance(timedelta(seconds=1))
    with pytest.raises(AuthenticationFailed):
        tokens.authenticate(issued.access_token)


def test_token_carries_the_claims_of_adr_0004(tokens: JwtTokens, bob: User) -> None:
    claims = jwt.decode(tokens.issue(bob).access_token, options={"verify_signature": False})

    assert set(claims) == {"sub", "iat", "exp", "ver"}
    assert claims["sub"] == str(bob.id)
    assert claims["ver"] == bob.token_version


@pytest.mark.parametrize(
    "credential",
    ["", "garbage", "a.b.c", "idk_unknown_key"],
)
def test_malformed_credentials_are_rejected(tokens: JwtTokens, credential: str) -> None:
    with pytest.raises(AuthenticationFailed):
        tokens.authenticate(credential)


def test_tampered_token_is_rejected(tokens: JwtTokens, bob: User) -> None:
    token = tokens.issue(bob).access_token
    header, payload, signature = token.split(".")
    tampered = f"{header}.{payload}.{signature[:-2]}{'AA' if signature[-2:] != 'AA' else 'BB'}"

    with pytest.raises(AuthenticationFailed):
        tokens.authenticate(tampered)


def test_token_signed_with_another_secret_is_rejected(
    tokens: JwtTokens, bob: User, clock: ManualClock
) -> None:
    now = int(clock.now().timestamp())
    claims = {"sub": str(bob.id), "iat": now, "exp": now + 60, "ver": 0}
    forged = jwt.encode(claims, "another-secret-with-at-least-32-bytes!!", algorithm="HS256")

    with pytest.raises(AuthenticationFailed):
        tokens.authenticate(forged)


def test_unsigned_token_is_rejected(tokens: JwtTokens, bob: User, clock: ManualClock) -> None:
    now = int(clock.now().timestamp())
    claims = {"sub": str(bob.id), "iat": now, "exp": now + 60, "ver": 0}
    unsigned = jwt.encode(claims, key=None, algorithm="none")

    with pytest.raises(AuthenticationFailed):
        tokens.authenticate(unsigned)


def test_token_of_deactivated_user_is_rejected(
    tokens: JwtTokens, bob: User, unit_of_work: UnitOfWorkFactory
) -> None:
    token = tokens.issue(bob).access_token
    bob.deactivate()
    _store(unit_of_work, bob)

    with pytest.raises(AuthenticationFailed):
        tokens.authenticate(token)


def test_token_with_outdated_version_is_rejected(
    tokens: JwtTokens, bob: User, unit_of_work: UnitOfWorkFactory
) -> None:
    token = tokens.issue(bob).access_token
    _store(unit_of_work, replace(bob, token_version=bob.token_version + 1))

    with pytest.raises(AuthenticationFailed):
        tokens.authenticate(token)


def test_token_of_unknown_user_is_rejected(tokens: JwtTokens) -> None:
    token = tokens.issue(make_user("nobody")).access_token

    with pytest.raises(AuthenticationFailed):
        tokens.authenticate(token)


def test_principal_reflects_the_current_user_record(
    tokens: JwtTokens, bob: User, unit_of_work: UnitOfWorkFactory
) -> None:
    token = tokens.issue(bob).access_token
    _store(unit_of_work, replace(bob, is_global_admin=True))

    assert tokens.authenticate(token).is_global_admin


def test_short_signing_secret_is_refused(
    unit_of_work: UnitOfWorkFactory, clock: ManualClock
) -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        JwtTokens(secret="too-short", lifetime=LIFETIME, clock=clock, unit_of_work=unit_of_work)
