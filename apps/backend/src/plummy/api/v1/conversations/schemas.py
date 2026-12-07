"""DTOs for ``/api/v1/conversations`` (API_CONTRACTS.md §2.13, §3.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from plummy.application.chat.conversations import ConversationView
from plummy.application.pagination import Page
from plummy.domain.chat import (
    MAX_TITLE_LENGTH,
    Message,
    MessageCitation,
    MessageRole,
    MessageStatus,
    RunFinishReason,
    TitleSource,
)

PublicFinishReason = Literal["stop", "length", "user_cancelled"]
_FINISH_REASONS: Final[dict[RunFinishReason, PublicFinishReason]] = {
    RunFinishReason.STOP: "stop",
    RunFinishReason.LENGTH: "length",
    RunFinishReason.USER_CANCELLED: "user_cancelled",
}


class CreateConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assistant_id: UUID
    # The use case collapses whitespace and enforces the real 1-200 limit.
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH * 2)


class RenameConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH * 2)


class ConversationAssistant(BaseModel):
    id: UUID
    name: str | None
    #: Whether a new message can be sent now (ADR-005, evaluated on this request).
    available: bool


class ConversationResponse(BaseModel):
    id: UUID
    title: str
    #: ``auto`` (from the first question), ``generated`` (by the model) or ``user`` (renamed; ADR-037).
    title_source: TitleSource
    assistant: ConversationAssistant
    #: The model chosen in this conversation (ADR-038); null: the assistant's main model.
    model_config_id: UUID | None
    #: An answer is being written in it now, even with nobody reading it (ADR-039 §4).
    generating: bool
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime

    @classmethod
    def build(cls, view: ConversationView) -> ConversationResponse:
        c = view.conversation
        return cls(
            id=c.id,
            title=c.title,
            title_source=c.title_source,
            assistant=ConversationAssistant(
                id=c.assistant_id, name=view.assistant_name, available=view.assistant_available
            ),
            model_config_id=c.model_config_id,
            generating=view.generating,
            created_at=c.created_at,
            updated_at=c.updated_at,
            last_message_at=c.last_message_at,
        )


class ConversationListResponse(BaseModel):
    items: list[ConversationResponse]
    next_cursor: str | None
    has_more: bool

    @classmethod
    def from_page(cls, page: Page[ConversationView]) -> ConversationListResponse:
        return cls(
            items=[ConversationResponse.build(view) for view in page.items],
            next_cursor=page.next_cursor,
            has_more=page.has_more,
        )


class CitationResponse(BaseModel):
    """The ``citation`` SSE event shape (API_CONTRACTS.md §3.3), from the snapshot of the answer."""

    citation_id: str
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
    # Addresses written in the cited chunk: the client shows only these as clickable links (audit SEC-05).
    links: list[str] = Field(default_factory=list)

    @classmethod
    def build(cls, citation: MessageCitation) -> CitationResponse:
        return cls(
            citation_id=citation.citation_key,
            document_id=citation.document_id,
            document_version_id=citation.document_version_id,
            chunk_id=citation.chunk_id,
            filename=citation.filename,
            page=citation.page,
            section=citation.section,
            sheet=citation.sheet,
            row=citation.row,
            snippet=citation.snippet,
            viewer_route=citation.viewer_route,
            links=list(citation.links),
        )


class MessageResponse(BaseModel):
    id: UUID
    sequence: int
    role: MessageRole
    content: str
    status: MessageStatus
    error_code: str | None
    finish_reason: PublicFinishReason | None = Field(
        default=None,
        description=(
            "Why the answer ended, as in `message_complete`: `length` means it was cut at the assistant's "
            "answer token limit. `null` for a question, a running or a failed answer."
        ),
    )
    citations: list[CitationResponse]
    generation_run_id: UUID | None = Field(
        default=None,
        description=(
            "The run that wrote this answer; a `streaming` answer is followed again with "
            "`GET /chat/runs/{id}/stream` (ADR-039). `null` for a question."
        ),
    )
    created_at: datetime
    completed_at: datetime | None

    @classmethod
    def build(cls, message: Message) -> MessageResponse:
        return cls(
            id=message.id,
            sequence=message.sequence,
            role=message.role,
            content=message.content,
            status=message.status,
            error_code=message.error_code,
            # A failed answer tells its error_code instead.
            finish_reason=(
                _FINISH_REASONS.get(message.finish_reason) if message.finish_reason is not None else None
            ),
            citations=[CitationResponse.build(citation) for citation in message.citations],
            generation_run_id=message.generation_run_id,
            created_at=message.created_at,
            completed_at=message.completed_at,
        )


class MessageListResponse(BaseModel):
    items: list[MessageResponse]
    next_cursor: str | None
    has_more: bool

    @classmethod
    def from_page(cls, page: Page[Message]) -> MessageListResponse:
        return cls(
            items=[MessageResponse.build(message) for message in page.items],
            next_cursor=page.next_cursor,
            has_more=page.has_more,
        )
