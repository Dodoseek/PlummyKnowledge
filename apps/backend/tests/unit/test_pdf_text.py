"""Paragraphs of a PDF text layer (ADR-036): pure functions over lines, no PDF library needed."""

# ruff: noqa: RUF001
from __future__ import annotations

import re

import pytest

from plummy.application.ingestion.parsing import BlockKind, DocumentBlock
from plummy.infrastructure.parsing.pdf_text import (
    Line,
    Vocabulary,
    clean_line,
    document_paragraphs,
    merge_page_breaks,
    page_paragraphs,
    resolve_breaks,
)

LEFT, RIGHT, PITCH, SIZE = 72.0, 522.0, 14.0, 12.0


class Page:
    """Lines laid out like a book page: body from LEFT to RIGHT, first-line indent of 18 pt."""

    def __init__(self) -> None:
        self.lines: list[Line] = []
        self.y = 750.0

    def line(
        self, text: str, *, indent: bool = False, end: float = RIGHT, size: float = SIZE, gap: float = 0
    ) -> Page:
        self.y -= PITCH + gap
        self.lines.append(Line(text, x0=LEFT + (18 if indent else 0), x1=end, bottom=self.y, size=size))
        return self


def texts(pages: list[list[Line]]) -> list[tuple[str, int, int]]:
    return [(p.text, p.page, p.page_end) for p in document_paragraphs(pages)]


def plain(*pages: str) -> list[list[Line]]:
    """Pages without geometry, as lines of text."""
    return [[Line(line) for line in page.split("\n")] for page in pages]


# --- paragraphs without geometry (blank lines only) ---------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("First line\nsecond line\n\nNew paragraph", ["First line second line", "New paragraph"]),
        ("appli-\ncation rules", ["application rules"]),
        ("appli\x02\ncation", ["application"]),
        ("appli\u00ad\ncation", ["application"]),
        ("при-\nнял", ["принял"]),  # Cyrillic
        ("Rhine-\nWestphalia", ["Rhine-Westphalia"]),  # a capital letter: a real hyphen
        ("всё\ufffeтаки", ["всё-таки"]),  # pdfium joined the lines itself and marked the hyphen
        ("кто-\nнибудь", ["кто-нибудь"]),  # a particle
        ("years 1990-\n2000 and on", ["years 1990-2000 and on"]),
        ("Top\nmiddle\n42\nvalue\nend", ["Top middle 42 value end"]),  # a number inside the page stays
        ("Text\n  12  \nmore", ["Text more"]),  # a page number line is dropped
        ("\u2014 7 \u2014\nChapter", ["Chapter"]),
        ("1812 overture", ["1812 overture"]),
        ("  \n\n \t ", []),
        ("a\x00b\x07c", ["abc"]),
    ],
)
def test_text_without_geometry(raw: str, expected: list[str]) -> None:
    assert [p.text for p in document_paragraphs(plain(raw))] == expected


def test_a_hyphen_the_document_writes_elsewhere_is_kept() -> None:
    [paragraph] = document_paragraphs(plain("каменно-строгим лицом. Лицо было каменно-\nстрогим."))
    assert paragraph.text == "каменно-строгим лицом. Лицо было каменно-строгим."
    [joined] = document_paragraphs(plain("Применение важно. Приме-\nнение"))
    assert joined.text == "Применение важно. Применение"


def test_resolve_breaks_and_vocabulary() -> None:
    vocabulary = Vocabulary.of(["well-known facts", "a wellknown typo is rare"])
    assert resolve_breaks("well\x02known", vocabulary) == "wellknown"  # both spellings: the plain one wins
    assert resolve_breaks("trailing\x02", vocabulary) == "trailing-"
    assert resolve_breaks("all\x02right", Vocabulary.of(["all-right"])) == "all-right"


def test_clean_line_keeps_break_markers_only() -> None:
    assert clean_line(" a\tb\x00 c\u200bd \x02 ") == "a b cd \x02"


# --- geometry -----------------------------------------------------------------------------------------------


def test_indent_short_line_gap_and_font_size_start_paragraphs() -> None:
    page = (
        Page()
        .line("First paragraph starts here and runs", indent=True)
        .line("to the margin and ends early.", end=300)
        .line("Second paragraph begins with an indent", indent=True)
        .line("and continues on the next line to the")
        .line("margin. Without punctuation a long line")
        .line("goes on")
        .line("Block paragraph after a gap", gap=12)
        .line("1 A footnote in a smaller font.", size=9)
    )
    paragraphs = page_paragraphs(page.lines, 1)
    assert [p.text for p in paragraphs] == [
        "First paragraph starts here and runs to the margin and ends early.",
        "Second paragraph begins with an indent and continues on the next line to the margin. Without "
        "punctuation a long line goes on",
        "Block paragraph after a gap",
        "1 A footnote in a smaller font.",
    ]
    assert [p.note for p in paragraphs] == [False, False, False, True]


