"""The price list and cost recalculation (ADR-031 §4, §5, §7).

Reading the list needs ``usage.read``; changing it and recalculating need ``providers.manage``. A change never
rewrites history: it closes the current row at the new start and adds a row, so every event keeps the price
that was valid when it happened. Amounts and token counts never go into the audit log.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Final
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.errors import (
    InvalidInputError,
    NotFoundError,
    PriceClosedError,
    PriceConflictError,
    UsageRecalculationRunningError,
)
from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import Clock, JobQueue, JobQueueUnavailableError, UnitOfWorkFactory
from plummy.application.security import ClientInfo, SecurityContext
from plummy.application.usage.ports import UnpricedModel, UsageCosts
from plummy.core.ids import new_id
from plummy.domain.ai import ProviderType
from plummy.domain.audit import AuditAction
from plummy.domain.identity import Permission
from plummy.domain.usage import (
    ModelPrice,
    PriceMatch,
    PriceSource,
    RecalculationJob,
    RecalculationStatus,
)

logger = logging.getLogger(__name__)

PRICE_NOT_FOUND: Final = "Price not found."
JOB_NOT_FOUND: Final = "Job not found."
MAX_PERIOD_DAYS: Final = 400
MAX_PRICE: Final = Decimal("1000000")  # per million tokens: far above any real price
UNPRICED_WINDOW: Final = timedelta(days=90)
SIX_PLACES: Final = Decimal("0.000001")


@dataclass(frozen=True, slots=True)
class PriceList:
    prices: list[ModelPrice]
    unpriced: list[UnpricedModel]


@dataclass(frozen=True, slots=True)
class PriceParts:
    input_per_mtok: Decimal
    cached_input_per_mtok: Decimal | None = None
    cache_write_per_mtok: Decimal | None = None
    output_per_mtok: Decimal | None = None


@dataclass(frozen=True, slots=True)
class NewPrice:
    provider_type: ProviderType
    model_id: str
    match: PriceMatch
    min_prompt_tokens: int
    parts: PriceParts
    effective_from: datetime | None = None  # ``None``: now


def _invalid(field: str, code: str, message: str) -> InvalidInputError:
    return InvalidInputError(field, code, message)


def _check_parts(parts: PriceParts) -> None:
    for name in ("input_per_mtok", "cached_input_per_mtok", "cache_write_per_mtok", "output_per_mtok"):
        value: Decimal | None = getattr(parts, name)
        if value is None:
            continue
        if not value.is_finite() or value < 0 or value > MAX_PRICE:
            raise _invalid(name, "invalid_price", f"{name} must be between 0 and {MAX_PRICE}.")
        if value != value.quantize(SIX_PLACES):
            raise _invalid(name, "invalid_price", f"{name} has at most 6 decimal places.")


def _normalized(parts: PriceParts) -> PriceParts:
    """Six decimal places, as stored (``numeric(12,6)``), so the answer shows what the list holds."""

    def six(value: Decimal | None) -> Decimal | None:
        return None if value is None else value.quantize(SIX_PLACES)

    return PriceParts(
        input_per_mtok=parts.input_per_mtok.quantize(SIX_PLACES),
        cached_input_per_mtok=six(parts.cached_input_per_mtok),
        cache_write_per_mtok=six(parts.cache_write_per_mtok),
        output_per_mtok=six(parts.output_per_mtok),
    )


def _start(requested: datetime | None, now: datetime) -> datetime:
    if requested is None:
        return now
    if requested.tzinfo is None:
        raise _invalid("effective_from", "invalid_datetime", "effective_from needs a time zone.")
    return requested.astimezone(UTC)


class ListPrices:
    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(self, context: SecurityContext, *, include_closed: bool = False) -> PriceList:
        context.require(Permission.USAGE_READ)
        async with self._uow() as uow:
            prices = await uow.usage.list_prices(include_closed=include_closed)
            unpriced = await uow.usage.unpriced_models(self._clock.now() - UNPRICED_WINDOW)
        return PriceList(prices, unpriced)


class CreatePrice:
    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(self, context: SecurityContext, client: ClientInfo, command: NewPrice) -> ModelPrice:
        context.require(Permission.PROVIDERS_MANAGE)
        _check_parts(command.parts)
        parts = _normalized(command.parts)
        model_id = command.model_id.strip()
        if command.match is PriceMatch.ANY:
            if model_id:
                raise _invalid("model_id", "not_allowed", "model_id must be empty when match is 'any'.")
        elif not model_id or len(model_id) > 200:
            raise _invalid("model_id", "invalid_length", "model_id must be 1 to 200 characters.")
        if not 0 <= command.min_prompt_tokens <= 10_000_000:
            raise _invalid("min_prompt_tokens", "out_of_range", "min_prompt_tokens must be 0 to 10000000.")
        start = _start(command.effective_from, self._clock.now())
        price = ModelPrice(
            id=new_id(),
            provider_type=command.provider_type.value,
            model_id=model_id,
            match=command.match,
            min_prompt_tokens=command.min_prompt_tokens,
            input_per_mtok=parts.input_per_mtok,
            cached_input_per_mtok=parts.cached_input_per_mtok,
            cache_write_per_mtok=parts.cache_write_per_mtok,
            output_per_mtok=parts.output_per_mtok,
            effective_from=start,
            effective_to=None,
            source=PriceSource.ADMIN,
            updated_by=context.user_id,
        )
        async with self._uow() as uow:
            current = await uow.usage.open_price(
                price.provider_type, model_id, command.match, price.min_prompt_tokens
            )
            if current is not None:
                if current.effective_from >= start:
                    raise PriceConflictError("A price of this model starts at or after effective_from.")
                await uow.usage.close_price(current.id, start)
            await uow.usage.add_price(price)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USAGE_PRICE_CREATED,
                    target_type="model_price",
                    target_id=price.id,
                    details={"provider_type": price.provider_type, "model_id": model_id or "*"},
                )
            )
            await uow.commit()
        return price


class UpdatePrice:
    """A new row from ``effective_from`` (now by default) with the changed parts; the old one ends there."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(
        self,
        context: SecurityContext,
        client: ClientInfo,
        price_id: UUID,
        parts: PriceParts,
        effective_from: datetime | None = None,
    ) -> ModelPrice:
        context.require(Permission.PROVIDERS_MANAGE)
        _check_parts(parts)
        parts = _normalized(parts)
        start = _start(effective_from, self._clock.now())
        async with self._uow() as uow:
            current = await uow.usage.get_price(price_id, for_update=True)
            if current is None:
                raise NotFoundError(PRICE_NOT_FOUND)
            if current.effective_to is not None:
                raise PriceClosedError("This price has ended; change the current one.")
            if current.effective_from >= start:
                raise PriceConflictError("effective_from must be later than the start of the current price.")
            updated = replace(
                current,
                id=new_id(),
                input_per_mtok=parts.input_per_mtok,
                cached_input_per_mtok=parts.cached_input_per_mtok,
                cache_write_per_mtok=parts.cache_write_per_mtok,
                output_per_mtok=parts.output_per_mtok,
                effective_from=start,
                source=PriceSource.ADMIN,
                updated_by=context.user_id,
            )
            await uow.usage.close_price(current.id, start)
            await uow.usage.add_price(updated)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USAGE_PRICE_UPDATED,
                    target_type="model_price",
                    target_id=updated.id,
                    details={"replaces": str(current.id), "model_id": current.model_id or "*"},
                )
            )
            await uow.commit()
        return updated


