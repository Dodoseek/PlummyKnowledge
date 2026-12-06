"""AI usage accounting (ADR-031): what kind of provider call an event is and how it ended."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final
from uuid import UUID


class UsageOperation(StrEnum):
    CHAT_ANSWER = "chat_answer"
    QUERY_EMBEDDING = "query_embedding"  # the chat's retrieval and knowledge base search
    DOCUMENT_EMBEDDING = "document_embedding"  # indexing, one event per embedding batch
    EMBEDDING_PROFILE_TEST = "embedding_profile_test"
    EVALUATION = "evaluation"  # ``eval run`` (CLI)
    CONVERSATION_TITLE = "conversation_title"  # the title after the first answer (ADR-037)


class UsageStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PriceMatch(StrEnum):
    EXACT = "exact"
    PREFIX = "prefix"  # every model whose ID starts with ``model_id``
    ANY = "any"  # every model of the provider type (local models: price 0)


class PriceSource(StrEnum):
    BUILTIN = "builtin"
    ADMIN = "admin"


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """USD per one million tokens (ADR-031 §3). A missing part price falls back to ``input_per_mtok``."""

    id: UUID
    provider_type: str
    model_id: str
    match: PriceMatch
    min_prompt_tokens: int
    input_per_mtok: Decimal
    cached_input_per_mtok: Decimal | None
    cache_write_per_mtok: Decimal | None
    output_per_mtok: Decimal | None
    effective_from: datetime
    effective_to: datetime | None
    source: PriceSource
    updated_by: UUID | None = None
    currency: str = "USD"


MILLION: Final = Decimal(1_000_000)


def cost_of(
    price: ModelPrice,
    *,
    input_tokens: int | None,
    cached_input_tokens: int | None,
    cache_write_tokens: int | None,
    output_tokens: int | None,
) -> Decimal:
    """ADR-031 §4: ``input_tokens`` holds every input token, cached ones included, so they are taken out."""
    cached, written = cached_input_tokens or 0, cache_write_tokens or 0
    uncached = max((input_tokens or 0) - cached - written, 0)
    base = price.input_per_mtok
    total = (
        uncached * base
        + cached * (price.cached_input_per_mtok if price.cached_input_per_mtok is not None else base)
        + written * (price.cache_write_per_mtok if price.cache_write_per_mtok is not None else base)
        + (output_tokens or 0) * (price.output_per_mtok if price.output_per_mtok is not None else base)
    )
    return total / MILLION


class RecalculationStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RecalculationJob:
    """Recalculates the estimated cost of the events of a period and rebuilds their sums (ADR-031 §4)."""

    id: UUID
    status: RecalculationStatus
    period_from: date
    period_to: date  # inclusive
    requested_by: UUID | None
    events_updated: int
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
