"""Domain rules for users."""

import pytest

from intellidoc_platform.domain.errors import InvalidValue
from intellidoc_platform.domain.users import Username, validate_password
from tests.helpers import make_user


@pytest.mark.parametrize("value", ["bob", "Alice.Smith", "a_b-c", "x" * 64, "007"])
def test_valid_usernames(value: str) -> None:
    assert Username(value).value == value


@pytest.mark.parametrize("value", ["", "ab", "x" * 65, ".bob", "bob smith", "jürgen", "a@b"])
def test_invalid_usernames(value: str) -> None:
    with pytest.raises(InvalidValue):
        Username(value)


def test_usernames_compare_case_insensitively() -> None:
    assert Username("Alice") == Username("alice")
    assert hash(Username("Alice")) == hash(Username("ALICE"))
    assert Username("Alice").normalized == "alice"


@pytest.mark.parametrize("password", ["x" * 11, "x" * 257])
def test_password_length_is_limited(password: str) -> None:
    with pytest.raises(InvalidValue):
        validate_password(password)


def test_deactivation_invalidates_tokens_once() -> None:
    user = make_user("bob")
    assert user.accepts_token_version(0)

    user.deactivate()
    user.deactivate()

    assert not user.active
    assert user.token_version == 1
    assert not user.accepts_token_version(0)
    assert not user.accepts_token_version(1)
