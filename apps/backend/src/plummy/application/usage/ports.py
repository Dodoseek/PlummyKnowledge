"""Ports of the usage accounting (ADR-031): the price list and recalculation jobs in the unit of work, the
batch cost recalculation outside it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from plummy.application.pagination import Page, PageRequest
from plummy.domain.billing import BillingCost, BillingSettings
from plummy.domain.usage import ModelPrice, PriceMatch, RecalculationJob, RecalculationStatus


@dataclass(frozen=True, slots=True)
class UnpricedModel:
    """A model with events but without a price ("Data quality", ADR-031 §8)."""

    provider_type: str
    model_id: str
    events: int
    input_tokens: int
    output_tokens: int
    last_seen_at: datetime


class UsageRepository(Protocol):
    async def list_prices(self, *, include_closed: bool) -> list[ModelPrice]: ...

    async def get_price(self, price_id: UUID, *, for_update: bool = False) -> ModelPrice | None: ...

    async def open_price(
        self, provider_type: str, model_id: str, match: PriceMatch, min_prompt_tokens: int
    ) -> ModelPrice | None:
        """The price of this key that has no end yet, locked for the change."""
        ...

    async def add_price(self, price: ModelPrice) -> None: ...

    async def close_price(self, price_id: UUID, at: datetime) -> None: ...

    async def unpriced_models(self, since: datetime) -> list[UnpricedModel]: ...

    async def add_recalculation(self, job: RecalculationJob) -> bool:
        """``False`` when another job is queued or running (the partial unique index)."""
        ...

    async def get_recalculation(
        self, job_id: UUID, *, for_update: bool = False
    ) -> RecalculationJob | None: ...

    async def list_recalculations(
        self, page: PageRequest, status: RecalculationStatus | None
    ) -> Page[RecalculationJob]: ...

    async def save_recalculation(self, job: RecalculationJob) -> None: ...

    async def stale_recalculations(
        self, *, queued_before: datetime, running_before: datetime
    ) -> tuple[list[RecalculationJob], list[RecalculationJob]]:
        """Queued jobs created before ``queued_before`` and running jobs started before ``running_before``
        (the latter locked for update)."""
        ...

    async def get_billing(self, provider_id: UUID, *, for_update: bool = False) -> BillingSettings | None: ...

    async def list_billing(self) -> list[tuple[BillingSettings, str]]:
        """Billing settings of the providers that are not deleted, with the provider type."""
        ...

    async def save_billing(self, settings: BillingSettings) -> None:
        """Inserts or updates the settings of ``settings.provider_id``."""
        ...

    async def delete_billing(self, provider_id: UUID) -> None: ...

    async def delete_billing_costs(self, provider_id: UUID) -> None: ...

    async def replace_billing_costs(
        self,
        provider_id: UUID,
        day_from: date,
        day_to: date,
        costs: Sequence[BillingCost],
        *,
        fetched_at: datetime,
    ) -> None:
        """Deletes the lines of the days ``[day_from, day_to)`` and inserts ``costs`` instead."""
        ...

    async def billing_due(self, synced_before: datetime) -> list[UUID]:
        """Providers with billing on and a key, not synced since ``synced_before``."""
        ...


class UsageCosts(Protocol):
    """Batch work on events outside a request transaction (the ``maintenance`` worker)."""

    async def recalculate(
        self, since: datetime, until: datetime, *, after: UUID | None
    ) -> tuple[int, UUID | None]:
        """Prices one batch of events in ``[since, until)`` after the ID ``after``; returns the number
        updated and the last ID (``None`` when the period is done)."""
        ...

    async def rebuild_rollups(self, since: datetime, until: datetime) -> None: ...
