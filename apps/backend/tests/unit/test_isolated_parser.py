"""IsolatedParser: the process boundary (timeout, rlimits, environment, output cap, error mapping).

The child here is a small script standing in for ``plummy.infrastructure.parsing.child``: the boundary is
the same for any program. The real child with Docling is covered by tests/ingestion.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from plummy.application.ingestion.parsing import (
    BlockKind,
    DocumentBlock,
    NormalizedDocument,
    ParseError,
    ParseLimits,
    ParserRegistry,
)
from plummy.domain.file_types import DocumentFormat
from plummy.infrastructure.parsing import child
from plummy.infrastructure.parsing.isolated import IsolatedParser, child_environment
from plummy.infrastructure.parsing.text import PlainTextParser

FORMATS = frozenset({DocumentFormat.PDF})
OK = {
    "ok": True,
    "document": NormalizedDocument((DocumentBlock(BlockKind.PARAGRAPH, "x", page=1),), 1).to_json(),
}


def fake_child(tmp_path: Path, body: str) -> str:
    """An executable that ignores ``-s -P -m module`` and runs ``body`` as Python."""
    script = tmp_path / "fake-python"
    script.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n{body}\n")
    script.chmod(0o700)
    return str(script)


async def run(tmp_path: Path, body: str, limits: ParseLimits | None = None) -> NormalizedDocument:
    parser = IsolatedParser(
        "fake/1", FORMATS, scratch_dir=tmp_path / "scratch", python=fake_child(tmp_path, body)
    )
    document = tmp_path / "stored-object"  # storage keys have no extension
    document.write_bytes(b"%PDF-1.4")
    return await parser.parse(document, DocumentFormat.PDF, limits or ParseLimits(timeout_seconds=20))


async def code_of(tmp_path: Path, body: str, limits: ParseLimits | None = None) -> str:
    with pytest.raises(ParseError) as error:
        await run(tmp_path, body, limits)
    return error.value.code


async def test_request_and_successful_reply(tmp_path: Path) -> None:
    body = f"""
request = json.loads(sys.stdin.read())
assert request["format"] == "pdf", request
source = request["path"]
assert source.endswith("/document.pdf") and os.path.islink(source), source
assert os.path.realpath(source).endswith("/stored-object"), source
assert open(source, "rb").read() == b"%PDF-1.4"
assert set(request) == {{
    "path", "format", "pdf_mode", "pdf_layout_max_pages", "ocr_max_pages",
    "max_pages", "max_sheets", "max_rows", "max_text_chars",
}}
assert (request["pdf_mode"], request["pdf_layout_max_pages"]) == ("auto", 100), request
assert request["ocr_max_pages"] == 50, request
sys.stdout.write({json.dumps(json.dumps(OK))})
"""
    document = await run(tmp_path, body)
    assert [(b.kind, b.text, b.page) for b in document.blocks] == [(BlockKind.PARAGRAPH, "x", 1)]
    assert list((tmp_path / "scratch").iterdir()) == []  # the per-call directory is removed
    assert document.page_count == 1


async def test_child_error_reply_is_passed_through(tmp_path: Path) -> None:
    body = 'print(json.dumps({"ok": False, "code": "page_limit_exceeded", "message": "Too many pages."}))'
    with pytest.raises(ParseError) as error:
        await run(tmp_path, body)
    assert (error.value.code, error.value.message) == ("page_limit_exceeded", "Too many pages.")


FALLBACK_CHILD = """
request = json.loads(sys.stdin.read())
with open(os.environ["RUNS_LOG"], "a") as log:
    log.write(request["pdf_mode"] + "\\n")
if request["pdf_mode"] == "auto":
    print(json.dumps({"ok": False, "code": os.environ["FIRST_CODE"], "message": "First run failed."}))
else:
    document = %s
    document["metadata"] = {"pdf_mode": "text", "parser": "pdfium-text/test"}
    print(json.dumps({"ok": True, "document": document}))
