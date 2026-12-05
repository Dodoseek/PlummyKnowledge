"""Recording usage without ever breaking the call it describes (ADR-031 §2)."""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol
from uuid import UUID

from plummy.application.ai.ports import ProviderError
from plummy.application.usage.model import UsageEvent
from plummy.domain.usage import UsageStatus

logger = logging.getLogger(__name__)


class UsageRecorder(Protocol):
    async def record(self, event: UsageEvent) -> UUID | None:
        """Stores the event in its own transaction; ``None`` when an equal idempotency key exists."""
        ...


class NullUsageRecorder:
    """For use cases built without accounting (unit tests, tools)."""

    async def record(self, event: UsageEvent) -> UUID | None:
        return None


async def record_usage(recorder: UsageRecorder, event: UsageEvent) -> UUID | None:
    """Records the event; a failure is logged with the operation and the error class only and swallowed, so
    an answer or an indexing job never fails because accounting did."""
    try:
        return await recorder.record(event)
    except Exception as exc:
        logger.warning(
            "usage event not recorded",
            extra={"operation": event.operation.value, "error_type": type(exc).__name__},
        )
        return None


def status_of(error: BaseException | None) -> tuple[UsageStatus, str | None]:
    """Status and error code of a finished provider call."""
    if error is None:
        return UsageStatus.SUCCEEDED, None
    if isinstance(error, asyncio.CancelledError):  # the caller went away: the provider may still charge
        return UsageStatus.CANCELLED, None
    if isinstance(error, ProviderError):
        if error.code.value == "provider_cancelled":
            return UsageStatus.CANCELLED, None
        return UsageStatus.FAILED, error.code.value
    return UsageStatus.FAILED, "internal_error"
