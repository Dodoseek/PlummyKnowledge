"""``ParserProvider`` port and the parser-independent ``NormalizedDocument`` (ARCHITECTURE.md §8.3).

Stages 6-7 of the pipeline (ADR-008). Documents are untrusted input: parsers run with explicit limits, and
their output is plain text with its position (page, section, sheet, rows); nothing in it is executed or
interpreted later.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Protocol

from plummy.domain.documents import DocumentVersion, VersionStatus
from plummy.domain.file_types import DocumentFormat, format_for_mime

NORMALIZED_VERSION: Final = 1

# Raised when a parser change alters the text of documents already indexed (ADR-036): reindexing an indexed
# version whose chunks were built from an older revision parses the original again. Formats not listed are
# at revision 1; a stored extraction without the field is revision 1.
EXTRACTION_REVISIONS: Final[Mapping[DocumentFormat, int]] = {
    # 2: text-layer paragraphs, page numbers, hyphenation, paragraphs across pages; 3: running lines and page
    # numbers found by their place on the page too (a footer listed right after the header)
    DocumentFormat.PDF: 3,
}


def extraction_revision(file_format: DocumentFormat | None) -> int:
    return EXTRACTION_REVISIONS.get(file_format, 1) if file_format is not None else 1


def needs_reextraction(version: DocumentVersion) -> bool:
    """An indexed version whose chunks come from text of an older parser revision (ADR-036)."""
    if version.status is not VersionStatus.READY or version.active_chunk_set is None:
        return False
    current = extraction_revision(format_for_mime(version.mime_type))
    return (version.extraction_revision or 1) < current


class BlockKind(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    CODE = "code"
    ROW = "row"  # one spreadsheet / CSV row, rendered as "column: value" pairs


@dataclass(frozen=True, slots=True)
class DocumentBlock:
    kind: BlockKind
    text: str
    page: int | None = None
    section_path: tuple[str, ...] = ()
    sheet: str | None = None
    row: int | None = None  # 1-based row number in the sheet or file
    level: int | None = None  # heading level
    page_end: int | None = None  # last page of a paragraph that continues on the next pages

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind.value, "text": self.text}
        for name in ("page", "page_end", "sheet", "row", "level"):
            if (value := getattr(self, name)) is not None:
                data[name] = value
        if self.section_path:
            data["section_path"] = list(self.section_path)
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> DocumentBlock:
        return cls(
            kind=BlockKind(data["kind"]),
            text=str(data["text"]),
            page=data.get("page"),
            section_path=tuple(str(item) for item in data.get("section_path", ())),
            sheet=data.get("sheet"),
            row=data.get("row"),
            level=data.get("level"),
            page_end=data.get("page_end"),
        )


@dataclass(frozen=True, slots=True)
class NormalizedDocument:
    blocks: tuple[DocumentBlock, ...]
    page_count: int | None = None
    metadata: Mapping[str, str] = field(default_factory=dict)
    extraction_revision: int = 1  # set by the pipeline from EXTRACTION_REVISIONS, not by the parser

    @property
    def text_length(self) -> int:
        return sum(len(block.text) for block in self.blocks)

    def to_json(self) -> dict[str, Any]:
        return {
            "version": NORMALIZED_VERSION,
            "page_count": self.page_count,
            "metadata": dict(self.metadata),
            "extraction_revision": self.extraction_revision,
            "blocks": [block.to_json() for block in self.blocks],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> NormalizedDocument:
        if data.get("version") != NORMALIZED_VERSION:
            raise ValueError("unsupported normalized document version")
        return cls(
            blocks=tuple(DocumentBlock.from_json(block) for block in data["blocks"]),
            page_count=data.get("page_count"),
            metadata={str(key): str(value) for key, value in dict(data.get("metadata") or {}).items()},
            extraction_revision=int(data.get("extraction_revision") or 1),
        )


@dataclass(frozen=True, slots=True)
class ParseLimits:
    """Defaults are [Proposed] values of SECURITY_MODEL.md §9."""

    timeout_seconds: int = 300
    max_pages: int = 2000
    # Longer PDFs skip the layout models and are read from their text layer page by page (fast, little
    # memory; no tables or headings). Shorter ones fall back to it when the layout run hits a resource limit.
    pdf_layout_max_pages: int = 100
    # OCR of PDF pages without a text layer (ADR-035): scans longer than this are rejected, and the OCR run
    # gets its own, longer timeout (a dense A4 page takes 5-7 s on two CPUs).
    ocr_max_pages: int = 50
    ocr_timeout_seconds: int = 600
    max_sheets: int = 100
    max_rows: int = 200_000
    max_text_chars: int = 20_000_000
    # Address-space cap of the parser process. PyTorch reserves far more virtual memory than it uses (3 GiB
    # fails on a one-page PDF), so this only stops runaway allocations; resident memory is bounded by the
    # worker-ingestion container's cgroup limit (an OOM kill ends as ``parse_resource_limit``).
    memory_bytes: int = 12 * 1024 * 1024 * 1024
    max_output_bytes: int = 128 * 1024 * 1024


class ParseError(Exception):
    """A permanent parsing failure (the job is not retried). ``message`` never contains document text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ParserProvider(Protocol):
    @property
    def name(self) -> str:
        """Recorded in ``document_versions.parser`` (e.g. ``docling/2.150.1``), unless the document's
        ``metadata["parser"]`` names the engine that actually read it (e.g. ``pdfium-text/4.30.0``)."""
        ...

    def supported_formats(self) -> frozenset[DocumentFormat]: ...

    async def parse(self, path: Path, file_format: DocumentFormat, limits: ParseLimits) -> NormalizedDocument:
        """Raises :class:`ParseError`; ``OSError`` and other exceptions are treated as transient."""
        ...


class ParserRegistry:
    """Chooses the parser by the format confirmed in stages 3-4."""

    def __init__(self, parsers: list[ParserProvider]) -> None:
        self._by_format: dict[DocumentFormat, ParserProvider] = {}
        for parser in parsers:
            for file_format in parser.supported_formats():
                self._by_format.setdefault(file_format, parser)

    def for_format(self, file_format: DocumentFormat) -> ParserProvider:
        parser = self._by_format.get(file_format)
        if parser is None:
            raise ParseError("unsupported_media_type", "No parser is available for this format.")
        return parser
