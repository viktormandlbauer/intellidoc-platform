"""PDF validation of uploads with PDFium (pypdfium2, Apache-2.0 or BSD-3-Clause; ADR-0012)."""

import threading
from pathlib import Path

import pypdfium2
import pypdfium2.raw as pdfium_c

PDF_HEADER = b"%PDF-"

# PDFium is not thread-safe; the API validates uploads from several worker threads.
_PDFIUM_LOCK = threading.Lock()


class PdfiumValidator:
    def find_problem(self, path: Path) -> str | None:
        # The file is opened here, not by PDFium, so it is closed on every path; a handle left
        # open would keep the temporary file from being deleted on Windows.
        with path.open("rb") as file:
            if file.read(len(PDF_HEADER)) != PDF_HEADER:
                return "no PDF header"
            file.seek(0)
            with _PDFIUM_LOCK:
                try:
                    document = pypdfium2.PdfDocument(file, autoclose=False)
                except pypdfium2.PdfiumError as error:
                    if getattr(error, "err_code", None) == pdfium_c.FPDF_ERR_PASSWORD:
                        return "needs a password"
                    return "cannot be opened"
                try:
                    if len(document) < 1:
                        return "has no pages"
                finally:
                    document.close()
        return None
