"""Paragraphs of a PDF text layer (ADR-036): pure functions over the lines pdfium reports, no PDF library.

The text layer has no paragraphs: pdfium returns lines, usually without blank lines between paragraphs, with
page numbers, running headers and footers mixed in, and with words hyphenated at line ends. Here:

- running headers and footers (the same line at the top or bottom of many pages) are dropped;
- page numbers are dropped: a line that is only a number, and a number glued to the first or last line of a
  page when the neighbouring pages carry the matching numbers (books that print the number inside the text);
- lines become paragraphs by their geometry: a first-line indent, a short last line, a larger gap or a
  change of font size starts a new paragraph; without geometry only a blank line does;
- a word hyphenated at a line end is joined; the hyphen stays when the document spells the word with a
  hyphen elsewhere, when the second part is a particle ("всё-таки") or starts with a capital letter;
- a paragraph that continues on the next page (its last line is not the end of a sentence or reaches the
  right margin, and the next page does not start a new paragraph) becomes one paragraph with its page range;
  footnotes at the bottom of the page follow it. The case of the next word is not used: sentences in real
  documents do not always start with a capital letter.
"""

# ruff: noqa: RUF001, RUF003  (Russian words and typographic quotes and dashes in patterns)
from __future__ import annotations

import itertools
import re
import statistics
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Final

from plummy.application.ingestion.parsing import BlockKind, DocumentBlock

# A word broken at a line end. pdfium reports the hyphen of a broken word as \x02 or U+FFFE (and joins the
# lines itself in the latter case); a soft hyphen U+00AD is the same in documents that keep it.
BREAK: Final = "\x02"
_BREAK_CHARS: Final = "\x02\ufffe\u00ad"
_LINE_END_BREAK: Final = re.compile(r"(?<=\w)[-\x02\ufffe\u00ad]$")
_MARKED_BREAK: Final = re.compile(r"(\w*)[\x02\ufffe\u00ad]\s*(\w*)")
_NUMBER_LINE: Final = re.compile(r"^[-–—\s]*\d{1,5}[-–—\s]*$")
_HEAD_NUMBER: Final = re.compile(r"^(\d{1,4})\s+(?=\S)")
_TAIL_NUMBER: Final = re.compile(r"(?<=\S)\s+(\d{1,4})$")
_HYPHENATED: Final = re.compile(r"\w+(?:-\w+)+")
_WORD: Final = re.compile(r"\w+")
_DIGITS: Final = re.compile(r"\d+")
_NUMBER: Final = re.compile(r"\b\d+\b")
_SENTENCE_END: Final = re.compile(r"[.!?…][\"'»”’)\]]*$")
_TERMINAL: Final = re.compile(r"[.!?…:;][\"'»”’)\]]*$")

# Russian particles written with a hyphen: the hyphen of "всё-\nтаки" is part of the word.
PARTICLES: Final = frozenset({"то", "либо", "нибудь", "ка", "таки", "де"})
PREFIXES: Final = frozenset({"кое", "кой"})

# Page numbers glued to the text must agree with a page this close.
_NUMBER_WINDOW: Final = 3
# A running header or footer repeats on this share of the pages (and on at least _REPEATS_MIN pages).
_REPEATS_SHARE: Final = 0.3
_REPEATS_MIN: Final = 3
_REPEATS_MAX_CHARS: Final = 120


@dataclass(frozen=True, slots=True)
class Line:
    """One text line of a page; coordinates in PDF points, ``bottom`` grows upwards. Without geometry
    (``x0`` is None) only blank lines separate paragraphs."""

    text: str
    x0: float | None = None
    x1: float | None = None
    bottom: float | None = None  # of the first character
    size: float | None = None  # font size
    last_bottom: float | None = None  # of the last character (pdfium may join two lines of a broken word)

    @property
    def end_bottom(self) -> float | None:
        return self.last_bottom if self.last_bottom is not None else self.bottom

    @property
    def has_geometry(self) -> bool:
        return self.x0 is not None and self.x1 is not None and self.bottom is not None