def test_a_sentence_end_on_a_full_line_does_not_end_the_paragraph() -> None:
    page = Page().line("It ends here.", indent=True).line("Wrapped text goes on.").line("And on")
    assert [p.text for p in page_paragraphs(page.lines, 1)] == ["It ends here. Wrapped text goes on. And on"]


# --- page numbers and running headers -----------------------------------------------------------------------


def book(numbers: list[str | None], *, start: int = 10) -> list[list[Line]]:
    """Pages ending in the middle of a sentence; ``numbers`` glued to the last line (None: no number)."""
    pages = []
    for index, number in enumerate(numbers):
        words = " ".join(f"w{index}x{n}" for n in range(index + 3))
        page = Page().line(f"Text {words} goes on and on", indent=index == 0)
        last = f"and the sentence is cut at {words}"
        page.line(f"{last} {number}" if number else last)
        pages.append(page.lines)
    return pages


def test_page_numbers_glued_to_the_last_line_are_dropped() -> None:
    [paragraph] = document_paragraphs(book(["343", "344", "345", "346"]))
    assert not re.search(r"\b34[3-6]\b", paragraph.text)
    assert (paragraph.page, paragraph.page_end) == (1, 4)
    assert paragraph.text.count("Text ") == 4  # nothing else is lost


def test_a_misprinted_page_number_between_good_ones_is_dropped() -> None:
    [paragraph] = document_paragraphs(book(["343", "244", "345"]))
    assert "244" not in paragraph.text
    assert not re.search(r"\b34[35]\b", paragraph.text)


def test_numbers_that_do_not_follow_the_pages_stay() -> None:
    [paragraph] = document_paragraphs(book(["1812", None, "1945", None]))
    assert "1812" in paragraph.text
    assert "1945" in paragraph.text


def test_numbers_on_their_own_line_count_as_evidence() -> None:
    pages = book([None, "21", None])
    pages[0].append(Line("20", x0=290, x1=300, bottom=60, size=SIZE))
    pages[2].append(Line("22", x0=290, x1=300, bottom=60, size=SIZE))
    [paragraph] = document_paragraphs(pages)
    assert not re.search(r"\b2[012]\b", paragraph.text)


def test_running_headers_and_footers_are_dropped() -> None:
    pages = []
    bodies = ["Leave is 28 days.", "Ask your manager.", "Transfers are possible.", "Questions go to HR."]
    for number, body in enumerate(bodies, start=1):
        page = Page().line(f"ACME Handbook \u2014 page {number} of 4", end=300)
        page.line(f"Rule {number} of the handbook says", indent=True).line(body, end=300)
        page.line("Confidential", end=200)
        pages.append(page.lines)
    assert [text for text, _, _ in texts(pages)] == [
        f"Rule {number} of the handbook says {body}" for number, body in enumerate(bodies, start=1)
    ]


def test_a_footer_listed_after_the_header_is_dropped() -> None:
    """The text layer may give "Book title", then the footer "12 of 2882", then the body: the footer is the
    lowest line on the page, so it is a running line (and its number is not cut off alone, leaving "of 4")."""
    pages = []
    bodies = ["Leave is 28 days.", "Ask your manager.", "Transfers are possible.", "Questions go to HR."]
    for number, body in enumerate(bodies, start=1):
        page = Page().line("War and Peace", end=200)
        page.line(f"Rule {number} of the handbook says", indent=True).line(body, end=300)
        page.lines.insert(1, Line(f"{number} of 4", x0=LEFT, x1=120, bottom=40, size=SIZE))
        pages.append(page.lines)
    assert [text for text, _, _ in texts(pages)] == [
        f"Rule {number} of the handbook says {body}" for number, body in enumerate(bodies, start=1)
    ]


def test_a_line_repeated_inside_the_page_is_content() -> None:
    pages = []
    for number in range(1, 5):
        page = Page().line(f"Chapter {number} begins here and goes on", indent=True)
        page.line("Notice to all staff", end=250)
        page.line(f"Chapter {number} ends.", indent=True, end=300)
        page.line(f"Rule {number} closes the page.", indent=True, end=300)
        pages.append(page.lines)
    assert sum("Notice to all staff" in text for text, _, _ in texts(pages)) == 4


def test_a_short_document_keeps_its_lines() -> None:
    pages = plain("Same line\nBody one.", "Same line\nBody two.")
    assert "Same line" in " ".join(text for text, _, _ in texts(pages))


# --- paragraphs across pages --------------------------------------------------------------------------------


def test_an_unfinished_sentence_continues_on_an_indented_page() -> None:
    first = (
        Page()
        .line("The battle was lost and the prince", indent=True)
        .line("ran to the flag. Then he did not")
    )
    first.line("see how it ended, because")
    second = (
        Page().line("Something hit him on the head and he", indent=True).line("fell on his back.", end=300)
    )
    second.line("New paragraph.", indent=True, end=300)
    assert texts([first.lines, second.lines]) == [
        (
            "The battle was lost and the prince ran to the flag. Then he did not see how it ended, because "
            "Something hit him on the head and he fell on his back.",
            1,
            2,
        ),
        ("New paragraph.", 2, 2),
    ]


