"""Spending limits and in-app notifications (ADR-031 §9).

A limit is a monthly amount (calendar month, UTC) for the installation, a provider, an assistant or a user,
compared with the estimated cost in real time. A soft limit only notifies at its thresholds; a hard one also
refuses new provider calls once the month's spending reaches the amount.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final
from uuid import UUID

DEFAULT_THRESHOLDS: Final = (50, 80, 100)
MAX_THRESHOLDS: Final = 10
MAX_LIMIT_AMOUNT: Final = Decimal(10) ** 12
LIMIT_CURRENCY: Final = "USD"
NOTIFICATION_RETENTION: Final = timedelta(days=90)

type NotificationParam = str | int | bool | None


class LimitScope(StrEnum):
    INSTANCE = "instance"
    PROVIDER = "provider"
    ASSISTANT = "assistant"
    USER = "user"


class NotificationKind(StrEnum):
    USAGE_LIMIT_THRESHOLD = "usage_limit_threshold"
    USAGE_LIMIT_REACHED = "usage_limit_reached"
    BILLING_SYNC_FAILED = "billing_sync_failed"


@dataclass(slots=True)
class UsageLimit:
    id: UUID
    scope: LimitScope
    scope_id: UUID | None  # None for the installation
    amount: Decimal
    hard: bool
    thresholds: tuple[int, ...]
    notify_email: bool
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None
    updated_by: UUID | None = None
    currency: str = LIMIT_CURRENCY


@dataclass(slots=True)
class Notification:
    """``params`` holds identifiers, percentages and amounts only: never request text or names."""

    id: UUID
    user_id: UUID
    kind: NotificationKind
    created_at: datetime
    params: dict[str, NotificationParam] = field(default_factory=dict)
    read_at: datetime | None = None


def month_of(now: datetime) -> date:
    """The first day of the calendar month (UTC) of ``now``."""
    return now.astimezone(UTC).date().replace(day=1)


def month_start(now: datetime) -> datetime:
    first = month_of(now)
    return datetime(first.year, first.month, 1, tzinfo=UTC)


def next_month_start(now: datetime) -> datetime:
    """When the month's spending starts again from zero (UTC)."""
    first = month_of(now)
    return datetime(first.year + first.month // 12, first.month % 12 + 1, 1, tzinfo=UTC)


def used_percent(spent: Decimal, amount: Decimal) -> int:
    """Whole percent, rounded down: a threshold of 80 fires at 80.0 %, not at 79.6 %."""
    if amount <= 0:
        return 0
    return int(spent * 100 // amount)