@dataclass(slots=True)
class Paragraph:
    text: str
    page: int
    page_end: int
    continues: bool = True  # the first line is not indented: it may continue the previous page
    unfinished: bool = False  # does not end with the end of a sentence
    full: bool = False  # the last line reaches the right margin
    note: bool = False  # a footnote (smaller font) at the bottom of the page

    @property
    def may_continue(self) -> bool:
        """It may go on on the next page (decided with the first paragraph there, :func:`_continues`)."""
        return self.unfinished or self.full


def _continues(previous: Paragraph, following: Paragraph) -> bool:
    """An unfinished sentence goes on whatever the next page looks like (books indent the first line of every
    page, and a sentence may go on with a capital letter); a full last line only when the next page does not
    start a new paragraph."""
    return previous.unfinished or (previous.full and following.continues)


def clean_line(line: str) -> str:
    """Control and format characters removed except the break markers; whitespace collapsed."""
    kept = "".join(
        char
        for char in line
        if char in _BREAK_CHARS or char.isspace() or unicodedata.category(char)[0] != "C"
    )
    return " ".join(kept.split())


# --- running headers, footers and page numbers --------------------------------------------------------------


def _signature(text: str) -> str:
    """Digits ignored in a short line with one or two numbers ("Page 3 of 9"); other lines compare as they
    are, so body text with many numbers is never taken for a running line."""
    lowered = text.casefold()
    return _NUMBER.sub("#", lowered) if len(_NUMBER.findall(lowered)) <= 2 else lowered


def _edges(lines: Sequence[Line], depth: int) -> set[int]:
    """Indexes of the first and last ``depth`` lines with text, in reading order and on the page: the text
    layer may list a footer right after the header ("War and Peace", then "12 of 2882", then the body), so the
    lowest and highest lines by position count as edges too."""
    filled = [index for index, line in enumerate(lines) if line.text]
    edges = set(filled[:depth]) | set(filled[-depth:])
    placed = sorted(
        (index for index in filled if lines[index].bottom is not None),
        key=lambda index: lines[index].bottom or 0.0,
    )
    return edges | set(placed[:depth]) | set(placed[-depth:])


def _drop_running_lines(pages: list[list[Line]]) -> list[list[Line]]:
    """The first or last line of a page when it repeats on many pages."""
    if len(pages) < _REPEATS_MIN:
        return pages
    threshold = max(_REPEATS_MIN, int(len(pages) * _REPEATS_SHARE + 0.999))
    counts: Counter[str] = Counter()
    for lines in pages:
        counts.update(
            {
                _signature(lines[index].text)
                for index in _edges(lines, 1)
                if len(lines[index].text) <= _REPEATS_MAX_CHARS
            }
        )
    running = {signature for signature, count in counts.items() if count >= threshold}
    if not running:
        return pages
    return [
        [
            line
            for index, line in enumerate(lines)
            if not (index in _edges(lines, 1) and _signature(line.text) in running)
        ]
        for lines in pages
    ]


def _is_page_number_line(lines: Sequence[Line], index: int, edges: set[int]) -> bool:
    """A line that is only a number at the top or bottom of the page, or a small one anywhere (a footnote
    mark set as superscript). Elsewhere a number on its own line is content (a table value)."""
    line = lines[index]
    if not _NUMBER_LINE.match(line.text):
        return False
    if index in edges:
        return True
    sizes = [other.size for other in lines if other.size]
    return bool(line.size and sizes and line.size < 0.85 * statistics.median(sizes))


def _drop_number_lines(pages: list[list[Line]]) -> tuple[list[list[Line]], dict[int, set[int]]]:
    """Page numbers on their own line, and the numbers they show (evidence for numbers glued to text)."""
    evidence: dict[int, set[int]] = {}
    result = []
    for page, lines in enumerate(pages):
        edges = _edges(lines, 2)
        kept = []
        for index, line in enumerate(lines):
            if _is_page_number_line(lines, index, edges):
                if index in edges:
                    evidence.setdefault(page, set()).add(int(_DIGITS.findall(line.text)[0]))
                continue
            kept.append(line)
        result.append(kept)
    return result, evidence