def test_a_sentence_may_go_on_with_a_lowercase_or_capital_letter() -> None:
    for start in ("then he left.", "Then he left."):
        pages = plain("He said that", start)
        assert texts(pages) == [(f"He said that {start}", 1, 2)]


def test_a_finished_paragraph_does_not_continue() -> None:
    first = (
        Page().line("The first paragraph is long enough", indent=True).line("to wrap and it ends.", end=300)
    )
    first.line("Also complete.", indent=True, end=300)
    second = (
        Page().line("next page starts a paragraph with a", indent=True).line("lowercase letter.", end=300)
    )
    second.line("More.", indent=True, end=200)
    assert [t for t, _, _ in texts([first.lines, second.lines])] == [
        "The first paragraph is long enough to wrap and it ends.",
        "Also complete.",
        "next page starts a paragraph with a lowercase letter.",
        "More.",
    ]


def test_a_full_line_continues_when_the_next_page_is_not_indented() -> None:
    first = Page().line("Short one.", indent=True, end=200).line("A paragraph", indent=True)
    first.line("fills the page to the very end.")
    second = (
        Page().line("It goes on here.", end=300).line("New one that", indent=True).line("wraps.", end=200)
    )
    assert texts([first.lines, second.lines]) == [
        ("Short one.", 1, 1),
        ("A paragraph fills the page to the very end. It goes on here.", 1, 2),
        ("New one that wraps.", 2, 2),
    ]


def test_a_word_broken_across_pages_is_joined() -> None:
    assert texts(plain("the rules of appli-", "cation are simple.")) == [
        ("the rules of application are simple.", 1, 2)
    ]


def test_footnotes_follow_the_joined_paragraph() -> None:
    first = Page().line("Main text that", indent=True).line("goes on and on and")
    first.line("1 Footnote one.", size=9, gap=20)
    second = Page().line("ends on the next page, where the text", indent=True).line("wraps.", end=300)
    second.line("Last.", indent=True, end=200)
    assert texts([first.lines, second.lines]) == [
        ("Main text that goes on and on and ends on the next page, where the text wraps.", 1, 2),
        ("1 Footnote one.", 1, 1),
        ("Last.", 2, 2),
    ]


def test_a_paragraph_over_three_pages() -> None:
    pages = plain("one two", "three four", "five six.")
    assert texts(pages) == [("one two three four five six.", 1, 3)]


def test_no_text_is_lost() -> None:
    words = [f"word{n}" for n in range(400)]
    pages: list[list[Line]] = []
    for page_index in range(8):
        page = Page()
        chunk = words[page_index * 50 : (page_index + 1) * 50]
        for line_index in range(0, 50, 7):
            line = " ".join(chunk[line_index : line_index + 7])
            page.line(
                line, indent=line_index == 0 and page_index % 3 == 0, end=RIGHT if line_index < 49 else 200
            )
        page.line(str(page_index + 1), end=300)
        pages.append(page.lines)
    joined = " ".join(p.text for p in document_paragraphs(pages))
    assert joined.split() == words


# --- layout mode (Docling blocks) ---------------------------------------------------------------------------


def test_merge_page_breaks_joins_a_paragraph_cut_by_a_page() -> None:
    blocks = [
        DocumentBlock(BlockKind.HEADING, "Rules", page=1, section_path=("Rules",), level=1),
        DocumentBlock(BlockKind.PARAGRAPH, "The rules of appli-", page=1, section_path=("Rules",)),
        DocumentBlock(BlockKind.PARAGRAPH, "cation are simple.", page=2, section_path=("Rules",)),
        DocumentBlock(BlockKind.PARAGRAPH, "Finished.", page=2, section_path=("Rules",)),
        DocumentBlock(BlockKind.PARAGRAPH, "Next page paragraph", page=3, section_path=("Rules",)),
        DocumentBlock(BlockKind.TABLE, "| a |", page=4, section_path=("Rules",)),
        DocumentBlock(BlockKind.PARAGRAPH, "Other section", page=4, section_path=("Other",)),
        DocumentBlock(BlockKind.PARAGRAPH, "continues not", page=5, section_path=("Other2",)),
    ]
    merged = merge_page_breaks(blocks)
    assert [(b.text, b.page, b.page_end) for b in merged] == [
        ("Rules", 1, None),
        ("The rules of application are simple.", 1, 2),
        ("Finished.", 2, None),
        ("Next page paragraph", 3, None),
        ("| a |", 4, None),
        ("Other section", 4, None),
        ("continues not", 5, None),
    ]


def test_page_end_round_trips_through_json() -> None:
    block = DocumentBlock(BlockKind.PARAGRAPH, "x", page=3, page_end=4)
    assert DocumentBlock.from_json(block.to_json()) == block
    assert "page_end" not in DocumentBlock(BlockKind.PARAGRAPH, "x", page=3).to_json()
