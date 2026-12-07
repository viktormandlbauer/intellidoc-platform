"""Docling as the converter of the parser's child process (ADR-0008).

PDF conversion uses the text layer where there is one and OCR with Tesseract (command-line
interface, languages German and English) for bitmap regions such as scanned pages. Chunks come
from Docling's ``HybridChunker``: document element groups with their headings and page, merged
or split so that each chunk, headings included, fits ``max_tokens`` of the embedding model's
tokenizer (ADR-0014). ``always_emit_headings`` keeps headings without body text below them (a
title page, or a short scan whose lines layout analysis reads as headings) as chunks of their
own; otherwise their words could not be found.
"""

from collections.abc import Callable, Sequence
from pathlib import Path

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.transforms.chunker.doc_chunk import DocMeta
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.node import DocItem

from intellidoc_platform.domain.documents import ParsedChunk

DEFAULT_OCR_LANGUAGES = ("deu", "eng")
DEFAULT_MAX_TOKENS = 512
"""Tokens per chunk, headings included: far below bge-m3's 8,192, so a hit points to a passage
rather than to a whole section (listed for validation in docs/ai-usage.md)."""


class DoclingConverter:
    """Created inside the child process; loads the models and the tokenizer in ``__init__``."""

    def __init__(
        self,
        *,
        tokenizer_path: str,
        max_tokens: int = DEFAULT_MAX_TOKENS,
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
        self._chunker = hybrid_chunker(
            HuggingFaceTokenizer.from_pretrained(tokenizer_path, max_tokens=max_tokens)
        )

    def convert(self, source: Path, report_converted: Callable[[], None]) -> list[ParsedChunk]:
        result = self._converter.convert(source, raises_on_error=True)
        report_converted()
        return chunk_document(result.document, self._chunker)


def hybrid_chunker(tokenizer: BaseTokenizer) -> HybridChunker:
    return HybridChunker(tokenizer=tokenizer, merge_peers=True, always_emit_headings=True)


def chunk_document(document: DoclingDocument, chunker: HybridChunker) -> list[ParsedChunk]:
    """Chunks in document order; each text starts with its headings."""
    chunks = []
    for chunk in chunker.chunk(document):
        text = chunker.contextualize(chunk).strip()
        meta = chunk.meta
        if not text or not isinstance(meta, DocMeta):
            continue
        chunks.append(
            ParsedChunk(text=text, page=_page(meta.doc_items), headings=tuple(meta.headings or ()))
        )
    return chunks


def _page(items: Sequence[DocItem]) -> int:
    pages = [provenance.page_no for item in items for provenance in item.prov]
    return min(pages) if pages else 1