def period_bounds(period_from: date, period_to: date) -> tuple[datetime, datetime]:
    """``[from 00:00 UTC, the day after to 00:00 UTC)``."""
    return (
        datetime.combine(period_from, time(), tzinfo=UTC),
        datetime.combine(period_to + timedelta(days=1), time(), tzinfo=UTC),
    )


def check_period(period_from: date, period_to: date, today: date, *, max_days: int = MAX_PERIOD_DAYS) -> None:
    if period_to < period_from:
        raise _invalid("to", "invalid_range", "'to' must not be earlier than 'from'.")
    if (period_to - period_from).days + 1 > max_days:
        raise _invalid("from", "period_too_long", f"The period is at most {max_days} days.")
    if period_from > today:
        raise _invalid("from", "in_future", "'from' must not be in the future.")


class RequestRecalculation:
    def __init__(self, uow: UnitOfWorkFactory, jobs: JobQueue, clock: Clock) -> None:
        self._uow, self._jobs, self._clock = uow, jobs, clock

    async def execute(
        self, context: SecurityContext, client: ClientInfo, period_from: date, period_to: date
    ) -> RecalculationJob:
        context.require(Permission.PROVIDERS_MANAGE)
        now = self._clock.now()
        check_period(period_from, period_to, now.date())
        job = RecalculationJob(
            id=new_id(),
            status=RecalculationStatus.QUEUED,
            period_from=period_from,
            period_to=min(period_to, now.date()),
            requested_by=context.user_id,
            events_updated=0,
            error_code=None,
            created_at=now,
            started_at=None,
            finished_at=None,
        )
        async with self._uow() as uow:
            if not await uow.usage.add_recalculation(job):
                raise UsageRecalculationRunningError("A cost recalculation is already queued or running.")
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USAGE_RECALCULATE_REQUESTED,
                    target_type="usage_recalculation",
                    target_id=job.id,
                    details={"from": period_from.isoformat(), "to": job.period_to.isoformat()},
                )
            )
            await uow.commit()
        try:
            await self._jobs.enqueue_usage_recalculation(job.id)
        except JobQueueUnavailableError:
            # The job stays queued; the requeue sweep sends it again.
            logger.warning("usage recalculation not sent", extra={"job_id": str(job.id)})
        return job


