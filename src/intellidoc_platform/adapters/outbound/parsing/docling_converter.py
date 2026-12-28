"""Docling as the converter of the parser's child process (ADR-0008).

PDF conversion uses the text layer where there is one and OCR with Tesseract (command-line
interface, languages German and English) for bitmap regions such as scanned pages. Chunks come
from Docling's ``HybridChunker``: document element groups with their headings and page, merged
or split so that each chunk, headings included, fits ``max_tokens`` of the embedding model's
tokenizer (ADR-0014). ``always_emit_headings`` keeps headings without body text below them (a
title page, or a short scan whose lines layout analysis reads as headings) as chunks of their
own; otherwise their words could not be found.
"""

import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.transforms.chunker.doc_chunk import DocMeta
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.types.doc.common.reference import ProvenanceItem
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.text import SectionHeaderItem, TextItem, TitleItem

from intellidoc_platform.domain.documents import PageBox, ParsedChunk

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
    return HybridChunker(tokenizer=tokenizer, merge_peers=False, always_emit_headings=True)


def _boxes(document: DoclingDocument, refs: list[ProvenanceItem]) -> tuple[PageBox, ...]:
    boxes = []
    for ref in refs:
        page = document.pages.get(ref.page_no)
        if page is None or page.size.width <= 0 or page.size.height <= 0:
            continue
        w, h = page.size.width, page.size.height
        b = ref.bbox.to_top_left_origin(page_height=h)
        box = (max(0.0, b.l / w), max(0.0, b.t / h), min(1.0, b.r / w), min(1.0, b.b / h))
        if box[0] < box[2] and box[1] < box[3]:
            boxes.append(box)
    return tuple(dict.fromkeys(boxes))


def _parts(document: DoclingDocument, text: str, meta: DocMeta) -> Iterator[ParsedChunk]:
    headings = tuple(meta.headings or ())
    items = meta.doc_items
    if not text and headings:
        # Docling emits empty sections with the entire ancestry in doc_items.
        items = items[-1:]
        text = headings[-1]
    refs = [ref for item in items for ref in item.prov if ref.page_no > 0]
    pages = {ref.page_no for ref in refs}
    if not text or not items:
        return
    kind = items[0].label.value
    if len(pages) == 1:
        yield ParsedChunk(text, refs[0].page_no, headings, _boxes(document, refs), kind)
        return
    logging.getLogger(__name__).warning("Omitted passage without reliable page provenance")


def _bounded(part: ParsedChunk, chunker: HybridChunker) -> Iterator[ParsedChunk]:
    """Bound raw heading and multi-page spans that bypass Docling's token splitter."""
    if chunker.tokenizer.count_tokens(part.text) <= chunker.max_tokens:
        yield part
        return
    mid = len(part.text) // 2
    if not mid:
        yield part
        return
    split = part.text.rfind(" ", mid // 2, mid + 1)
    if split <= 0:
        split = mid
    for half in (part.text[:split], part.text[split:]):
        if half.strip():
            yield from _bounded(replace(part, text=half.strip()), chunker)


def chunk_document(document: DoclingDocument, chunker: HybridChunker) -> list[ParsedChunk]:
    """Merge peers only inside a single page and section, respecting the tokenizer budget."""
    # Preserve headings at their actual location even when Docling only includes
    # them as metadata on a later page. Use document order, not geometric order.
    order: dict[str, int] = {}
    pieces: list[tuple[int, ParsedChunk]] = []
    ancestors: dict[int, str] = {}
    for i, (item, _) in enumerate(document.iterate_items()):
        order[item.self_ref] = i
        if isinstance(item, (TitleItem, SectionHeaderItem)) and item.text.strip():
            level = item.level if isinstance(item, SectionHeaderItem) else 0
            ancestors = {k: v for k, v in ancestors.items() if k < level}
            ancestors[level] = item.text.strip()
            meta = DocMeta(doc_items=[item], headings=list(ancestors.values()))
            pieces.extend((i, part) for part in _parts(document, item.text.strip(), meta))
    emitted: set[str] = set()
    for chunk in chunker.chunk(document):
        if not isinstance(chunk.meta, DocMeta):
            continue
        items = chunk.meta.doc_items
        if not items:
            continue
        # The metadata contains base DocItems without the original text. Resolve
        # them before using character spans or testing for an already emitted title.
        leaf = items[-1].get_ref().resolve(document)
        if isinstance(leaf, (SectionHeaderItem, TitleItem)) and leaf.text.strip():
            continue
        pos = order.get(items[0].self_ref, len(order))
        if len({r.page_no for i in items for r in i.prov}) <= 1:
            pieces.extend((pos, part) for part in _parts(document, chunk.text.strip(), chunk.meta))
            continue
        # A long item can occur in multiple token windows. Split its original body
        # once at the PDF's page spans, then apply the token limit per page.
        for item in items:
            if item.self_ref in emitted:
                continue
            emitted.add(item.self_ref)
            original = item.get_ref().resolve(document)
            if not isinstance(original, TextItem):
                logging.getLogger(__name__).warning("Omitted compound item without page text")
                continue
            pos = order.get(item.self_ref, pos)
            for ref in original.prov:
                start, end = ref.charspan
                body = original.text if len(original.prov) == 1 else original.text[start:end]
                if body.strip() and ref.page_no > 0:
                    part = ParsedChunk(
                        body.strip(),
                        ref.page_no,
                        tuple(chunk.meta.headings or ()),
                        _boxes(document, [ref]),
                        item.label.value,
                    )
                    pieces.append((pos, part))
    chunks: list[ParsedChunk] = []
    ordered = sorted(pieces, key=lambda pair: pair[0])
    for part in (p for _, piece in ordered for p in _bounded(piece, chunker)):
        prev = chunks[-1] if chunks else None
        if (
            prev
            and prev.page == part.page
            and prev.headings == part.headings
            and (
                prev.content_type == part.content_type
                or prev.content_type in ("title", "section_header")
            )
            and part.content_type != "table"
        ):
            merged = prev.text + "\n" + part.text
            full = (
                merged
                if part.headings and prev.text == part.headings[-1]
                else "\n".join((*part.headings, merged))
            )
            if chunker.tokenizer.count_tokens(full) <= chunker.max_tokens:
                chunks[-1] = replace(
                    prev,
                    text=merged,
                    content_type=part.content_type,
                    boxes=tuple(dict.fromkeys(prev.boxes + part.boxes)),
                )
                continue
        chunks.append(part)
    return chunks
