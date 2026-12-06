"""The real parser child (Docling, openpyxl) behind IsolatedParser, as the worker-ingestion image runs it.

Files have no extension, as in storage. Runs only where the "ingestion" extra is installed (the
worker-ingestion image, CI job "Ingestion"); the models come from ``DOCLING_ARTIFACTS_PATH`` and Hugging Face
is offline, so nothing is downloaded.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from plummy.application.ingestion.parsing import BlockKind, NormalizedDocument, ParseError, ParseLimits
from plummy.domain.file_types import DocumentFormat
from plummy.infrastructure.parsing.isolated import IsolatedParser
from tests.pdf_samples import BookLine, book_pdf_bytes, pdf_bytes, scan_pdf_bytes

pytest.importorskip("docling", reason="the ingestion extra is not installed")
pytestmark = pytest.mark.ingestion

FORMATS = frozenset({DocumentFormat.PDF, DocumentFormat.DOCX, DocumentFormat.XLSX})
LIMITS = ParseLimits(timeout_seconds=240)


@pytest.fixture
def parser(tmp_path: Path) -> IsolatedParser:
    assert os.environ.get("HF_HUB_OFFLINE") == "1"
    return IsolatedParser("docling/test", FORMATS, scratch_dir=tmp_path / "scratch")


async def parse(
    parser: IsolatedParser, path: Path, file_format: DocumentFormat, limits: ParseLimits = LIMITS
) -> NormalizedDocument:
    return await parser.parse(path, file_format, limits)


async def test_pdf_text_with_pages(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "policy"
    path.write_bytes(
        pdf_bytes(
            [
                ["Vacation policy", "Employees get 28 days of paid leave."],
                ["Transfers", "Leave can be moved."],
            ]
        )
    )
    document = await parse(parser, path, DocumentFormat.PDF)
    assert document.page_count == 2
    text = {block.page: block.text for block in document.blocks}
    joined = " ".join(block.text for block in document.blocks)
    assert "28 days of paid leave" in joined
    assert "Leave can be moved" in joined
    assert set(text) == {1, 2}


async def test_short_pdf_goes_through_the_layout_models(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "short"
    path.write_bytes(pdf_bytes([["Some text"]]))
    document = await parse(parser, path, DocumentFormat.PDF)
    assert document.metadata == {"pdf_mode": "layout"}


async def test_long_pdf_is_read_from_its_text_layer(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "book"
    path.write_bytes(
        pdf_bytes(
            [
                ["Chapter one", "The rules of appli-", "cation are simple.", "", "1"],
                ["Chapter two", "Leave can be moved.", "2"],
                ["Chapter three", "Nothing else."],
            ]
        )
    )
    limits = ParseLimits(timeout_seconds=240, pdf_layout_max_pages=2)
    document = await parse(parser, path, DocumentFormat.PDF, limits)
    assert document.page_count == 3
    assert document.metadata["pdf_mode"] == "text"
    assert document.metadata["parser"].startswith("pdfium-text/")
    assert "fallback" not in document.metadata
    assert {block.kind for block in document.blocks} == {BlockKind.PARAGRAPH}
    by_page: dict[int | None, str] = {}
    for block in document.blocks:
        by_page[block.page] = f"{by_page.get(block.page, '')} {block.text}".strip()
    assert set(by_page) == {1, 2, 3}
    assert "application are simple." in by_page[1]
    assert "Leave can be moved." in by_page[2]
    assert not any(block.text.strip() in {"1", "2"} for block in document.blocks)  # page numbers dropped


HEADER = ("Employee Handbook", 250)
HANDBOOK: list[list[BookLine]] = [
    [
        HEADER,
        ("Leave policy applies to every employee of the company and describes how", 90),
        ("paid leave is requested, ap-", 72),
        ("proved and moved between calendar years without losing any of the days.", 72),
        ("Requests are sent to the manager at least two weeks in advance so that the", 90),
        ("team can plan the work; the manager answers within three working days and", 72),
        ("1", 300),
    ],
    [
        HEADER,
        ("records the decision in the HR system. Unused days are carried over to the", 90),
        ("next year automatically.", 72),
        ("Sick leave is separate from paid leave and requires a certificate from a", 90),
        ("doctor issued on the first day of the illness.", 72),
        ("2", 300),
    ],
    [
        HEADER,
        ("Remote work is allowed up to two days a week when the role permits it and", 90),
        ("the manager agrees in writing; the request names the days of the week and", 72),
        ("the place of work. Equipment for remote work is provided by the company", 72),
        ("on request and returned when the employee leaves; the employee stays", 72),
        ("reachable during working hours 3", 72),
    ],
    [
        HEADER,
        ("and keeps company data on approved devices only, which IT checks once a", 72),
        ("year during the security review.", 72),
        ("Questions about this policy go to the HR department, which answers all", 90),
        ("of them within one week of the request.", 72),
        ("1 HR answers by email.", 72, 8, 10),
        ("4", 300),
    ],
]


async def test_text_mode_paragraphs_without_page_numbers_and_running_headers(
    parser: IsolatedParser, tmp_path: Path
) -> None:
    """ADR-036 on a real text layer: whole paragraphs, also across pages; no page numbers, no running
    header; a broken word joined; a footnote kept; nothing else lost."""
    path = tmp_path / "handbook"
    path.write_bytes(book_pdf_bytes(HANDBOOK))
    limits = ParseLimits(timeout_seconds=240, pdf_layout_max_pages=1)
    document = await parse(parser, path, DocumentFormat.PDF, limits)
    assert document.metadata["pdf_mode"] == "text"
    assert [(block.text, block.page, block.page_end) for block in document.blocks] == [
        (
            "Leave policy applies to every employee of the company and describes how paid leave is "
            "requested, approved and moved between calendar years without losing any of the days.",
            1,
            None,
        ),
        (
            "Requests are sent to the manager at least two weeks in advance so that the team can plan the "
            "work; the manager answers within three working days and records the decision in the HR system. "
            "Unused days are carried over to the next year automatically.",
            1,
            2,
        ),
        (
            "Sick leave is separate from paid leave and requires a certificate from a doctor issued on the "
            "first day of the illness.",
            2,
            None,
        ),
        (
            "Remote work is allowed up to two days a week when the role permits it and the manager agrees in "
            "writing; the request names the days of the week and the place of work. Equipment for "
            "remote work is provided by the company on request and returned when the employee leaves; the "
            "employee stays reachable during working hours and keeps company data on approved devices only, "
            "which IT checks once a year during the security review.",
            3,
            4,
        ),
        (
            "Questions about this policy go to the HR department, which answers all of them within one week "
            "of the request.",
            4,
            None,
        ),
        ("1 HR answers by email.", 4, None),
    ]
    words = {word for page in HANDBOOK for text, *_ in page[1:] for word in text.split()}
    text = " ".join(block.text for block in document.blocks).split()
    assert {word for word in words if word not in text} == {"ap-", "proved", "2", "3", "4"}
    assert "Handbook" not in text


async def test_layout_mode_joins_a_paragraph_cut_by_a_page_break(
    parser: IsolatedParser, tmp_path: Path
) -> None:
    path = tmp_path / "short"
    path.write_bytes(book_pdf_bytes(HANDBOOK[:2]))
    document = await parse(parser, path, DocumentFormat.PDF)
    assert document.metadata["pdf_mode"] == "layout"
    # Docling may keep a hand-written page as one text item; the paragraph still ends up in one block.
    [joined] = [block for block in document.blocks if "three working days and" in block.text]
    assert "records the decision in the HR system" in joined.text
    assert (joined.page, joined.page_end) == (1, 2)


async def test_page_limit_applies_in_text_mode(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "long"
    path.write_bytes(pdf_bytes([[f"Page {n}"] for n in range(3)]))
    limits = ParseLimits(timeout_seconds=240, max_pages=2, pdf_layout_max_pages=1)
    with pytest.raises(ParseError) as error:
        await parse(parser, path, DocumentFormat.PDF, limits)
    assert error.value.code == "page_limit_exceeded"


async def test_text_mode_text_budget(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "long"
    path.write_bytes(pdf_bytes([["x" * 60] for _ in range(3)]))
    limits = ParseLimits(timeout_seconds=240, pdf_layout_max_pages=1, max_text_chars=100)
    with pytest.raises(ParseError) as error:
        await parse(parser, path, DocumentFormat.PDF, limits)
    assert error.value.code == "text_limit_exceeded"


async def test_pdf_page_limit_is_checked_before_conversion(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "long"
    path.write_bytes(pdf_bytes([[f"Page {n}"] for n in range(3)]))
    with pytest.raises(ParseError) as error:
        await parse(parser, path, DocumentFormat.PDF, ParseLimits(timeout_seconds=240, max_pages=2))
    assert error.value.code == "page_limit_exceeded"


@pytest.mark.parametrize("layout_max_pages", [100, 0])
async def test_broken_pdf(parser: IsolatedParser, tmp_path: Path, layout_max_pages: int) -> None:
    path = tmp_path / "broken"
    path.write_bytes(b"%PDF-1.4\n" + os.urandom(2048))
    limits = ParseLimits(timeout_seconds=240, pdf_layout_max_pages=layout_max_pages)
    with pytest.raises(ParseError) as error:
        await parse(parser, path, DocumentFormat.PDF, limits)
    assert error.value.code == "parse_failed"


async def test_docx_headings_sections_and_table(parser: IsolatedParser, tmp_path: Path) -> None:
    from docx import Document

    source = Document()
    source.add_heading("Handbook", 1)
    source.add_paragraph("Welcome to the company.")
    source.add_heading("Leave", 2)
    source.add_paragraph("Leave is 28 days.")
    table = source.add_table(rows=2, cols=2)
    for (row, column), value in {(0, 0): "Type", (0, 1): "Days", (1, 0): "Annual", (1, 1): "28"}.items():
        table.cell(row, column).text = value
    path = tmp_path / "handbook"
    source.save(str(path))

    document = await parse(parser, path, DocumentFormat.DOCX)
    headings = [
        (block.text, block.section_path) for block in document.blocks if block.kind is BlockKind.HEADING
    ]
    assert headings == [("Handbook", ("Handbook",)), ("Leave", ("Handbook", "Leave"))]
    paragraph = next(block for block in document.blocks if block.text == "Leave is 28 days.")
    assert paragraph.section_path == ("Handbook", "Leave")
    [table_block] = [block for block in document.blocks if block.kind is BlockKind.TABLE]
    assert "Annual" in table_block.text
    assert "28" in table_block.text


async def test_xlsx_rows_keep_sheet_and_row_numbers(parser: IsolatedParser, tmp_path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Budget"
    sheet.append(["Item", "Cost"])
    sheet.append(["Laptops", 1200.0])
    sheet.append([None, None])
    sheet.append(["Desks", 300])
    workbook.create_sheet("Empty")
    path = tmp_path / "budget"
    workbook.save(path)

    document = await parse(parser, path, DocumentFormat.XLSX)
    assert [(b.kind, b.text, b.sheet, b.row) for b in document.blocks] == [
        (BlockKind.HEADING, "Budget", "Budget", None),
        (BlockKind.ROW, "Item: Laptops; Cost: 1200", "Budget", 2),
        (BlockKind.ROW, "Item: Desks; Cost: 300", "Budget", 4),
    ]

    limited = ParseLimits(timeout_seconds=240, max_sheets=1)
    with pytest.raises(ParseError) as error:
        await parse(parser, path, DocumentFormat.XLSX, limited)
    assert error.value.code == "sheet_limit_exceeded"


async def test_timeout_and_memory_limits_apply_to_docling(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "policy"
    path.write_bytes(docx_bytes("Some text"))  # DOCX has no text-mode fallback, so the limit error surfaces
    with pytest.raises(ParseError) as error:
        await parse(parser, path, DocumentFormat.DOCX, ParseLimits(timeout_seconds=1))
    assert error.value.code == "parse_timeout"
    with pytest.raises(ParseError) as error:
        await parse(
            parser, path, DocumentFormat.DOCX, ParseLimits(timeout_seconds=240, memory_bytes=64 * 1024**2)
        )
    assert error.value.code in {"parse_resource_limit", "parse_failed"}


async def test_pdf_falls_back_to_its_text_layer_when_the_layout_run_runs_out_of_memory(
    parser: IsolatedParser, tmp_path: Path
) -> None:
    path = tmp_path / "policy"
    path.write_bytes(pdf_bytes([["Vacation policy", "Employees get 28 days of paid leave."]]))
    # Enough address space for pdfium, far too little for the layout models (PyTorch alone reserves more).
    limits = ParseLimits(timeout_seconds=240, memory_bytes=1024**3)
    document = await parse(parser, path, DocumentFormat.PDF, limits)
    assert document.metadata["pdf_mode"] == "text"
    assert document.metadata["fallback"] == "parse_resource_limit"
    assert [block.page for block in document.blocks] == [1]
    assert "28 days of paid leave" in document.blocks[0].text


# --- scanned PDFs: OCR (ADR-035) ---------------------------------------------------------------------------

SCAN_JPEG = (Path(__file__).parent.parent / "fixtures" / "scan-ru.jpg").read_bytes()  # 1240 x 760, grayscale


def scan(tmp_path: Path, *, pages: int = 1, text_pages: int = 0) -> Path:
    path = tmp_path / "scan"
    path.write_bytes(scan_pdf_bytes(SCAN_JPEG, 1240, 760, pages=pages, text_pages=text_pages))
    return path


def words(document: NormalizedDocument) -> str:
    return " ".join(" ".join(block.text for block in document.blocks).lower().split())


async def test_scanned_pdf_is_recognized(parser: IsolatedParser, tmp_path: Path) -> None:
    document = await parse(parser, scan(tmp_path), DocumentFormat.PDF)
    assert document.metadata["pdf_mode"] == "ocr"
    assert document.metadata["ocr_pages"] == "1"
    assert document.page_count == 1
    assert {block.page for block in document.blocks} == {1}
    text = words(document)
    for expected in ("договор поставки", "покупател", "оборудование", "двенадцать месяцев", "арбитражном"):
        assert expected in text, expected
    assert "invoice total" in text  # English through the same recognizer, in Latin letters


async def test_mixed_pdf_keeps_its_text_layer_and_recognizes_the_scan(
    parser: IsolatedParser, tmp_path: Path
) -> None:
    document = await parse(parser, scan(tmp_path, text_pages=1), DocumentFormat.PDF)
    assert document.metadata["pdf_mode"] == "ocr"
    assert document.metadata["ocr_pages"] == "1"
    pages = {block.page for block in document.blocks}
    assert pages == {1, 2}
    page_one = " ".join(block.text for block in document.blocks if block.page == 1)
    assert "Text page 1 of the mixed document." in page_one
    assert "оборудование" in " ".join(block.text for block in document.blocks if block.page == 2).lower()


async def test_scan_with_a_watermark_line_is_still_a_scan(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "scan"
    path.write_bytes(scan_pdf_bytes(SCAN_JPEG, 1240, 760, watermark="Scanned with PocketScan"))
    document = await parse(parser, path, DocumentFormat.PDF)
    assert document.metadata["pdf_mode"] == "ocr"
    assert "оборудование" in words(document)


async def test_scanned_pdf_over_the_ocr_page_limit(parser: IsolatedParser, tmp_path: Path) -> None:
    with pytest.raises(ParseError) as error:
        await parse(parser, scan(tmp_path, pages=3), DocumentFormat.PDF, ParseLimits(ocr_max_pages=2))
    assert error.value.code == "ocr_page_limit_exceeded"


async def test_mixed_pdf_over_the_ocr_page_limit_keeps_its_text_layer(
    parser: IsolatedParser, tmp_path: Path
) -> None:
    path = scan(tmp_path, pages=1, text_pages=2)
    document = await parse(
        parser, path, DocumentFormat.PDF, ParseLimits(timeout_seconds=240, ocr_max_pages=2)
    )
    assert document.metadata["pdf_mode"] == "layout"
    assert {block.page for block in document.blocks} == {1, 2}


async def test_ocr_timeout(parser: IsolatedParser, tmp_path: Path) -> None:
    limits = ParseLimits(timeout_seconds=240, ocr_timeout_seconds=1)
    with pytest.raises(ParseError) as error:
        await parse(parser, scan(tmp_path), DocumentFormat.PDF, limits)
    assert error.value.code == "ocr_timeout"


async def test_ocr_timeout_keeps_the_text_layer_of_a_mixed_pdf(
    parser: IsolatedParser, tmp_path: Path
) -> None:
    limits = ParseLimits(timeout_seconds=240, ocr_timeout_seconds=1)
    document = await parse(parser, scan(tmp_path, text_pages=1), DocumentFormat.PDF, limits)
    assert document.metadata["pdf_mode"] == "text"
    assert document.metadata["fallback"] == "ocr_timeout"
    assert [block.page for block in document.blocks] == [1]


async def test_text_pdf_is_not_sent_to_ocr(parser: IsolatedParser, tmp_path: Path) -> None:
    path = tmp_path / "policy"
    path.write_bytes(pdf_bytes([["Vacation policy", "Employees get 28 days of paid leave."]]))
    document = await parse(parser, path, DocumentFormat.PDF)
    assert document.metadata["pdf_mode"] == "layout"
    assert "ocr_pages" not in document.metadata


# --- hostile files without the pipeline's checks in front (12.4, defense in depth) -----------------------

SECRET_PATH = "/etc/hostname"
SECRET = Path(SECRET_PATH).read_text().strip() if Path(SECRET_PATH).is_file() else "unreachable"


def with_declaration(source: bytes, part: str, declaration: str, placeholder: str, payload: str) -> bytes:
    """``source`` with ``declaration`` before the root of ``part`` and ``payload`` for the placeholder."""
    import io
    import zipfile

    original = zipfile.ZipFile(io.BytesIO(source))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
        for item in original.infolist():
            data = original.read(item.filename)
            if item.filename == part:
                head, _, rest = data.decode().partition("?>")
                data = (head + "?>" + declaration + rest.replace(placeholder, payload)).encode()
            out.writestr(item, data)
    return buffer.getvalue()


def docx_bytes(text: str) -> bytes:
    import io

    from docx import Document

    source = Document()
    source.add_paragraph(text)
    buffer = io.BytesIO()
    source.save(buffer)
    return buffer.getvalue()


def xlsx_bytes(text: str) -> bytes:
    import io

    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active["A1"] = text  # type: ignore[index]
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


EXTERNAL = f'<!DOCTYPE r [<!ENTITY x SYSTEM "file://{SECRET_PATH}">]>'
LAUGHS = (
    '<!DOCTYPE r [<!ENTITY a "AAAAAAAAAA"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
    '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;"><!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">'
    '<!ENTITY e "&d;&d;&d;&d;&d;&d;&d;&d;&d;&d;"><!ENTITY f "&e;&e;&e;&e;&e;&e;&e;&e;&e;&e;">]>'
)


@pytest.mark.parametrize(
    ("file_format", "build", "part"),
    [
        (DocumentFormat.DOCX, docx_bytes, "word/document.xml"),
        (DocumentFormat.XLSX, xlsx_bytes, "xl/worksheets/sheet1.xml"),
    ],
)
@pytest.mark.parametrize("declaration", [EXTERNAL, LAUGHS], ids=["xxe", "laughs"])
async def test_entity_declarations_never_reach_the_text(
    parser: IsolatedParser,
    tmp_path: Path,
    file_format: DocumentFormat,
    build: object,
    part: str,
    declaration: str,
) -> None:
    path = tmp_path / "hostile"
    hostile = with_declaration(build("MARKER"), part, declaration, "MARKER", "LEAK[&x;&f;]")  # type: ignore[operator]
    path.write_bytes(hostile)
    outcome = await parse_or_error(parser, path, file_format)
    if isinstance(outcome, ParseError):
        assert outcome.code in {"parse_failed", "no_text"}
        return
    text = " ".join(block.text for block in outcome.blocks)
    assert SECRET not in text
    assert "AAAAAAAAAA" * 10 not in text


async def parse_or_error(
    parser: IsolatedParser, path: Path, file_format: DocumentFormat
) -> NormalizedDocument | ParseError:
    try:
        return await parse(parser, path, file_format)
    except ParseError as error:
        return error
