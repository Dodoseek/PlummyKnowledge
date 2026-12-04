"""DTOs for ``/api/v1/audit`` (API_CONTRACTS.md §2.16, §4 ``AuditEvent``)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from plummy.application.audit_events import AuditEventPage, LabeledAuditEvent
from plummy.application.ports import AuditLabels
from plummy.domain.audit import AuditEvent


class AuditActorResponse(BaseModel):
    """The acting user as the account is now: name and email are looked up when the log is read."""

    id: UUID
    display_name: str
    email: str


class AuditEventResponse(BaseModel):
    """As stored: events never hold secrets, tokens, passwords, plain-text emails or document content.
    ``actor`` and ``target_label`` are looked up when the log is read; ``null`` for a deleted account or
    object and for a target that is not named for this reader (API_CONTRACTS.md §2.16)."""

    id: UUID
    created_at: datetime
    actor_type: str
    actor_user_id: UUID | None
    action: str
    target_type: str | None
    target_id: UUID | None
    outcome: str
    correlation_id: str | None
    ip_address: str | None
    user_agent: str | None
    details: dict[str, object]
    actor: AuditActorResponse | None = None
    target_label: str | None = None

    @classmethod
    def build(cls, event: AuditEvent, labels: AuditLabels) -> AuditEventResponse:
        user = labels.users.get(event.actor_user_id) if event.actor_user_id is not None else None
        target = (
            labels.targets.get((event.target_type, event.target_id))
            if event.target_type is not None and event.target_id is not None
            else None
        )
        return cls(
            id=event.id,
            created_at=event.created_at,
            actor_type=event.actor_type,
            actor_user_id=event.actor_user_id,
            action=event.action,
            target_type=event.target_type,
            target_id=event.target_id,
            outcome=event.outcome,
            correlation_id=event.correlation_id,
            ip_address=event.ip_address,
            user_agent=event.user_agent,
            details=event.details,
            actor=(
                AuditActorResponse(id=event.actor_user_id, display_name=user.display_name, email=user.email)
                if user is not None and event.actor_user_id is not None
                else None
            ),
            target_label=target,
        )

    @classmethod
    def from_labeled(cls, labeled: LabeledAuditEvent) -> AuditEventResponse:
        return cls.build(labeled.event, labeled.labels)


class AuditEventListResponse(BaseModel):
    items: list[AuditEventResponse]
    next_cursor: str | None
    has_more: bool

    @classmethod
    def from_page(cls, result: AuditEventPage) -> AuditEventListResponse:
        page = result.page
        return cls(
            items=[AuditEventResponse.build(event, result.labels) for event in page.items],
            next_cursor=page.next_cursor,
            has_more=page.has_more,
        )