def _accepted_numbers(candidates: dict[int, int], evidence: dict[int, set[int]]) -> set[int]:
    """Pages whose glued number fits the sequence: a page within the window carries ``number + distance``
    (glued or on a line of its own), or it differs in one digit from the number both neighbours imply (a
    misprint: "244" between 343 and 345)."""
    accepted = {
        page
        for page, number in candidates.items()
        if any(
            number + other - page in evidence.get(other, ())
            for other in range(page - _NUMBER_WINDOW, page + _NUMBER_WINDOW + 1)
            if other != page
        )
    }
    for page, number in candidates.items():
        expected = {value + 1 for value in evidence.get(page - 1, ())} & {
            value - 1 for value in evidence.get(page + 1, ())
        }
        if page not in accepted and any(_one_digit_apart(number, value) for value in expected):
            accepted.add(page)
    return accepted


def _one_digit_apart(first: int, second: int) -> bool:
    a, b = str(first), str(second)
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b, strict=True)) == 1


def _strip_glued_numbers(pages: list[list[Line]], evidence: dict[int, set[int]]) -> list[list[Line]]:
    """Numbers at the start of the first or the end of the last line that follow the page sequence."""
    firsts: dict[int, int] = {}
    lasts: dict[int, int] = {}
    heads: dict[int, int] = {}
    tails: dict[int, int] = {}
    for page, lines in enumerate(pages):
        filled = [index for index, line in enumerate(lines) if line.text]
        if not filled:
            continue
        firsts[page], lasts[page] = filled[0], filled[-1]
        if match := _HEAD_NUMBER.match(lines[filled[0]].text):
            heads[page] = int(match.group(1))
        if match := _TAIL_NUMBER.search(lines[filled[-1]].text):
            tails[page] = int(match.group(1))
    for candidates in (heads, tails):
        for page, number in candidates.items():
            evidence.setdefault(page, set()).add(number)
    pages = [list(lines) for lines in pages]
    for page in _accepted_numbers(heads, evidence):
        line = pages[page][firsts[page]]
        pages[page][firsts[page]] = _replace_text(line, _HEAD_NUMBER.sub("", line.text, count=1))
    for page in _accepted_numbers(tails, evidence):
        line = pages[page][lasts[page]]
        pages[page][lasts[page]] = _replace_text(line, _TAIL_NUMBER.sub("", line.text, count=1))
    return pages


def _replace_text(line: Line, text: str) -> Line:
    return Line(text, line.x0, line.x1, line.bottom, line.size, line.last_bottom)


# --- hyphenation --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Vocabulary:
    """Words of the document: spelled with a hyphen inside a line, and spelled without one."""

    hyphenated: frozenset[str]
    plain: frozenset[str]

    @classmethod
    def of(cls, texts: Iterable[str]) -> Vocabulary:
        hyphenated: set[str] = set()
        plain: set[str] = set()
        for text in texts:
            text = re.sub(f"\\w*[{_BREAK_CHARS}]\\w*", " ", text).casefold()
            hyphenated.update(_HYPHENATED.findall(text))
            plain.update(_WORD.findall(text))
        return cls(frozenset(hyphenated), frozenset(plain))


def _keeps_hyphen(left: str, right: str, vocabulary: Vocabulary) -> bool:
    if not left or not right:
        return True
    if right[0].isupper() or left[-1].isdigit() or right[0].isdigit():
        return True
    lowered_left, lowered_right = left.casefold(), right.casefold()
    if f"{lowered_left}-{lowered_right}" in vocabulary.hyphenated:
        return f"{lowered_left}{lowered_right}" not in vocabulary.plain
    return lowered_right in PARTICLES or lowered_left in PREFIXES


def resolve_breaks(text: str, vocabulary: Vocabulary) -> str:
    """Words broken by a marked hyphen joined, with or without the hyphen."""

    def join(match: re.Match[str]) -> str:
        left, right = match.group(1), match.group(2)
        return f"{left}-{right}" if _keeps_hyphen(left, right, vocabulary) else left + right

    return _MARKED_BREAK.sub(join, text)


def _join(current: str, line: str) -> str:
    """The next line appended: right after a hyphen at a word end (marked as a break), else after a space."""
    if not current:
        return line
    if _LINE_END_BREAK.search(current) and line[:1].isalnum():
        return current[:-1] + BREAK + line
    return f"{current} {line}"


