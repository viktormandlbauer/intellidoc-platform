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

from intellidoc_platform.domain.documents import ParsedChunk

DEFAULT_OCR_LANGUAGES = ("deu", "eng")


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
        chunks = []
        for chunk in self._chunker.chunk(result.document):
            text = self._chunker.contextualize(chunk).strip()
            meta = chunk.meta
            if not text or not isinstance(meta, DocMeta):
                continue
            pages = [p.page_no for item in meta.doc_items for p in item.prov]
            chunks.append(
                ParsedChunk(
                    text=text,
                    page=min(pages) if pages else 1,
                    headings=tuple(meta.headings or ()),
                )
            )
        return chunks
