"""Reading the audit log (API_CONTRACTS.md §2.16): ``audit.read`` only, and read only.

The log is append-only (ADR-024): there is no use case to change or delete an event; retention is a
maintenance command under the schema owner role. Events never hold secrets, tokens, passwords, plain-text
emails or document content (:class:`~plummy.domain.audit.AuditEntry`), so they are returned as stored.

For people to read the log, the actor and the target are named when the log is read (:class:`AuditLabels`):
the actor's name and email (the point of an audit log is who did it), and the current name of the target when
it is an account or a piece of configuration. Knowledge bases and assistants are named only for a reader who
manages them; documents, data sources, conversations and jobs never are: their names can reveal content the
reader has no access to (ADR-005).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final
from uuid import UUID

from plummy.application.errors import InvalidQueryParameterError, NotFoundError
from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import AuditLabels, AuditQuery, UnitOfWork, UnitOfWorkFactory
from plummy.application.security import SecurityContext
from plummy.domain.audit import AuditEvent
from plummy.domain.identity import Permission

EVENT_NOT_FOUND: Final = "Audit event not found."

# Target types named for every reader of the log, and those named only with a permission.
NAMED_TARGETS: Final[dict[str, Permission | None]] = {
    "user": None,
    "session": None,  # the session's owner
    "group": None,
    "ai_provider": None,
    "model_config": None,
    "embedding_profile": None,
    "knowledge_base": Permission.KNOWLEDGE_BASES_MANAGE,
    "assistant": Permission.ASSISTANTS_MANAGE,
}


def named_target_types(context: SecurityContext) -> frozenset[str]:
    return frozenset(
        kind
        for kind, permission in NAMED_TARGETS.items()
        if permission is None or context.has_permission(permission)
    )


@dataclass(frozen=True, slots=True)
class AuditEventPage:
    page: Page[AuditEvent]
    labels: AuditLabels


@dataclass(frozen=True, slots=True)
class LabeledAuditEvent:
    event: AuditEvent
    labels: AuditLabels


async def _labels(uow: UnitOfWork, context: SecurityContext, events: list[AuditEvent]) -> AuditLabels:
    return await uow.audit.labels(events, named_target_types(context))


class ListAuditEvents:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, query: AuditQuery, page: PageRequest) -> AuditEventPage:
        context.require(Permission.AUDIT_READ)
        if (
            query.created_from is not None
            and query.created_to is not None
            and query.created_from >= query.created_to
        ):
            raise InvalidQueryParameterError("to", "invalid_range", "'to' must be later than 'from'.")
        if query.actor is not None and not query.actor.strip():
            query = replace(query, actor=None)
        async with self._uow() as uow:
            events = await uow.audit.page(query, page)
            return AuditEventPage(events, await _labels(uow, context, list(events.items)))


class GetAuditEvent:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, event_id: UUID) -> LabeledAuditEvent:
        context.require(Permission.AUDIT_READ)
        async with self._uow() as uow:
            event = await uow.audit.get(event_id)
            if event is None:
                raise NotFoundError(EVENT_NOT_FOUND)
            return LabeledAuditEvent(event, await _labels(uow, context, [event]))
