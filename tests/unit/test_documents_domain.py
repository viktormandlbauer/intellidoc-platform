"""Document names and keys (ADR-0012) and repository names (REQ-REP-1)."""

from uuid import uuid4

import pytest

from intellidoc_platform.domain.documents import (
    DEFAULT_DOCUMENT_NAME,
    DOCUMENT_NAME_MAX_LENGTH,
    document_name,
    original_key,
)
from intellidoc_platform.domain.errors import InvalidValue
from intellidoc_platform.domain.repositories import RepositoryName


@pytest.mark.parametrize(
    ("client_name", "stored"),
    [
        ("contract.pdf", "contract.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\bob\\Vertrag ä.pdf", "Vertrag ä.pdf"),
        ("  spaced.pdf  ", "spaced.pdf"),
        ("bad\x00\x1fname.pdf", "badname.pdf"),
        ("", DEFAULT_DOCUMENT_NAME),
        (None, DEFAULT_DOCUMENT_NAME),
        ("dir/", DEFAULT_DOCUMENT_NAME),
        ("..", DEFAULT_DOCUMENT_NAME),
    ],
)
def test_document_name_drops_path_components_and_control_characters(
    client_name: str | None, stored: str
) -> None:
    assert document_name(client_name) == stored


def test_long_document_name_is_shortened_and_keeps_its_extension() -> None:
    name = document_name("x" * 1000 + ".pdf")

    assert len(name) == DOCUMENT_NAME_MAX_LENGTH
    assert name.endswith(".pdf")


def test_storage_key_derives_from_the_document_id_only() -> None:
    document_id = uuid4()

    assert original_key(document_id) == f"originals/{document_id}"


def test_repository_names_compare_case_insensitively_and_are_trimmed() -> None:
    assert RepositoryName("  Legal ") == RepositoryName("legal")
    assert RepositoryName("  Legal ").value == "Legal"


@pytest.mark.parametrize("name", ["", "   ", "x" * 101, "tab\tname"])
def test_invalid_repository_names_are_rejected(name: str) -> None:
    with pytest.raises(InvalidValue):
        RepositoryName(name)