""".replace("%s", json.dumps(OK["document"]))


@pytest.mark.parametrize("code", ["parse_resource_limit", "parse_timeout"])
async def test_pdf_is_read_again_from_its_text_layer_after_a_resource_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    log = tmp_path / "runs.log"
    monkeypatch.setenv("RUNS_LOG", str(log))
    monkeypatch.setenv("FIRST_CODE", code)
    parser = IsolatedParser(
        "fake/1",
        FORMATS,
        scratch_dir=tmp_path / "scratch",
        python=fake_child(tmp_path, FALLBACK_CHILD),
        extra_env={"RUNS_LOG": str(log), "FIRST_CODE": code},
    )
    document_path = tmp_path / "stored-object"
    document_path.write_bytes(b"%PDF-1.4")
    document = await parser.parse(document_path, DocumentFormat.PDF, ParseLimits(timeout_seconds=20))
    assert log.read_text().split() == ["auto", "text"]
    assert document.metadata == {"pdf_mode": "text", "parser": "pdfium-text/test", "fallback": code}
    assert [block.text for block in document.blocks] == ["x"]
    assert list((tmp_path / "scratch").iterdir()) == []


@pytest.mark.parametrize("code", ["parse_failed", "encrypted_file", "page_limit_exceeded"])
async def test_other_failures_are_not_retried_in_text_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    log = tmp_path / "runs.log"
    parser = IsolatedParser(
        "fake/1",
        FORMATS,
        scratch_dir=tmp_path / "scratch",
        python=fake_child(tmp_path, FALLBACK_CHILD),
        extra_env={"RUNS_LOG": str(log), "FIRST_CODE": code},
    )
    document_path = tmp_path / "stored-object"
    document_path.write_bytes(b"%PDF-1.4")
    with pytest.raises(ParseError) as error:
        await parser.parse(document_path, DocumentFormat.PDF, ParseLimits(timeout_seconds=20))
    assert error.value.code == code
    assert log.read_text().split() == ["auto"]


async def test_a_failing_text_run_is_not_retried_again(tmp_path: Path) -> None:
    body = """
request = json.loads(sys.stdin.read())
with open(os.environ["RUNS_LOG"], "a") as log:
    log.write(request["pdf_mode"] + "\\n")
print(json.dumps({"ok": False, "code": "parse_timeout", "message": "Too slow."}))
"""
    log = tmp_path / "runs.log"
    parser = IsolatedParser(
        "fake/1",
        FORMATS,
        scratch_dir=tmp_path / "scratch",
        python=fake_child(tmp_path, body),
        extra_env={"RUNS_LOG": str(log)},
    )
    document_path = tmp_path / "stored-object"
    document_path.write_bytes(b"%PDF-1.4")
    with pytest.raises(ParseError) as error:
        await parser.parse(document_path, DocumentFormat.PDF, ParseLimits(timeout_seconds=20))
    assert error.value.code == "parse_timeout"
    assert log.read_text().split() == ["auto", "text"]


OCR_CHILD = """
request = json.loads(sys.stdin.read())
with open(os.environ["RUNS_LOG"], "a") as log:
    log.write(request["pdf_mode"] + "\\n")
code = os.environ.get(request["pdf_mode"].upper() + "_CODE")
if request["pdf_mode"] == "auto":
    print(json.dumps({"ok": False, "code": "needs_ocr", "message": "Some pages have no text layer."}))
elif code == "sleep":
    time.sleep(60)
elif code and code != "slow":
    print(json.dumps({"ok": False, "code": code, "message": "Run failed."}))
else:
    if code == "slow":
        time.sleep(2)
    assert request["ocr_max_pages"] == 7, request
    document = %s
    document["metadata"] = {"pdf_mode": request["pdf_mode"]}
    print(json.dumps({"ok": True, "document": document}))
