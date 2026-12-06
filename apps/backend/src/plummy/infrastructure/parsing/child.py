"""Parser child process: ``python -m plummy.infrastructure.parsing.child`` (started by ``IsolatedParser``).

Reads one JSON request on stdin, writes one JSON object on stdout. Runs under rlimits with a minimal
environment and, in production, in the ``worker-ingestion`` container without network access.

- PDF and DOCX: Docling (layout and table structure models from the image); a paragraph cut by a page break
  is joined again (``pdf_text.merge_page_breaks``, ADR-036);
- PDF with pages without a text layer (scans): Docling with RapidOCR (ru/uk/be + en, models from the image,
  ADR-035). The first run only finds those pages and answers ``needs_ocr``; the parent starts an OCR run
  (``pdf_mode = "ocr"``) with the longer OCR timeout;
- PDF in text mode: the text layer through pdfium, no layout models; lines become paragraphs by their
  geometry, without page numbers and running headers, across page breaks (``pdf_text``, ADR-036). Used for
  PDFs longer than ``pdf_layout_max_pages`` and when the parent asks for it after the layout run ran out of
  memory or time (``pdf_mode = "text"``);
- XLSX: openpyxl in read-only mode, so every row keeps its sheet and row number for citations.
"""

from __future__ import annotations

import datetime as dt
import importlib.metadata
import json
import os
import re
import sys
import unicodedata
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from plummy.application.ingestion.parsing import (
    BlockKind,
    DocumentBlock,
    NormalizedDocument,
    ParseError,
)
from plummy.domain.file_types import DocumentFormat
from plummy.infrastructure.parsing.isolated import PARSER_THREADS
from plummy.infrastructure.parsing.pdf_text import Line, document_paragraphs, merge_page_breaks

MAX_REQUEST_BYTES: Final = 64 * 1024
MAX_CELL_CHARS: Final = 2000
MAX_HEADING_CHARS: Final = 200
# A page needs OCR when its text layer is empty, or short and the page has an image: a scan, possibly with a
# scanner's watermark line ("Scanned with ..."). A short text page without images is left as it is.
SCANNED_PAGE_MAX_TEXT_CHARS: Final = 64
# RapidOCR language: the East Slavic PP-OCRv5 recognizer also reads Latin (English). Its models are
# downloaded into the image by ``docling-tools models download rapidocr --rapidocr-backend-lang
# onnxruntime:iso:ru-Cyrl`` (apps/backend/Dockerfile).
OCR_LANGUAGE: Final = "iso:ru"


class _TextBudget:
    def __init__(self, limit: int) -> None:
        self.left = limit

    def take(self, text: str) -> str:
        self.left -= len(text)
        if self.left < 0:
            raise ParseError("text_limit_exceeded", "The document has more text than allowed.")
        return text


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    return " ".join(str(value).split())[:MAX_CELL_CHARS]


def parse_xlsx(path: Path, request: dict[str, Any]) -> NormalizedDocument:
    from openpyxl import load_workbook

    budget = _TextBudget(int(request["max_text_chars"]))
    max_rows, max_sheets = int(request["max_rows"]), int(request["max_sheets"])
    try:
        workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    except Exception:
        raise ParseError("parse_failed", "The spreadsheet could not be read.") from None
    blocks: list[DocumentBlock] = []
    try:
        if len(workbook.sheetnames) > max_sheets:
            raise ParseError("sheet_limit_exceeded", "The workbook has more sheets than allowed.")
        for sheet in workbook.worksheets:
            name = str(sheet.title)[:MAX_HEADING_CHARS]
            header: list[str] | None = None
            for number, values in enumerate(sheet.iter_rows(values_only=True), start=1):
                cells = [_cell(value) for value in values]
                if not any(cells):
                    continue
                if header is None:
                    header = [cell or f"column {index}" for index, cell in enumerate(cells, start=1)]
                    blocks.append(DocumentBlock(BlockKind.HEADING, budget.take(name), sheet=name, level=1))
                    continue
                if len(blocks) >= max_rows:
                    raise ParseError("row_limit_exceeded", "The workbook has more rows than allowed.")
                pairs = [
                    f"{header[index] if index < len(header) else f'column {index + 1}'}: {value}"
                    for index, value in enumerate(cells)
                    if value
                ]
                text = budget.take("; ".join(pairs))
                blocks.append(
                    DocumentBlock(BlockKind.ROW, text, section_path=(name,), sheet=name, row=number)
                )
    finally:
        workbook.close()
    return NormalizedDocument(blocks=tuple(blocks), metadata={"sheets": str(len(workbook.sheetnames))})


