"""Conversations and messages (DATABASE_SCHEMA.md §6, ADR-019).

A conversation is private to the user who started it. Who may continue it follows from the access to its
assistant on every message (ADR-005); the history itself stays readable by its owner.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

MAX_TITLE_LENGTH: Final = 200
MAX_QUESTION_LENGTH: Final = 4000
TITLE_FROM_QUESTION_LENGTH: Final = 80
DEFAULT_TITLE: Final = "New conversation"


class TitleSource(StrEnum):
    """Where the title of a conversation came from (ADR-037 §3)."""

    AUTO = "auto"  # the start of the first question, or the default title
    GENERATED = "generated"  # suggested by the model after the first answer
    USER = "user"  # set by its owner: never replaced


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(StrEnum):
    COMPLETED = "completed"
    STREAMING = "streaming"
    STOPPED = "stopped"
    FAILED = "failed"


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    STOPPED = "stopped"
    FAILED = "failed"


class RunFinishReason(StrEnum):
    STOP = "stop"
    LENGTH = "length"
    USER_CANCELLED = "user_cancelled"
    ERROR = "error"


@dataclass(slots=True)
class Conversation:
    id: UUID
    user_id: UUID
    assistant_id: UUID
    title: str
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime
    deleted_at: datetime | None = None
    title_source: TitleSource = TitleSource.AUTO
    model_config_id: UUID | None = None  # chosen in the chat (ADR-038); None: the assistant's main model


@dataclass(frozen=True, slots=True)
class MessageCitation:
    """A validated citation as it was when the answer was written. Opening it checks access again."""

    citation_key: str
    ordinal: int
    document_id: UUID
    document_version_id: UUID
    chunk_id: UUID
    filename: str
    page: int | None
    section: str | None
    sheet: str | None
    row: int | None
    snippet: str
    viewer_route: str
    # http(s) addresses that appear verbatim in the cited chunk (audit SEC-05); none before revision 0028.
    links: tuple[str, ...] = ()


@dataclass(slots=True)
class Message:
    id: UUID
    conversation_id: UUID
    sequence: int
    role: MessageRole
    content: str
    status: MessageStatus
    client_message_id: UUID | None
    created_at: datetime
    completed_at: datetime | None = None
    error_code: str | None = None
    citations: tuple[MessageCitation, ...] = field(default=())
    finish_reason: RunFinishReason | None = None
    """Why the generation of this answer ended (from its run); ``None`` for a question or a running answer."""
    generation_run_id: UUID | None = None
    """The run that wrote this answer (ADR-039 §2: a ``streaming`` answer is followed by it)."""


@dataclass(slots=True)
class GenerationRun:
    """One answer being generated (DATABASE_SCHEMA.md §6.4). Only IDs, counters and timings: never the prompt,
    the retrieved text or the answer."""

    id: UUID
    conversation_id: UUID
    message_id: UUID
    assistant_id: UUID
    model_config_id: UUID | None
    embedding_config_id: UUID | None
    status: RunStatus
    started_at: datetime
    finish_reason: RunFinishReason | None = None
    retrieved_chunk_ids: tuple[UUID, ...] = ()
    rejected_citation_count: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    retrieval_ms: int | None = None
    time_to_first_token_ms: int | None = None
    total_ms: int | None = None
    error_code: str | None = None
    finished_at: datetime | None = None
    usage_event_id: UUID | None = None  # the provider call in the usage accounting (ADR-031 §2)


class InvalidChatInputError(ValueError):
    def __init__(self, field: str, code: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.code = code


def _printable(text: str, *, newlines: bool) -> bool:
    allowed = "\n\t" if newlines else ""
    return all(c.isprintable() or c in allowed for c in text)


def normalize_title(value: str) -> str:
    """Whitespace collapsed; 1-200 printable characters."""
    title = " ".join(value.split())
    if not 1 <= len(title) <= MAX_TITLE_LENGTH or not _printable(title, newlines=False):
        raise InvalidChatInputError(
            "title", "invalid_title", f"The title must be 1-{MAX_TITLE_LENGTH} printable characters."
        )
    return title


def normalize_question(value: str) -> str:
    """Kept as written except surrounding whitespace; newlines and tabs allowed, other controls refused."""
    question = value.strip()
    if not 1 <= len(question) <= MAX_QUESTION_LENGTH or not _printable(question, newlines=True):
        raise InvalidChatInputError(
            "content",
            "invalid_content",
            f"The message must be 1-{MAX_QUESTION_LENGTH} printable characters.",
        )
    return question


def _without_quote(question: str) -> str:
    """A question without the block quote the chat puts above it (``> …`` lines, an empty line), if any."""
    lines = question.split("\n")
    end = 0
    while end < len(lines) and lines[end].startswith(">"):
        end += 1
    rest = "\n".join(lines[end:])
    if end == 0 or end == len(lines) or lines[end] != "" or not rest.strip():
        return question
    return rest


def title_from_question(question: str) -> str:
    """The start of the first question, on one line; a quote above it (API_CONTRACTS.md §3.1) is left out."""
    text = " ".join(_without_quote(question).split())
    if len(text) <= TITLE_FROM_QUESTION_LENGTH:
        return text or DEFAULT_TITLE
    return text[: TITLE_FROM_QUESTION_LENGTH - 1].rstrip() + "…"


_TITLE_PREFIX = re.compile(
    r"^(?:title|заголовок|название)\s*[:\uff1a-]\s*",
    re.IGNORECASE,
)
# Quotes of any kind (straight, guillemets, low-9 and curly), Markdown marks and blanks.
_TITLE_EDGES = "\"'`\u00ab\u00bb\u201e\u201c\u201d\u2018\u2019*#_ \t"


def sanitize_generated_title(text: str) -> str | None:
    """A title the model suggested, made safe to show (ADR-037 §2): its first non-empty line without
    quotes, Markdown marks, a ``Title:`` prefix and citation IDs; printable, at most
    :data:`TITLE_FROM_QUESTION_LENGTH` characters. ``None`` when nothing usable is left."""
    line = next((line for line in text.splitlines() if line.strip(" \t*#`\"'")), "")
    line = _CITATION_MARKER.sub("", line)
    line = line.lstrip("#*>-• \t")
    line = _TITLE_PREFIX.sub("", line.strip(_TITLE_EDGES))
    title = "".join(c for c in " ".join(line.split()) if c.isprintable())
    title = title.strip(_TITLE_EDGES).rstrip(".。!:;,").strip(_TITLE_EDGES)
    if not title:
        return None
    if len(title) > TITLE_FROM_QUESTION_LENGTH:
        title = title[: TITLE_FROM_QUESTION_LENGTH - 1].rstrip() + "…"
    return title


_CITATION_MARKER = re.compile(r"[ \t]?\[c\d{1,4}\]")


def strip_citation_markers(text: str) -> str:
    """An earlier answer as history: its citation IDs belonged to that generation only (API_CONTRACTS.md
    §3.4)."""
    return _CITATION_MARKER.sub("", text).strip()


def viewer_route(document_id: UUID, version_id: UUID, chunk_id: UUID) -> str:
    return f"/viewer/documents/{document_id}/versions/{version_id}?chunk={chunk_id}"