""".replace("%s", json.dumps(OK["document"]))


async def run_ocr(tmp_path: Path, limits: ParseLimits, **codes: str) -> tuple[NormalizedDocument, list[str]]:
    log = tmp_path / "runs.log"
    env = {"RUNS_LOG": str(log)} | {f"{mode.upper()}_CODE": code for mode, code in codes.items()}
    parser = IsolatedParser(
        "fake/1",
        FORMATS,
        scratch_dir=tmp_path / "scratch",
        python=fake_child(tmp_path, OCR_CHILD),
        extra_env=env,
    )
    document_path = tmp_path / "stored-object"
    document_path.write_bytes(b"%PDF-1.4")
    try:
        return await parser.parse(document_path, DocumentFormat.PDF, limits), log.read_text().split()
    finally:
        assert list((tmp_path / "scratch").iterdir()) == []


OCR_LIMITS = ParseLimits(timeout_seconds=20, ocr_timeout_seconds=20, ocr_max_pages=7)


async def test_pdf_with_scanned_pages_is_parsed_again_with_ocr(tmp_path: Path) -> None:
    document, runs = await run_ocr(tmp_path, OCR_LIMITS)
    assert runs == ["auto", "ocr"]
    assert document.metadata == {"pdf_mode": "ocr"}
    assert [block.text for block in document.blocks] == ["x"]


async def test_ocr_run_has_its_own_timeout(tmp_path: Path) -> None:
    # The OCR run takes longer than the ordinary timeout but stays within the OCR one.
    limits = ParseLimits(timeout_seconds=1, ocr_timeout_seconds=20, ocr_max_pages=7)
    document, runs = await run_ocr(tmp_path, limits, ocr="slow")
    assert runs == ["auto", "ocr"]
    assert document.metadata == {"pdf_mode": "ocr"}


async def test_ocr_timeout_without_a_text_layer_is_an_ocr_error(tmp_path: Path) -> None:
    limits = ParseLimits(timeout_seconds=20, ocr_timeout_seconds=1, ocr_max_pages=7)
    with pytest.raises(ParseError) as error:
        await run_ocr(tmp_path, limits, ocr="sleep", text="no_text")
    assert error.value.code == "ocr_timeout"
    assert (tmp_path / "runs.log").read_text().split() == ["auto", "ocr", "text"]


async def test_ocr_resource_failure_keeps_the_text_layer_of_the_other_pages(tmp_path: Path) -> None:
    document, runs = await run_ocr(tmp_path, OCR_LIMITS, ocr="parse_resource_limit")
    assert runs == ["auto", "ocr", "text"]
    assert document.metadata == {"pdf_mode": "text", "fallback": "parse_resource_limit"}


async def test_ocr_timeout_keeps_the_text_layer_of_the_other_pages(tmp_path: Path) -> None:
    limits = ParseLimits(timeout_seconds=20, ocr_timeout_seconds=1, ocr_max_pages=7)
    document, runs = await run_ocr(tmp_path, limits, ocr="sleep")
    assert runs == ["auto", "ocr", "text"]
    assert document.metadata == {"pdf_mode": "text", "fallback": "ocr_timeout"}


@pytest.mark.parametrize("code", ["ocr_page_limit_exceeded", "parse_failed", "no_text"])
async def test_other_ocr_failures_are_final(tmp_path: Path, code: str) -> None:
    with pytest.raises(ParseError) as error:
        await run_ocr(tmp_path, OCR_LIMITS, ocr=code)
    assert error.value.code == code
    assert (tmp_path / "runs.log").read_text().split() == ["auto", "ocr"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Iпvоісе total", "Invoice total"),  # noqa: RUF001 - Cyrillic look-alikes in an English word
        ("Дoговор пoставки", "Договор поставки"),  # noqa: RUF001 - Latin "o" in Russian words
        ("ПOCTABKA", "ПОСТАВКА"),
        ("Invoice и договор", "Invoice и договор"),
        ("COM", "COM"),  # only look-alikes: nothing to decide, unchanged
        ("Ваш IP 10.0.0.1", "Ваш IP 10.0.0.1"),
        ("pа", "pа"),  # noqa: RUF001 - a tie everywhere (no unambiguous letter): unchanged
        ("pаз", "раз"),  # noqa: RUF001 - з decides
        ("Мoskva", "Moskva"),  # noqa: RUF001 - Latin majority
        ("ATTECTAT О СРЕДНЕМ", "АТТЕСТАТ О СРЕДНЕМ"),  # noqa: RUF001 - only look-alikes: the text decides
        ("OOO Ромашка", "ООО Ромашка"),  # noqa: RUF001
        ("port COM of the board", "port COM of the board"),  # Latin text: Latin look-alikes stay
        ("3АКОН о связи", "ЗАКОН о связи"),  # noqa: RUF001 - a "3" inside a Cyrillic word
        ("НОБРА3", "НОБРАЗ"),  # noqa: RUF001
        ("А3 и 1993 года", "А3 и 1993 года"),  # noqa: RUF001 - one letter or digits only: unchanged
        ("Ф3-44 закон", "Ф3-44 закон"),  # a single letter before the digit: unchanged
        ("В2В сделки", "В2В сделки"),  # noqa: RUF001 - other digits: letters only
    ],
)
def test_ocr_look_alike_letters_are_put_into_one_script(text: str, expected: str) -> None:
    assert child.fix_mixed_scripts(text) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("First line\nsecond line\n\nNew paragraph", ["First line second line", "New paragraph"]),
        ("appli-\ncation rules", ["application rules"]),
        ("appli\x02\ncation", ["application"]),
        ("appli\u00ad\ncation", ["application"]),
        ("\u043f\u0440\u0438-\n\u043d\u044f\u043b", ["\u043f\u0440\u0438\u043d\u044f\u043b"]),  # Cyrillic
        ("Rhine-\nWestphalia", ["Rhine- Westphalia"]),  # a capital letter: a real hyphen, not a break
        ("Text\n  12  \nmore", ["Text", "more"]),
        ("\u2014 7 \u2014\nChapter", ["Chapter"]),
        ("1812 overture", ["1812 overture"]),
        ("  \n\n \t ", []),
        ("a\x00b\x07c", ["abc"]),
        ("line\r\nnext", ["line next"]),
    ],
)
def test_text_layer_lines_become_paragraphs(raw: str, expected: list[str]) -> None:
    assert child._paragraphs(raw) == expected


async def test_timeout_kills_the_whole_process_group(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild-alive"
    body = f"""