def _open_pdf(path: Path) -> Any:
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise ParseError("encrypted_file", "Password-protected files are not supported.") from None
        raise ParseError("parse_failed", "The PDF could not be read.") from None


def _page_text(document: Any, index: int) -> str:
    page = document[index]
    try:
        text_page = page.get_textpage()
        try:
            return str(text_page.get_text_range())
        finally:
            text_page.close()
    finally:
        page.close()


def _is_scanned(document: Any, index: int) -> bool:
    import pypdfium2.raw as pdfium_c

    chars = sum(not char.isspace() for char in _page_text(document, index))
    if chars == 0:
        return True
    if chars >= SCANNED_PAGE_MAX_TEXT_CHARS:
        return False
    page = document[index]
    try:
        images = page.get_objects(filter=(pdfium_c.FPDF_PAGEOBJ_IMAGE,), max_depth=2)
        return next(iter(images), None) is not None
    finally:
        page.close()


def _inspect_pdf(path: Path, max_pages: int) -> tuple[int, int]:
    """The page count and the number of pages without a text layer (scanned pages)."""
    document = _open_pdf(path)
    try:
        page_count = len(document)
        if page_count > max_pages:
            raise ParseError("page_limit_exceeded", "The document has more pages than allowed.")
        without_text = sum(_is_scanned(document, index) for index in range(page_count))
    finally:
        document.close()
    return page_count, without_text


def _page_lines(document: Any, index: int, budget: _TextBudget) -> list[Line]:
    """The lines of one page with the position of their first and last character and their font size
    (pdfium's character boxes, ADR-036). Without a one-to-one match between text and characters (rare:
    characters outside the BMP) the lines come without geometry."""
    import pypdfium2.raw as pdfium_c

    page = document[index]
    try:
        text_page = page.get_textpage()
        try:
            text = budget.take(str(text_page.get_text_range()))
            measured = len(text) == text_page.count_chars()
            lines: list[Line] = []
            for start, end in _line_spans(text):
                raw = text[start:end]
                if not measured or not raw.strip():
                    lines.append(Line(raw))
                    continue
                first = start + len(raw) - len(raw.lstrip())
                last = start + len(raw.rstrip()) - 1
                left, bottom, _, _ = text_page.get_charbox(first, loose=True)
                _, last_bottom, right, _ = text_page.get_charbox(last, loose=True)
                size = float(pdfium_c.FPDFText_GetFontSize(text_page.raw, first)) or None
                lines.append(Line(raw, x0=left, x1=right, bottom=bottom, size=size, last_bottom=last_bottom))
            return lines
        finally:
            text_page.close()
    finally:
        page.close()


_NEWLINE: Final = re.compile(r"\r\n|\r|\n")