# --- paragraphs of one page ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Layout:
    left: float
    right: float
    pitch: float | None
    size: float | None

    @property
    def width(self) -> float:
        return self.right - self.left

    def indented(self, line: Line) -> bool:
        if line.x0 is None:
            return False
        return line.x0 - self.left > max(6.0, 0.6 * (line.size or self.size or 10.0))

    def short(self, line: Line) -> bool:
        """The line ends before the right margin: the end of a paragraph (a sentence end, or far too short
        to be a line wrapped before a long word)."""
        if line.x1 is None:
            return False
        gap = self.right - line.x1
        if gap > 0.4 * self.width:
            return True
        return gap > 0.2 * self.width and bool(_TERMINAL.search(line.text))

    def full(self, line: Line) -> bool:
        return line.x1 is not None and self.right - line.x1 <= 0.15 * self.width

    def small(self, line: Line) -> bool:
        return bool(line.size and self.size and line.size < 0.85 * self.size)


# A page with fewer measured lines than this uses the margins of the whole document.
_PAGE_LAYOUT_MIN_LINES: Final = 3
# Margins of the whole document need enough lines to tell wrapped lines from short ones.
_DOCUMENT_LAYOUT_MIN_LINES: Final = 20


def _layout(lines: Sequence[Line]) -> _Layout | None:
    """Margins, line pitch and body font size of one page (its outermost body lines)."""
    measured = [line for line in lines if line.has_geometry]
    if len(measured) < _PAGE_LAYOUT_MIN_LINES or len(measured) != len(lines):
        return None
    size = _median([line.size for line in measured if line.size])
    body = [line for line in measured if not (size and line.size and line.size < 0.85 * size)] or measured
    left = min(line.x0 for line in body if line.x0 is not None)
    right = max(line.x1 for line in body if line.x1 is not None)
    return _checked_layout(left, right, _pitch([measured], size), size)


def _document_layout(pages: Sequence[Sequence[Line]]) -> _Layout | None:
    """Margins of the whole document for short pages: the most common left edge and the right edge most
    lines reach."""
    measured = [[line for line in lines if line.text and line.has_geometry] for lines in pages]
    lines = [line for page in measured for line in page]
    if len(lines) < _DOCUMENT_LAYOUT_MIN_LINES or any(
        line.text and not line.has_geometry for page in pages for line in page
    ):
        return None
    size = _median([line.size for line in lines if line.size])
    lefts = Counter(round(line.x0) for line in lines if line.x0 is not None)
    left = float(lefts.most_common(1)[0][0])
    rights = sorted(line.x1 for line in lines if line.x1 is not None)
    right = rights[min(len(rights) - 1, int(len(rights) * 0.95))]
    return _checked_layout(left, right, _pitch(measured, size), size)


def _checked_layout(left: float, right: float, pitch: float | None, size: float | None) -> _Layout | None:
    return _Layout(left, right, pitch, size) if right - left >= 100 else None


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def _pitch(pages: Sequence[Sequence[Line]], size: float | None) -> float | None:
    steps = [
        step
        for lines in pages
        for previous, line in itertools.pairwise(lines)
        if (step := _step(previous, line)) > 0.5 * (size or 10.0)
    ]
    return _median(steps)


def _step(previous: Line, line: Line) -> float:
    """The vertical distance from the end of ``previous`` to the start of ``line``."""
    if previous.end_bottom is None or line.bottom is None:
        return 0.0
    return abs(previous.end_bottom - line.bottom)


def _starts_paragraph(previous: Line, line: Line, layout: _Layout) -> bool:
    if layout.short(previous) or layout.indented(line):
        return True
    if layout.small(previous) != layout.small(line):
        return True
    return bool(layout.pitch and _step(previous, line) > 1.8 * layout.pitch)