if os.fork() == 0:
    time.sleep(3)
    open({str(marker)!r}, "w").close()
    os._exit(0)
time.sleep(60)
"""
    assert await code_of(tmp_path, body, ParseLimits(timeout_seconds=1)) == "parse_timeout"
    import asyncio

    await asyncio.sleep(3.5)
    assert not marker.exists()  # the grandchild was killed with its group


async def test_memory_limit(tmp_path: Path) -> None:
    body = "data = bytearray(512 * 1024 * 1024)\nprint(json.dumps({'ok': True, 'document': {}}))"
    code = await code_of(tmp_path, body, ParseLimits(timeout_seconds=20, memory_bytes=256 * 1024 * 1024))
    assert code in {"parse_failed", "parse_resource_limit"}  # MemoryError traceback or killed


async def test_killed_by_signal_is_a_resource_limit(tmp_path: Path) -> None:
    assert (
        await code_of(tmp_path, "import signal\nos.kill(os.getpid(), signal.SIGKILL)")
        == "parse_resource_limit"
    )


async def test_output_cap(tmp_path: Path) -> None:
    body = "sys.stdout.write('x' * 300_000)"
    limits = ParseLimits(timeout_seconds=20, max_output_bytes=100_000)
    assert await code_of(tmp_path, body, limits) == "text_limit_exceeded"


@pytest.mark.parametrize(
    "body",
    [
        "sys.exit(3)",
        "print('not json')",
        "print(json.dumps({'ok': True, 'document': {'version': 99}}))",
        "print(json.dumps({'ok': True}))",
        "print(json.dumps([1, 2]))",
        "raise SystemExit('crash with ' + 'document text on stderr')",
    ],
)
async def test_broken_replies_are_parse_failures(tmp_path: Path, body: str) -> None:
    assert await code_of(tmp_path, body) == "parse_failed"


async def test_child_sees_only_a_minimal_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@db/plummy")
    monkeypatch.setenv("SECRETS_KEYRING_FILE", "/var/lib/plummy/secrets/keyring.json")
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    body = f"""
import resource
env = dict(os.environ)
names = ("RLIMIT_AS", "RLIMIT_NOFILE", "RLIMIT_CORE")
limits = {{name: resource.getrlimit(getattr(resource, name))[0] for name in names}}
reply = json.loads({json.dumps(json.dumps(OK))})
reply["document"]["metadata"] = {{"env": json.dumps(env), "limits": json.dumps(limits), "cwd": os.getcwd(),
    "sid": str(os.getsid(0) == os.getpid())}}