def _line_spans(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for separator in _NEWLINE.finditer(text):
        spans.append((start, separator.start()))
        start = separator.end()
    spans.append((start, len(text)))
    return spans


def _pdfium_version() -> str:
    try:
        return importlib.metadata.version("pypdfium2")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def parse_pdf_text(path: Path, request: dict[str, Any]) -> NormalizedDocument:
    """The text layer of every page, without layout models: fast and light on memory for long PDFs."""
    budget = _TextBudget(int(request["max_text_chars"]))
    max_pages = int(request["max_pages"])
    document = _open_pdf(path)
    blocks: list[DocumentBlock] = []
    try:
        page_count = len(document)
        if page_count > max_pages:
            raise ParseError("page_limit_exceeded", "The document has more pages than allowed.")
        pages = [_page_lines(document, index, budget) for index in range(page_count)]
    finally:
        document.close()
    for paragraph in document_paragraphs(pages):
        page_end = paragraph.page_end if paragraph.page_end != paragraph.page else None
        blocks.append(
            DocumentBlock(BlockKind.PARAGRAPH, paragraph.text, page=paragraph.page, page_end=page_end)
        )
    return NormalizedDocument(
        blocks=tuple(blocks),
        page_count=page_count,
        metadata={"pdf_mode": "text", "parser": f"pdfium-text/{_pdfium_version()}"},
    )


def parse_with_docling(
    path: Path,
    file_format: DocumentFormat,
    request: dict[str, Any],
    *,
    page_count: int | None = None,
    ocr: bool = False,
) -> NormalizedDocument:
    from docling.datamodel.accelerator_options import AcceleratorOptions
    from docling.datamodel.base_models import ConversionStatus, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    max_pages = int(request["max_pages"])
    options = PdfPipelineOptions(
        artifacts_path=os.environ.get("DOCLING_ARTIFACTS_PATH") or None,
        accelerator_options=AcceleratorOptions(num_threads=PARSER_THREADS, device="cpu"),
        do_ocr=ocr,
        ocr_options=RapidOcrOptions(lang=[OCR_LANGUAGE], backend="onnxruntime", detect_orientation=True),
        do_table_structure=True,
        enable_remote_services=False,
    )
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )
    try:
        result = converter.convert(path, max_num_pages=max_pages, raises_on_error=False)
    except Exception:
        raise ParseError("parse_failed", "The document could not be parsed.") from None
    if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        raise ParseError("parse_failed", "The document could not be parsed.")
    document = result.document
    blocks = merge_page_breaks(
        _docling_blocks(document, _TextBudget(int(request["max_text_chars"])), ocr=ocr)
    )
    metadata = {"pdf_mode": "ocr" if ocr else "layout"} if file_format is DocumentFormat.PDF else {}
    return NormalizedDocument(
        blocks=tuple(blocks), page_count=page_count or document.num_pages() or None, metadata=metadata
    )


def parse_pdf(path: Path, request: dict[str, Any]) -> NormalizedDocument:
    """Layout models for short PDFs (tables, headings); the text layer for long ones or when asked; OCR for
    PDFs with scanned pages (ADR-035)."""
    mode = request.get("pdf_mode")
    if mode == "text":
        return parse_pdf_text(path, request)
    page_count, without_text = _inspect_pdf(path, int(request["max_pages"]))
    ocr_max_pages = int(request.get("ocr_max_pages", 0))
    if mode == "ocr":
        if page_count > ocr_max_pages:
            raise ParseError("ocr_page_limit_exceeded", "The scanned document has more pages than allowed.")
        document = parse_with_docling(path, DocumentFormat.PDF, request, page_count=page_count, ocr=True)
        return replace(document, metadata={**document.metadata, "ocr_pages": str(without_text)})
    if without_text:
        if page_count <= ocr_max_pages:
            raise ParseError("needs_ocr", "Some pages have no text layer.")
        if without_text == page_count:
            raise ParseError("ocr_page_limit_exceeded", "The scanned document has more pages than allowed.")
    if page_count > int(request.get("pdf_layout_max_pages", page_count)):
        return parse_pdf_text(path, request)
    return parse_with_docling(path, DocumentFormat.PDF, request, page_count=page_count)


# Letters that OCR confuses between Cyrillic and Latin (same shape). A word is written in the script of the
# majority of its unambiguous letters: "Invoice" read with Cyrillic "o", "i", "c", "e" becomes Latin again, a
# Russian word with a Latin "o" becomes Cyrillic. A word made only of look-alikes ("OOO") takes the script of
# the text around it, and a digit "3" inside a Cyrillic word is the letter ZE.
_CYRILLIC_TO_LATIN: Final = dict(zip("аеорсухіјѕпАВЕКМНОРСТХІЈЅ", "aeopcyxijsnABEKMHOPCTXIJS", strict=True))
_LATIN_TO_CYRILLIC: Final = dict(zip("aeopcyxnABEKMHOPCTX", "аеорсухпАВЕКМНОРСТХ", strict=True))
_TOKEN: Final = re.compile(r"[^\W_]{2,}")
LATIN, CYRILLIC = "latin", "cyrillic"


def _script(char: str) -> str | None:
    name = unicodedata.name(char, "")
    if name.startswith("CYRILLIC"):
        return CYRILLIC
    if name.startswith("LATIN"):
        return LATIN
    return None


def _majority(text: str) -> str | None:
    """The script of most unambiguous letters of ``text`` (None on a tie)."""
    latin = cyrillic = 0
    for char in text:
        script = _script(char)
        if script == LATIN and char not in _LATIN_TO_CYRILLIC:
            latin += 1
        elif script == CYRILLIC and char not in _CYRILLIC_TO_LATIN:
            cyrillic += 1
    if latin == cyrillic:
        return None
    return LATIN if latin > cyrillic else CYRILLIC


