"""Usage events: one per provider call, with the provider's own counters and the IDs it served (ADR-031 §2).

No text of requests, answers, documents or prompts is ever part of an event.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from plummy.application.ai.ports import UsageReport
from plummy.domain.ai import ProviderType
from plummy.domain.usage import UsageOperation, UsageStatus

MAX_ERROR_CODE_LENGTH = 64


@dataclass(frozen=True, slots=True)
class UsageAttribution:
    """Whom and what the call served; every field may be unknown."""

    user_id: UUID | None = None
    assistant_id: UUID | None = None
    conversation_id: UUID | None = None
    knowledge_base_id: UUID | None = None
    document_id: UUID | None = None
    job_id: UUID | None = None
    model_config_id: UUID | None = None
    embedding_profile_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class UsageEvent:
    operation: UsageOperation
    status: UsageStatus
    provider_id: UUID | None
    provider_type: ProviderType
    model_id: str
    usage: UsageReport = field(default_factory=UsageReport)
    attribution: UsageAttribution = field(default_factory=UsageAttribution)
    error_code: str | None = None  # a typed code (``provider_timeout``...), never provider text
    # Repeating the same record (a retried write, a redelivered task) must not count the call twice.
    idempotency_key: str | None = None
    occurred_at: datetime | None = None  # ``None``: the recorder's clock
