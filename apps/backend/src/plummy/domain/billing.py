"""Amounts charged by the AI provider, read from its billing API with an admin key (ADR-031 §6).

The billing API reports what the provider's whole organization (or the chosen project or workspace) was
charged, by day, model and token type. It is the "billed" layer of the money; the price list gives the
"estimate" layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final
from uuid import UUID

from plummy.domain.ai import ProviderType

BILLING_SUPPORTED: Final = frozenset({ProviderType.OPENAI, ProviderType.ANTHROPIC})
"""Ollama and OpenAI-compatible servers have no billing API (``billing_not_supported``)."""

SYNC_WINDOW_DAYS: Final = {ProviderType.OPENAI: 3, ProviderType.ANTHROPIC: 8}
"""Days re-read on every sync: providers revise recent days (Anthropic up to a week)."""

MAX_SCOPE_FILTER_LENGTH: Final = 200
FAILURES_TO_NOTIFY: Final = 3
"""Consecutive failed syncs after which the administrators are notified (ADR-031 §9)."""


class BillingStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


class BillingErrorCode(StrEnum):
    KEY_INVALID = "billing_key_invalid"
    FORBIDDEN = "billing_forbidden"
    RATE_LIMITED = "billing_rate_limited"
    UNAVAILABLE = "billing_unavailable"
    EGRESS_DENIED = "egress_denied"
    NOT_SUPPORTED = "billing_not_supported"
    INVALID_RESPONSE = "billing_invalid_response"
    SECRET_UNAVAILABLE = "secret_unavailable"  # noqa: S105 - an error code, not a secret


@dataclass(slots=True)
class BillingSettings:
    """One per provider. The admin key lives in ``secret_references``; only its hint leaves the server."""

    provider_id: UUID
    secret_id: UUID | None
    secret_hint: str | None
    scope_filter: str | None
    enabled: bool
    created_at: datetime
    updated_at: datetime
    last_sync_at: datetime | None = None
    last_sync_status: BillingStatus | None = None
    last_error_code: str | None = None
    consecutive_failures: int = 0
    data_complete_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class BillingCost:
    """One normalized line of the billing report. ``scope`` is the project or workspace ("" when the
    provider did not say); ``model_id``/``token_type`` are ``None`` when the line is not about tokens."""

    day: date
    line_item: str
    amount: Decimal
    model_id: str | None = None
    token_type: str | None = None
    scope: str = ""
    currency: str = "USD"


def billing_scope(provider_type: ProviderType, scope_filter: str | None) -> str:
    """How the statistics label the provider's billed amounts (ADR-031 §6)."""
    if not scope_filter:
        return "organization"
    kind = "workspace" if provider_type is ProviderType.ANTHROPIC else "project"
    return f"{kind}:{scope_filter}"
