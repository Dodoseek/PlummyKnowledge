"""Small PDFs written by hand for parser and API tests (no PDF library needed)."""

from __future__ import annotations


def pdf_bytes(pages: list[list[str]], *, encrypt: bool = False) -> bytes:
    """A minimal text PDF written by hand (one Helvetica line per entry)."""
    return _text_pdf(
        [
            ["BT", "/F1 14 Tf", "72 720 Td", "18 TL", *(f"({line}) Tj T*" for line in lines), "ET"]
            for lines in pages
        ]
    )


# A line of :func:`book_pdf_bytes`: text, left edge, font size (default 11) and extra space above it.
BookLine = tuple[str, float] | tuple[str, float, float] | tuple[str, float, float, float]


def book_pdf_bytes(pages: list[list[BookLine]]) -> bytes:
    """Lines placed one by one (``Tm``) with their own left edge and font size, 14 pt apart: indents,
    footnotes in a smaller font and gaps, as in a typeset book. Text in parentheses must be escaped."""
    streams = []
    for lines in pages:
        ops, y = ["BT"], 740.0
        for line in lines:
            text, x = line[0], line[1]
            size = line[2] if len(line) > 2 else 11.0
            y -= 14 + (line[3] if len(line) > 3 else 0)
            ops += [f"/F1 {size} Tf", f"1 0 0 1 {x} {y} Tm", f"({text}) Tj"]
        streams.append([*ops, "ET"])
    return _text_pdf(streams)


def _text_pdf(contents: list[list[str]]) -> bytes:
    pages = contents
    font_id = 3 + 2 * len(pages)
    objects: list[bytes] = []
    kids = []
    for index, ops in enumerate(pages):
        page_id, content_id = 3 + 2 * index, 4 + 2 * index
        kids.append(f"{page_id} 0 R")
        stream = "\n".join(ops).encode()
        objects.append(
            f"{page_id} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >> endobj\n".encode()
        )
        objects.append(
            f"{content_id} 0 obj << /Length {len(stream)} >> stream\n".encode()
            + stream
            + b"\nendstream endobj\n"
        )
    head = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        f"2 0 obj << /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >> endobj\n".encode(),
    ]
    tail = [f"{font_id} 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n".encode()]
    body, offsets = b"%PDF-1.4\n", []
    for obj in head + objects + tail:
        offsets.append(len(body))
        body += obj
    xref = len(body)
    body += f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode()
    body += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    body += f"trailer << /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return body


def scan_pdf_bytes(
    jpeg: bytes, width: int, height: int, *, pages: int = 1, text_pages: int = 0, watermark: str = ""
) -> bytes:
    """A scanned PDF: every page is the JPEG image only, without a text layer (ADR-035). The first
    ``text_pages`` pages carry a Helvetica text line instead, for PDFs that mix text and scans; ``watermark``
    adds a short text line to the scanned pages, as some scanner apps do."""
    count = text_pages + pages
    image_id, font_id = 3 + 2 * count, 4 + 2 * count
    objects: list[bytes] = []
    kids = []
    for index in range(count):
        page_id, content_id = 3 + 2 * index, 4 + 2 * index
        kids.append(f"{page_id} 0 R")
        if index < text_pages:
            stream = f"BT /F1 14 Tf 72 720 Td (Text page {index + 1} of the mixed document.) Tj ET".encode()
        else:
            stream = b"q 612 0 0 375 0 417 cm /Im1 Do Q"
            if watermark:
                stream += f" BT /F1 8 Tf 72 40 Td ({watermark}) Tj ET".encode()
        objects.append(
            f"{page_id} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /XObject << /Im1 {image_id} 0 R >> /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >> endobj\n".encode()
        )
        objects.append(
            f"{content_id} 0 obj << /Length {len(stream)} >> stream\n".encode()
            + stream
            + b"\nendstream endobj\n"
        )
    head = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        f"2 0 obj << /Type /Pages /Kids [{' '.join(kids)}] /Count {count} >> endobj\n".encode(),
    ]
    tail = [
        f"{image_id} 0 obj << /Type /XObject /Subtype /Image /Width {width} /Height {height} "
        f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg)} >> "
        "stream\n".encode()
        + jpeg
        + b"\nendstream endobj\n",
        f"{font_id} 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n".encode(),
    ]
    body, offsets = b"%PDF-1.4\n", []
    for obj in head + objects + tail:
        offsets.append(len(body))
        body += obj
    xref = len(body)
    body += f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode()
    body += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    body += f"trailer << /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return body
