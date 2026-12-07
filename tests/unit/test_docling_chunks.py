"""Chunking of a converted document (ADR-0008), without Docling's models or OCR."""

from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, Size

from intellidoc_platform.adapters.outbound.parsing.docling_converter import chunk_document
from intellidoc_platform.domain.documents import ParsedChunk


def _on(page: int) -> ProvenanceItem:
    return ProvenanceItem(page_no=page, bbox=BoundingBox(l=0, t=0, r=10, b=10), charspan=(0, 1))


def _document() -> DoclingDocument:
    document = DoclingDocument(name="test")
    for page in (1, 2):
        document.add_page(page_no=page, size=Size(width=595, height=842))
    return document


def test_body_text_gets_its_headings_and_page() -> None:
    document = _document()
    document.add_heading("Wartung", prov=_on(1))
    document.add_text(DocItemLabel.TEXT, "Die Pumpe wird monatlich geprüft.", prov=_on(2))

    assert chunk_document(document) == [
        ParsedChunk(
            text="Wartung\nDie Pumpe wird monatlich geprüft.", page=2, headings=("Wartung",)
        )
    ]


def test_headings_without_body_text_become_chunks_in_document_order() -> None:
    document = _document()
    document.add_title("Lieferschein", prov=_on(1))
    document.add_heading("Kundennummer 4711", prov=_on(1))
    document.add_heading("Anhang", prov=_on(2))
    document.add_text(DocItemLabel.TEXT, "Ersatzteilliste.", prov=_on(2))

    chunks = chunk_document(document)

    # The title heads the body text, so only the empty section becomes a chunk of its own.
    assert chunks == [
        ParsedChunk(text="Kundennummer 4711", page=1, headings=()),
        ParsedChunk(
            text="Lieferschein\nAnhang\nErsatzteilliste.",
            page=2,
            headings=("Lieferschein", "Anhang"),
        ),
    ]


def test_a_document_of_headings_only_is_not_lost() -> None:
    document = _document()
    document.add_heading("Lieferschein", prov=_on(1))
    document.add_heading("Kundennummer 4711 Hamburg", prov=_on(1))

    assert [c.text for c in chunk_document(document)] == [
        "Lieferschein",
        "Kundennummer 4711 Hamburg",
    ]