def page_paragraphs(lines: Sequence[Line], page: int, document: _Layout | None = None) -> list[Paragraph]:
    """Paragraphs of one page (page numbers and running lines already removed); ``document`` is the layout
    of the whole document, used when the page has too few lines for its own."""
    layout = _layout([line for line in lines if line.text]) or document
    paragraphs: list[Paragraph] = []
    last_lines: list[Line] = []
    previous: Line | None = None
    for line in lines:
        if not line.text:
            if layout is None:
                previous = None  # a blank line ends the paragraph
            continue
        if previous is None or (layout is not None and _starts_paragraph(previous, line, layout)):
            paragraphs.append(
                Paragraph(
                    text=line.text,
                    page=page,
                    page_end=page,
                    continues=layout is None or not layout.indented(line),
                    note=layout is not None and layout.small(line),
                )
            )
            last_lines.append(line)
        else:
            paragraphs[-1].text = _join(paragraphs[-1].text, line.text)
            last_lines[-1] = line
        previous = line
    for paragraph, last in zip(paragraphs, last_lines, strict=True):
        paragraph.unfinished = not _SENTENCE_END.search(paragraph.text)
        paragraph.full = layout is not None and layout.full(last)
    return paragraphs


# --- the document -------------------------------------------------------------------------------------------


def _join_paragraphs(first: Paragraph, second: Paragraph) -> Paragraph:
    return Paragraph(
        text=_join(first.text, second.text),
        page=first.page,
        page_end=second.page_end,
        continues=first.continues,
        unfinished=second.unfinished,
        full=second.full,
        note=first.note,
    )


def document_paragraphs(pages: Sequence[Sequence[Line]]) -> list[Paragraph]:
    """Paragraphs of the whole document, in reading order, with their page range (pages are 1-based)."""
    cleaned = [[_replace_text(line, clean_line(line.text)) for line in lines] for lines in pages]
    cleaned = [[line for line in lines if line.text or not line.has_geometry] for lines in cleaned]
    cleaned, evidence = _drop_number_lines(cleaned)
    cleaned = _drop_running_lines(cleaned)
    cleaned = _strip_glued_numbers(cleaned, evidence)
    vocabulary = Vocabulary.of(line.text for lines in cleaned for line in lines)
    layout = _document_layout(cleaned)

    result: list[Paragraph] = []
    pending: Paragraph | None = None  # the last paragraph of the previous page, open at its end
    notes: list[Paragraph] = []  # footnotes of the page the pending paragraph started on
    for number, lines in enumerate(cleaned, start=1):
        paragraphs = page_paragraphs(lines, number, layout)
        main = [paragraph for paragraph in paragraphs if not paragraph.note]
        page_notes = [paragraph for paragraph in paragraphs if paragraph.note]
        if pending is not None:
            if main and _continues(pending, main[0]):
                pending = _join_paragraphs(pending, main.pop(0))
                if not main:  # the paragraph fills the whole page
                    notes.extend(page_notes)
                    continue
            result.append(pending)
            result.extend(notes)
            pending, notes = None, []
        if main and main[-1].may_continue:
            pending = main.pop()
            result.extend(main)
            notes = page_notes
        else:
            result.extend(main)
            result.extend(page_notes)
    if pending is not None:
        result.append(pending)
        result.extend(notes)
    for paragraph in result:
        paragraph.text = resolve_breaks(paragraph.text, vocabulary)
    return [paragraph for paragraph in result if paragraph.text.strip()]


def merge_page_breaks(blocks: Sequence[DocumentBlock]) -> list[DocumentBlock]:
    """Layout mode (Docling): a paragraph that is the last block of its page and does not end a sentence is
    joined with the first paragraph of the next page in the same section (page headers and footers are
    already gone). Hyphens at the join follow :func:`resolve_breaks`."""
    vocabulary = Vocabulary.of(block.text for block in blocks)
    merged: list[DocumentBlock] = []
    for block in blocks:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous.kind is BlockKind.PARAGRAPH
            and block.kind is BlockKind.PARAGRAPH
            and previous.page is not None
            and block.page == (previous.page_end or previous.page) + 1
            and previous.section_path == block.section_path
            and not _SENTENCE_END.search(previous.text)
        ):
            text = resolve_breaks(_join(previous.text, block.text), vocabulary)
            merged[-1] = replace(previous, text=text, page_end=block.page_end or block.page)
            continue
        merged.append(block)
    return merged
