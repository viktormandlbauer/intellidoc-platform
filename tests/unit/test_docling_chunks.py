"""Chunking of a converted document (ADR-0008), without Docling's models, OCR or the bge-m3
tokenizer: a tokenizer that counts words stands in for it.
"""

from typing import Any

from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, Size

from intellidoc_platform.adapters.outbound.parsing.docling_converter import (
    chunk_document,
    hybrid_chunker,
)
from intellidoc_platform.domain.documents import ParsedChunk


class Words(BaseTokenizer):
    max_tokens: int = 8

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def get_max_tokens(self) -> int:
        return self.max_tokens

    def get_tokenizer(self) -> Any:
        return self.count_tokens


def _chunks(document: DoclingDocument, max_tokens: int = 8) -> list[ParsedChunk]:
    return chunk_document(document, hybrid_chunker(Words(max_tokens=max_tokens)))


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

    title, body = _chunks(document)
    assert (title.page, title.text) == (1, "Wartung")
    assert (body.page, body.text) == (2, "Die Pumpe wird monatlich geprüft.")
    assert body.headings == ("Wartung",)
    assert body.boxes == ((0.0, 0.0, 10 / 595, 10 / 842),)


def test_long_text_is_split_so_each_chunk_fits_the_token_limit_with_its_headings() -> None:
    document = _document()
    document.add_heading("Anhang", prov=_on(1))
    words = " ".join(f"Wort{i}" for i in range(20))
    document.add_text(DocItemLabel.TEXT, words, prov=_on(1))

    chunks = _chunks(document)

    assert len(chunks) > 1
    assert all(len(chunk.text.split()) <= 8 for chunk in chunks)
    assert all(chunk.headings == ("Anhang",) for chunk in chunks)
    assert " ".join(c.text for c in chunks).split() == ["Anhang", *words.split()]


def test_short_passages_merge_only_on_the_same_page() -> None:
    document = _document()
    document.add_heading("Anhang", prov=_on(1))
    document.add_text(DocItemLabel.TEXT, "Eins zwei.", prov=_on(1))
    document.add_text(DocItemLabel.TEXT, "Drei.", prov=_on(2))
    document.add_text(DocItemLabel.TEXT, "Vier.", prov=_on(2))

    assert [(c.page, c.text) for c in _chunks(document)] == [
        (1, "Anhang\nEins zwei."),
        (2, "Drei.\nVier."),
    ]


def test_a_multi_page_item_uses_its_character_spans() -> None:
    document = _document()
    a, b = _on(1), _on(2)
    a.charspan, b.charspan = (0, 4), (5, 9)
    item = document.add_text(DocItemLabel.TEXT, "Eins Zwei", prov=a)
    item.prov.append(b)
    assert [(c.page, c.text) for c in _chunks(document)] == [(1, "Eins"), (2, "Zwei")]


def test_unknown_page_is_never_attributed_to_page_one() -> None:
    document = _document()
    document.add_text(DocItemLabel.TEXT, "Unknown")
    assert _chunks(document) == []


def test_a_heading_without_body_text_becomes_a_chunk_of_its_own() -> None:
    document = _document()
    document.add_title("Lieferschein", prov=_on(1))
    document.add_heading("Kundennummer 4711", prov=_on(1))
    document.add_heading("Anhang", prov=_on(2))
    document.add_text(DocItemLabel.TEXT, "Ersatzteilliste.", prov=_on(2))

    assert [(c.text, c.page) for c in _chunks(document)] == [
        ("Lieferschein", 1),
        ("Kundennummer 4711", 1),
        ("Anhang\nErsatzteilliste.", 2),
    ]


def test_a_document_of_headings_only_is_not_lost() -> None:
    document = _document()
    document.add_heading("Lieferschein", prov=_on(1))
    document.add_heading("Kundennummer 4711 Hamburg", prov=_on(1))

    assert [c.text for c in _chunks(document)] == ["Lieferschein", "Kundennummer 4711 Hamburg"]