def _fix_token(token: str, context: str | None) -> str:
    letters = [char for char in token if char.isalpha()]
    if len(letters) < 2:
        return token
    target = _majority(token) or context
    if target == LATIN:
        return "".join(_CYRILLIC_TO_LATIN.get(char, char) for char in token)
    if target == CYRILLIC:
        token = "".join(_LATIN_TO_CYRILLIC.get(char, char) for char in token)
        digits = {char for char in token if char.isdigit()}
        if digits == {"3"} and all(_script(char) == CYRILLIC for char in letters):
            token = token.replace("3", "\u0417")  # CYRILLIC CAPITAL LETTER ZE
    return token


def fix_mixed_scripts(text: str) -> str:
    """OCR text with look-alike letters of the other script put back into the script of each word."""
    context = _majority(text)
    return _TOKEN.sub(lambda match: _fix_token(match.group(0), context), text)


def _docling_blocks(document: Any, budget: _TextBudget, *, ocr: bool = False) -> list[DocumentBlock]:
    from docling_core.types.doc import (
        CodeItem,
        DocItemLabel,
        ListItem,
        SectionHeaderItem,
        TableItem,
        TextItem,
        TitleItem,
    )

    skipped = {DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER}
    clean = fix_mixed_scripts if ocr else str
    sections: list[tuple[int, str]] = []
    blocks: list[DocumentBlock] = []
    for item, _ in document.iterate_items():
        provenance = getattr(item, "prov", None) or []
        page = provenance[0].page_no if provenance else None
        if isinstance(item, TitleItem | SectionHeaderItem):
            level = 0 if isinstance(item, TitleItem) else int(getattr(item, "level", 1) or 1)
            title = " ".join(clean(item.text).split())[:MAX_HEADING_CHARS]
            if not title:
                continue
            while sections and sections[-1][0] >= level:
                sections.pop()
            sections.append((level, title))
            path = tuple(name for _, name in sections)
            blocks.append(
                DocumentBlock(
                    BlockKind.HEADING, budget.take(title), page=page, section_path=path, level=level
                )
            )
            continue
        path = tuple(name for _, name in sections)
        if isinstance(item, TableItem):
            text = item.export_to_markdown(doc=document).strip()
            kind = BlockKind.TABLE
        elif isinstance(item, CodeItem):
            text, kind = item.text.strip(), BlockKind.CODE
        elif isinstance(item, ListItem):
            text, kind = item.text.strip(), BlockKind.LIST_ITEM
        elif isinstance(item, TextItem) and item.label not in skipped:
            text, kind = item.text.strip(), BlockKind.PARAGRAPH
        else:
            continue  # pictures, page headers and footers
        if text:
            blocks.append(DocumentBlock(kind, budget.take(clean(text)), page=page, section_path=path))
    return blocks


def parse(request: dict[str, Any]) -> NormalizedDocument:
    path, file_format = Path(str(request["path"])), DocumentFormat(request["format"])
    if file_format is DocumentFormat.XLSX:
        document = parse_xlsx(path, request)
    elif file_format is DocumentFormat.PDF:
        document = parse_pdf(path, request)
    elif file_format is DocumentFormat.DOCX:
        document = parse_with_docling(path, file_format, request)
    else:
        raise ParseError("unsupported_media_type", "No parser is available for this format.")
    if not any(block.text.strip() for block in document.blocks):
        raise ParseError("no_text", "The document contains no extractable text.")
    return document


def main() -> int:
    raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
    try:
        if len(raw) > MAX_REQUEST_BYTES:
            raise ParseError("parse_failed", "Invalid parser request.")
        document = parse(json.loads(raw))
        reply: dict[str, Any] = {"ok": True, "document": document.to_json()}
    except ParseError as exc:
        reply = {"ok": False, "code": exc.code, "message": exc.message}
    except MemoryError:
        reply = {
            "ok": False,
            "code": "parse_resource_limit",
            "message": "Parsing exceeded the allowed memory.",
        }
    except Exception:
        reply = {"ok": False, "code": "parse_failed", "message": "The document could not be parsed."}
    sys.stdout.write(json.dumps(reply, ensure_ascii=False))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