class ListRecalculations:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(
        self, context: SecurityContext, page: PageRequest, status: RecalculationStatus | None = None
    ) -> Page[RecalculationJob]:
        context.require(Permission.JOBS_READ)
        async with self._uow() as uow:
            return await uow.usage.list_recalculations(page, status)


class GetRecalculation:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, job_id: UUID) -> RecalculationJob:
        context.require(Permission.JOBS_READ)
        async with self._uow() as uow:
            job = await uow.usage.get_recalculation(job_id)
        if job is None:
            raise NotFoundError(JOB_NOT_FOUND)
        return job


class ResendRecalculations:
    """Every 5 minutes (with the rollup): a queued job the broker never got is sent again; a job whose
    worker died while running ends ``failed`` so a new one can start."""

    QUEUED_GRACE: Final = timedelta(minutes=2)
    RUNNING_LIMIT: Final = timedelta(hours=2)

    def __init__(self, uow: UnitOfWorkFactory, jobs: JobQueue, clock: Clock) -> None:
        self._uow, self._jobs, self._clock = uow, jobs, clock

    async def execute(self) -> int:
        now = self._clock.now()
        async with self._uow() as uow:
            queued, stalled = await uow.usage.stale_recalculations(
                queued_before=now - self.QUEUED_GRACE, running_before=now - self.RUNNING_LIMIT
            )
            for job in stalled:
                await uow.usage.save_recalculation(
                    replace(job, status=RecalculationStatus.FAILED, error_code="worker_lost", finished_at=now)
                )
            await uow.commit()
        sent = 0
        for job in queued:
            try:
                await self._jobs.enqueue_usage_recalculation(job.id)
                sent += 1
            except JobQueueUnavailableError:
                break
        return sent


class RunRecalculation:
    """The ``usage.recalculate`` task: prices the period's events batch by batch, then rebuilds its sums.

    The job ID is the only input; a redelivered message finds the job finished or running and stops."""

    def __init__(self, uow: UnitOfWorkFactory, costs: UsageCosts, clock: Clock) -> None:
        self._uow, self._costs, self._clock = uow, costs, clock

    async def execute(self, job_id: UUID) -> RecalculationStatus | None:
        async with self._uow() as uow:
            job = await uow.usage.get_recalculation(job_id, for_update=True)
            if job is None or job.status is not RecalculationStatus.QUEUED:
                return None
            job = replace(job, status=RecalculationStatus.RUNNING, started_at=self._clock.now())
            await uow.usage.save_recalculation(job)
            await uow.commit()
        since, until = period_bounds(job.period_from, job.period_to)
        updated, after = 0, None
        try:
            while True:
                count, after = await self._costs.recalculate(since, until, after=after)
                updated += count
                if after is None:
                    break
            await self._costs.rebuild_rollups(since, until)
        except Exception:
            logger.exception("usage recalculation failed", extra={"job_id": str(job_id)})
            await self._finish(job, RecalculationStatus.FAILED, updated, "internal_error")
            return RecalculationStatus.FAILED
        await self._finish(job, RecalculationStatus.SUCCEEDED, updated, None)
        return RecalculationStatus.SUCCEEDED

    async def _finish(
        self, job: RecalculationJob, status: RecalculationStatus, updated: int, error: str | None
    ) -> None:
        async with self._uow() as uow:
            await uow.usage.save_recalculation(
                replace(
                    job,
                    status=status,
                    events_updated=updated,
                    error_code=error,
                    finished_at=self._clock.now(),
                )
            )
            await uow.commit()
