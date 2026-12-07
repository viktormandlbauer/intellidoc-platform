"""Docling as the converter of the parser's child process (ADR-0008).

PDF conversion uses the text layer where there is one and OCR with Tesseract (command-line
interface, languages German and English) for bitmap regions such as scanned pages. Chunks come
from Docling's ``HierarchicalChunker``, one per document element group, with headings and page.
The ``HybridChunker``, which also merges and splits by token count, needs the tokenizer of the
embedding model and follows with it (C-2).
"""

from collections.abc import Callable, Sequence
from pathlib import Path

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.transforms.chunker.doc_chunk import DocMeta
from docling_core.transforms.chunker.hierarchical_chunker import HierarchicalChunker
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.node import DocItem
from docling_core.types.doc.labels import DocItemLabel

from intellidoc_platform.domain.documents import ParsedChunk

DEFAULT_OCR_LANGUAGES = ("deu", "eng")
_HEADING_LABELS = frozenset({DocItemLabel.TITLE, DocItemLabel.SECTION_HEADER})


class DoclingConverter:
    """Created inside the child process; loads the models in ``__init__``."""

    def __init__(
        self,
        *,
        ocr_languages: Sequence[str] = DEFAULT_OCR_LANGUAGES,
        artifacts_path: str | None = None,
    ) -> None:
        options = PdfPipelineOptions(
            do_ocr=True,
            ocr_options=TesseractCliOcrOptions(lang=list(ocr_languages)),
            do_table_structure=True,
            # Models come from the image or artifacts_path; nothing is downloaded at run time.
            artifacts_path=artifacts_path,
        )
        self._converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
        )
        self._converter.initialize_pipeline(InputFormat.PDF)
        self._chunker = HierarchicalChunker()

    def convert(self, source: Path, report_converted: Callable[[], None]) -> list[ParsedChunk]:
        result = self._converter.convert(source, raises_on_error=True)
        report_converted()
        return chunk_document(result.document, self._chunker)


def chunk_document(
    document: DoclingDocument, chunker: HierarchicalChunker | None = None
) -> list[ParsedChunk]:
    """Chunks in document order: the chunker's, plus headings that head no body text."""
    chunker = chunker or HierarchicalChunker()
    position = {item.self_ref: index for index, (item, _) in enumerate(document.iterate_items())}
    found: list[tuple[int, ParsedChunk]] = []
    used_headings: set[str] = set()
    for chunk in chunker.chunk(document):
        text = chunker.contextualize(chunk).strip()
        meta = chunk.meta
        if not text or not isinstance(meta, DocMeta):
            continue
        headings = tuple(meta.headings or ())
        used_headings.update(headings)
        first = min(position.get(item.self_ref, len(position)) for item in meta.doc_items)
        found.append((first, ParsedChunk(text=text, page=_page(meta.doc_items), headings=headings)))
    # Matched by text, so a heading repeated elsewhere with body text counts as used.
    for item, _ in document.iterate_items():
        if not isinstance(item, DocItem) or item.label not in _HEADING_LABELS:
            continue
        text = getattr(item, "text", "").strip()
        if text and text not in used_headings:
            used_headings.add(text)
            found.append(
                (position[item.self_ref], ParsedChunk(text=text, page=_page([item]), headings=()))
            )
    found.sort(key=lambda entry: entry[0])
    return [chunk for _, chunk in found]


def _page(items: Sequence[DocItem]) -> int:
    pages = [provenance.page_no for item in items for provenance in item.prov]
    return min(pages) if pages else 1
