"""Contract of the PasswordHasher port."""

import pytest

from intellidoc_platform.adapters.outbound.auth.argon2_hasher import Argon2PasswordHasher
from intellidoc_platform.application.ports import PasswordHasher
from tests.helpers import fast_hasher


@pytest.fixture(params=["argon2-fast", "argon2-default"])
def hasher(request: pytest.FixtureRequest) -> PasswordHasher:
    return fast_hasher() if request.param == "argon2-fast" else Argon2PasswordHasher()


def test_hash_verifies_only_the_original_password(hasher: PasswordHasher) -> None:
    password_hash = hasher.hash("correct-horse-battery")

    assert "correct-horse-battery" not in password_hash
    assert hasher.verify(password_hash, "correct-horse-battery")
    assert not hasher.verify(password_hash, "correct-horse-batterY")


def test_hashes_are_salted(hasher: PasswordHasher) -> None:
    assert hasher.hash("same-password-twice") != hasher.hash("same-password-twice")


def test_malformed_hash_does_not_verify(hasher: PasswordHasher) -> None:
    assert not hasher.verify("not-a-hash", "anything")
    assert not hasher.verify("", "anything")


def test_argon2_hasher_uses_argon2id() -> None:
    # NFR-4: a deliberately slow, salted algorithm; ADR-0004: Argon2id.
    assert Argon2PasswordHasher().hash("a-password-123").startswith("$argon2id$")
