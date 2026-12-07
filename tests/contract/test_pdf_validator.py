"""Contract of the PdfValidator port (REQ-DOC-2, ADR-0012), against the PDFium adapter."""

from pathlib import Path

import pytest

from intellidoc_platform.adapters.outbound.pdf.pdfium_validator import PdfiumValidator
from tests.pdfs import (
    TEXT_FILE_BYTES,
    owner_password_only_pdf_bytes,
    password_protected_pdf_bytes,
    pdf_bytes,
    zero_page_pdf_bytes,
)


def _check(tmp_path: Path, content: bytes) -> str | None:
    path = tmp_path / "upload.pdf"
    path.write_bytes(content)
    problem = PdfiumValidator().find_problem(path)
    path.unlink()  # the validator leaves no open handle behind
    return problem


@pytest.mark.parametrize(
    "content", [pdf_bytes(), pdf_bytes(pages=3), owner_password_only_pdf_bytes()]
)
def test_valid_pdfs_pass(tmp_path: Path, content: bytes) -> None:
    assert _check(tmp_path, content) is None


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (TEXT_FILE_BYTES, "no PDF header"),
        (b"", "no PDF header"),
        (b" " + pdf_bytes(), "no PDF header"),
        (password_protected_pdf_bytes(), "needs a password"),
        (b"%PDF-1.7\nbroken", "cannot be opened"),
    ],
)
def test_invalid_files_are_reported(tmp_path: Path, content: bytes, problem: str) -> None:
    assert _check(tmp_path, content) == problem


def test_pdf_without_pages_is_rejected(tmp_path: Path) -> None:
    assert _check(tmp_path, zero_page_pdf_bytes()) is not None