sys.stdout.write(json.dumps(reply))
"""
    document = await run(tmp_path, body, ParseLimits(timeout_seconds=20, memory_bytes=2 * 1024**3))
    env = json.loads(document.metadata["env"])
    assert not {"DATABASE_URL", "SECRETS_KEYRING_FILE", "OPENAI_API_KEY", "REDIS_URL"} & set(env)
    assert env["HF_HUB_OFFLINE"] == "1"
    assert env["HOME"] == env["TMPDIR"] == str(tmp_path / "scratch")
    assert json.loads(document.metadata["limits"]) == {
        "RLIMIT_AS": 2 * 1024**3,
        "RLIMIT_NOFILE": 256,
        "RLIMIT_CORE": 0,
    }
    assert document.metadata["cwd"] == str(tmp_path / "scratch")
    assert document.metadata["sid"] == "True"
    assert (tmp_path / "scratch").stat().st_mode & 0o777 == 0o700


def test_child_environment_extra_values_win(tmp_path: Path) -> None:
    env = child_environment(tmp_path, {"OMP_NUM_THREADS": "1"})
    assert env["OMP_NUM_THREADS"] == "1"


async def test_unsupported_format_is_rejected_before_starting(tmp_path: Path) -> None:
    parser = IsolatedParser("fake/1", FORMATS, scratch_dir=tmp_path, python="/nonexistent")
    with pytest.raises(ParseError) as error:
        await parser.parse(tmp_path / "a.docx", DocumentFormat.DOCX, ParseLimits())
    assert error.value.code == "unsupported_media_type"


def test_registry_picks_the_first_parser_for_a_format(tmp_path: Path) -> None:
    text, office = (
        PlainTextParser(),
        IsolatedParser("o", FORMATS | {DocumentFormat.TXT}, scratch_dir=tmp_path),
    )
    registry = ParserRegistry([text, office])
    assert registry.for_format(DocumentFormat.TXT) is text
    assert registry.for_format(DocumentFormat.PDF) is office
    with pytest.raises(ParseError) as error:
        registry.for_format(DocumentFormat.XLSX)
    assert error.value.code == "unsupported_media_type"


# --- the child entry point without the parser stack ------------------------------------------------------


def child_reply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], raw: bytes
) -> dict[str, object]:
    class Stdin:
        buffer = __import__("io").BytesIO(raw)

    monkeypatch.setattr(sys, "stdin", Stdin)
    assert child.main() == 0
    reply: dict[str, object] = json.loads(capsys.readouterr().out)
    return reply


def test_child_rejects_oversized_and_malformed_requests(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert child_reply(monkeypatch, capsys, b"{" * (child.MAX_REQUEST_BYTES + 1))["code"] == "parse_failed"
    assert child_reply(monkeypatch, capsys, b"not json")["code"] == "parse_failed"
    request = {
        "path": "/x",
        "format": "txt",
        "max_pages": 1,
        "max_sheets": 1,
        "max_rows": 1,
        "max_text_chars": 1,
    }
    assert child_reply(monkeypatch, capsys, json.dumps(request).encode())["code"] == "unsupported_media_type"


def test_normalized_document_round_trip_and_version() -> None:
    block = DocumentBlock(BlockKind.ROW, "a: 1", section_path=("Sheet",), sheet="Sheet", row=2)
    document = NormalizedDocument((block,), page_count=None, metadata={"sheets": "1"})
    data = document.to_json()
    assert data["blocks"] == [
        {"kind": "row", "text": "a: 1", "sheet": "Sheet", "row": 2, "section_path": ["Sheet"]}
    ]
    assert NormalizedDocument.from_json(data) == document
    assert document.text_length == 4
    with pytest.raises(ValueError, match="version"):
        NormalizedDocument.from_json({**data, "version": 2})
