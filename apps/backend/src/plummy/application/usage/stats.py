"""Statistics of AI usage and costs (ADR-031 §8): the installation (``usage.read``) and one's own
(``/me/usage``, the user from the session only).

Facts come from the rollups for whole days before today (UTC) and from the events since then, so a call
is visible at once. Money is ``Decimal`` everywhere. "Estimate" is tokens times the price list; "billed" is
what the provider's billing API reported, for providers with billing and for days it says are complete.
Billing is about a provider as a whole, so it is used only when the question is about providers: no filter
or grouping by user, assistant, knowledge base, model, operation or status.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final, Protocol
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.auth.throttle import Limit
from plummy.application.errors import InvalidQueryParameterError, RateLimitedError, ServiceUnavailableError
from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import Clock, RateLimiter, RateLimiterUnavailableError, UnitOfWorkFactory
from plummy.application.security import ClientInfo, SecurityContext
from plummy.domain.ai import ProviderType
from plummy.domain.audit import AuditAction
from plummy.domain.billing import billing_scope
from plummy.domain.identity import Permission

MAX_PERIOD_DAYS: Final = 400
MAX_HOURLY_DAYS: Final = 7
MAX_BREAKDOWN_ROWS: Final = 50
SPARKLINE_DAYS: Final = 31
MAX_EXPORT_ROWS: Final = 100_000
EXPORT_PER_HOUR: Final = 5
ZERO: Final = Decimal(0)


class Interval(StrEnum):
    AUTO = "auto"
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"


class GroupBy(StrEnum):
    PROVIDER = "provider"
    MODEL = "model"
    OPERATION = "operation"
    ASSISTANT = "assistant"
    USER = "user"
    KNOWLEDGE_BASE = "knowledge_base"
    STATUS = "status"
    ERROR_CODE = "error_code"


SERIES_GROUPS: Final = frozenset(
    {GroupBy.PROVIDER, GroupBy.MODEL, GroupBy.OPERATION, GroupBy.STATUS, GroupBy.ERROR_CODE}
)
"""Dimensions small enough for one line per value on a chart."""
MY_GROUPS: Final = frozenset({GroupBy.ASSISTANT, GroupBy.MODEL})


class Metric(StrEnum):
    COST_TOTAL = "cost_total"
    COST_BILLED = "cost_billed"
    COST_ESTIMATE = "cost_estimate"
    INPUT_TOKENS = "input_tokens"
    CACHED_INPUT_TOKENS = "cached_input_tokens"
    CACHE_WRITE_TOKENS = "cache_write_tokens"
    OUTPUT_TOKENS = "output_tokens"
    REASONING_TOKENS = "reasoning_tokens"
    REQUESTS = "requests"
    ERRORS = "errors"
    COMPUTE_MS = "compute_ms"
    CACHED_SAVINGS = "cached_savings"
    TOKENS_UNKNOWN = "tokens_unknown"


class CostSource(StrEnum):
    BILLED = "billed"
    ESTIMATE = "estimate"
    MIXED = "mixed"


# --- query --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UsageFilter:
    """Closed lists of values; an unknown ID simply matches nothing."""

    provider_ids: tuple[UUID, ...] = ()
    provider_types: tuple[str, ...] = ()
    model_ids: tuple[str, ...] = ()
    assistant_ids: tuple[UUID, ...] = ()
    user_ids: tuple[UUID, ...] = ()
    knowledge_base_ids: tuple[UUID, ...] = ()
    operations: tuple[str, ...] = ()
    statuses: tuple[str, ...] = ()

    @property
    def about_providers_only(self) -> bool:
        """Billing is about a provider as a whole: it applies only without the other filters."""
        return not (
            self.model_ids
            or self.assistant_ids
            or self.user_ids
            or self.knowledge_base_ids
            or self.operations
            or self.statuses
        )


@dataclass(frozen=True, slots=True)
class Period:
    """Days ``[first, last]`` (UTC, both included) as the half-open ``[since, until)``."""

    first: date
    last: date

    @property
    def since(self) -> datetime:
        return datetime(self.first.year, self.first.month, self.first.day, tzinfo=UTC)

    @property
    def until(self) -> datetime:
        end = self.last + timedelta(days=1)
        return datetime(end.year, end.month, end.day, tzinfo=UTC)

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1

    def previous(self) -> Period:
        length = timedelta(days=self.days)
        return Period(self.first - length, self.last - length)


def check_period(first: date | None, last: date | None, today: date) -> Period:
    """Default: the last 30 days. ``to`` is included; at most 400 days."""
    last = last or today
    first = first or last - timedelta(days=29)
    if last < first:
        raise InvalidQueryParameterError("to", "invalid_period", "The end of the period is before its start.")
    if (last - first).days + 1 > MAX_PERIOD_DAYS:
        raise InvalidQueryParameterError(
            "from", "period_too_long", f"The period must be at most {MAX_PERIOD_DAYS} days."
        )
    return Period(first, last)


def choose_interval(interval: Interval, period: Period) -> Interval:
    if interval is Interval.AUTO:
        if period.days <= 2:
            return Interval.HOUR
        return Interval.DAY if period.days <= 90 else Interval.WEEK
    if interval is Interval.HOUR and period.days > MAX_HOURLY_DAYS:
        raise InvalidQueryParameterError(
            "interval", "interval_too_fine", f"Hourly points are kept for at most {MAX_HOURLY_DAYS} days."
        )
    return interval


def bucket_of(moment: datetime, interval: Interval) -> datetime:
    """The start of the bucket of ``moment`` (UTC); weeks start on Monday."""
    moment = moment.astimezone(UTC)
    if interval is Interval.HOUR:
        return moment.replace(minute=0, second=0, microsecond=0)
    day = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    if interval is Interval.WEEK:
        return day - timedelta(days=day.weekday())
    if interval is Interval.MONTH:
        return day.replace(day=1)
    return day


def buckets(period: Period, interval: Interval) -> list[datetime]:
    """Every bucket of the period, so a chart has its empty points too."""
    result: list[datetime] = []
    current = bucket_of(period.since, interval)
    while current < period.until:
        result.append(current)
        if interval is Interval.HOUR:
            current += timedelta(hours=1)
        elif interval is Interval.DAY:
            current += timedelta(days=1)
        elif interval is Interval.WEEK:
            current += timedelta(days=7)
        else:
            current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
    return result


# --- facts --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Totals:
    requests: int = 0
    errors: int = 0
    tokens_unknown: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    compute_ms: int = 0
    cost_estimate: Decimal = ZERO
    cached_savings: Decimal = ZERO
    unpriced_tokens: int = 0

    def __add__(self, other: Totals) -> Totals:
        return Totals(
            self.requests + other.requests,
            self.errors + other.errors,
            self.tokens_unknown + other.tokens_unknown,
            self.input_tokens + other.input_tokens,
            self.cached_input_tokens + other.cached_input_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            self.output_tokens + other.output_tokens,
            self.reasoning_tokens + other.reasoning_tokens,
            self.compute_ms + other.compute_ms,
            self.cost_estimate + other.cost_estimate,
            self.cached_savings + other.cached_savings,
            self.unpriced_tokens + other.unpriced_tokens,
        )


@dataclass(frozen=True, slots=True)
class FactRow:
    """Sums of one bucket (and one group value, and one provider when costs are merged with billing)."""

    bucket: datetime
    totals: Totals
    group: str | None = None
    provider_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class BilledRow:
    day: date
    provider_id: UUID
    amount: Decimal


@dataclass(frozen=True, slots=True)
class EventRow:
    id: UUID
    occurred_at: datetime
    operation: str
    status: str
    provider_id: UUID | None
    provider_type: str
    model_id: str
    user_id: UUID | None
    assistant_id: UUID | None
    conversation_id: UUID | None
    knowledge_base_id: UUID | None
    document_id: UUID | None
    input_tokens: int | None
    cached_input_tokens: int | None
    cache_write_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    compute_ms: int | None
    tokens_unknown: bool
    error_code: str | None
    estimated_cost: Decimal | None
    price_id: UUID | None


class UsageStats(Protocol):
    """Read-only queries over events, rollups and billing lines (``infrastructure/db/usage_stats.py``)."""

    async def facts(
        self,
        since: datetime,
        until: datetime,
        flt: UsageFilter,
        *,
        hourly: bool,
        group_by: GroupBy | None,
        by_provider: bool,
        groups: Sequence[str] | None = None,
    ) -> list[FactRow]:
        """Sums per hour (``hourly``) or day bucket, per group value and per provider if asked; ``groups``
        keeps only these group values."""
        ...

    async def billed(self, first: date, last: date, provider_ids: Sequence[UUID]) -> list[BilledRow]: ...

    async def labels(self, group_by: GroupBy, keys: Sequence[str]) -> dict[str, str | None]:
        """Names of providers, assistants, users and knowledge bases (``None`` once deleted)."""
        ...

    async def events(
        self, since: datetime, until: datetime, flt: UsageFilter, page: PageRequest
    ) -> Page[EventRow]: ...

    async def export(self, since: datetime, until: datetime, flt: UsageFilter, limit: int) -> list[EventRow]:
        """At most ``limit`` events, newest first."""
        ...


# --- results ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Money:
    estimate: Decimal
    billed: Decimal | None
    total: Decimal
    source: CostSource


@dataclass(frozen=True, slots=True)
class BillingState:
    provider_id: UUID
    scope: str
    status: str | None
    last_sync_at: datetime | None
    data_complete_until: datetime | None
    error_code: str | None


@dataclass(frozen=True, slots=True)
class Completeness:
    currency: str
    tokens_unknown_share: float
    unpriced_token_share: float
    billing: tuple[BillingState, ...]


@dataclass(frozen=True, slots=True)
class PeriodTotals:
    first: date
    last: date
    totals: Totals
    money: Money


@dataclass(frozen=True, slots=True)
class Summary:
    current: PeriodTotals
    previous: PeriodTotals
    completeness: Completeness


@dataclass(frozen=True, slots=True)
class Point:
    bucket: datetime
    totals: Totals
    money: Money


@dataclass(frozen=True, slots=True)
class Series:
    group: str | None
    label: str | None
    points: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class Timeseries:
    period: Period
    interval: Interval
    series: tuple[Series, ...]
    previous: tuple[Series, ...] | None
    completeness: Completeness


@dataclass(frozen=True, slots=True)
class BreakdownRow:
    key: str | None
    label: str | None
    totals: Totals
    money: Money
    month_cost: Decimal
    sparkline: tuple[Decimal, ...]
    other: bool = False


@dataclass(frozen=True, slots=True)
class Breakdown:
    period: Period
    group_by: GroupBy
    rows: tuple[BreakdownRow, ...]
    completeness: Completeness


@dataclass(frozen=True, slots=True)
class ReconciliationRow:
    provider_id: UUID
    day: date
    billed: Decimal | None
    estimate: Decimal
    complete: bool


@dataclass(frozen=True, slots=True)
class Reconciliation:
    period: Period
    rows: tuple[ReconciliationRow, ...]
    completeness: Completeness


# --- helpers ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Billing:
    """Billed amounts by (day, provider), usable only for the days the provider says are complete."""

    complete_until: dict[UUID, date] = field(default_factory=dict)
    amounts: dict[tuple[date, UUID], Decimal] = field(default_factory=dict)

    def amount(self, day: date, provider_id: UUID | None) -> Decimal | None:
        if provider_id is None:
            return None
        until = self.complete_until.get(provider_id)
        if until is None or day >= until:
            return None
        return self.amounts.get((day, provider_id), ZERO)


def _share(part: int, whole: int) -> float:
    return round(part / whole, 6) if whole else 0.0


class _Reader:
    """Shared by the use cases: facts, billing and the completeness block."""

    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock) -> None:
        self._uow, self._stats, self._clock = uow, stats, clock

    def today(self) -> date:
        return self._clock.now().astimezone(UTC).date()

    async def billing_states(self, flt: UsageFilter) -> tuple[list[BillingState], _Billing]:
        async with self._uow() as uow:
            settings = await uow.usage.list_billing()
        allowed = set(flt.provider_ids) if flt.provider_ids else None
        types = set(flt.provider_types) if flt.provider_types else None
        states: list[BillingState] = []
        complete: dict[UUID, date] = {}
        for item, provider_type in settings:
            if (allowed is not None and item.provider_id not in allowed) or (
                types is not None and provider_type not in types
            ):
                continue
            states.append(
                BillingState(
                    provider_id=item.provider_id,
                    scope=billing_scope(ProviderType(provider_type), item.scope_filter),
                    status=item.last_sync_status.value if item.last_sync_status else None,
                    last_sync_at=item.last_sync_at,
                    data_complete_until=item.data_complete_until,
                    error_code=item.last_error_code,
                )
            )
            if item.data_complete_until is not None:
                complete[item.provider_id] = item.data_complete_until.astimezone(UTC).date()
        return states, _Billing(complete)

    async def billing(
        self, period: Period, flt: UsageFilter, *, personal: bool
    ) -> tuple[list[BillingState], _Billing]:
        if personal:
            return [], _Billing()
        states, billing = await self.billing_states(flt)
        if not flt.about_providers_only or not billing.complete_until:
            return states, _Billing()
        rows = await self._stats.billed(period.first, period.last, list(billing.complete_until))
        amounts: dict[tuple[date, UUID], Decimal] = {}
        for row in rows:
            amounts[(row.day, row.provider_id)] = amounts.get((row.day, row.provider_id), ZERO) + row.amount
        return states, _Billing(billing.complete_until, amounts)

    @staticmethod
    def completeness(totals: Totals, states: Sequence[BillingState]) -> Completeness:
        tokens = totals.input_tokens + totals.output_tokens
        return Completeness(
            currency="USD",
            tokens_unknown_share=_share(totals.tokens_unknown, totals.requests),
            unpriced_token_share=_share(totals.unpriced_tokens, tokens),
            billing=tuple(states),
        )


def _money(estimate_by_day: dict[tuple[date, UUID | None], Decimal], billing: _Billing) -> Money:
    """Billed for (day, provider) pairs with complete billing data, the estimate for the rest."""
    estimate = sum(estimate_by_day.values(), ZERO)
    billed_part = ZERO
    total = ZERO
    billed_any = estimated_any = False
    keys = set(estimate_by_day)
    keys |= {(day, provider) for (day, provider) in billing.amounts}
    for day, provider_id in keys:
        billed = billing.amount(day, provider_id)
        if billed is not None:
            billed_part += billed
            total += billed
            billed_any = True
        else:
            value = estimate_by_day.get((day, provider_id), ZERO)
            total += value
            estimated_any = estimated_any or value != ZERO
    if billed_any and estimated_any:
        source = CostSource.MIXED
    elif billed_any:
        source = CostSource.BILLED
    else:
        source = CostSource.ESTIMATE
    return Money(estimate, billed_part if billed_any else None, total, source)


def _in(day: date, period: Period) -> bool:
    return period.first <= day <= period.last


class _Costs:
    """Estimate per (day, provider) from daily facts, merged with billing per bucket."""

    def __init__(self, rows: Sequence[FactRow], billing: _Billing, period: Period) -> None:
        self._by_day: dict[tuple[date, UUID | None], Decimal] = {}
        for row in rows:
            key = (row.bucket.date(), row.provider_id)
            self._by_day[key] = self._by_day.get(key, ZERO) + row.totals.cost_estimate
        self._billing = billing
        self._period = period

    def money(self, start: datetime | None = None, end: datetime | None = None) -> Money:
        lo = start.date() if start else self._period.first
        hi = (end.date() - timedelta(days=1)) if end else self._period.last
        part = {key: value for key, value in self._by_day.items() if lo <= key[0] <= hi}
        billing = _Billing(
            self._billing.complete_until,
            {
                key: value
                for key, value in self._billing.amounts.items()
                if lo <= key[0] <= hi and _in(key[0], self._period)
            },
        )
        return _money(part, billing)


def _estimate_only(totals: Totals) -> Money:
    return Money(totals.cost_estimate, None, totals.cost_estimate, CostSource.ESTIMATE)


def _sum(rows: Sequence[FactRow]) -> Totals:
    total = Totals()
    for row in rows:
        total = total + row.totals
    return total


def _next(bucket: datetime, interval: Interval) -> datetime:
    if interval is Interval.HOUR:
        return bucket + timedelta(hours=1)
    if interval is Interval.DAY:
        return bucket + timedelta(days=1)
    if interval is Interval.WEEK:
        return bucket + timedelta(days=7)
    return (bucket.replace(day=28) + timedelta(days=4)).replace(day=1)


# --- use cases ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StatsRequest:
    first: date | None = None
    last: date | None = None
    flt: UsageFilter = UsageFilter()


def _personal(context: SecurityContext, request: StatsRequest) -> StatsRequest:
    """``/me/usage``: only one's own events, whatever the client sent."""
    return replace(request, flt=replace(request.flt, user_ids=(context.user_id,)))


class GetUsageSummary:
    def __init__(
        self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock, *, personal: bool = False
    ) -> None:
        self._reader, self._stats, self._personal = _Reader(uow, stats, clock), stats, personal

    async def execute(self, context: SecurityContext, request: StatsRequest) -> Summary:
        if self._personal:
            request = _personal(context, request)
        else:
            context.require(Permission.USAGE_READ)
        period = check_period(request.first, request.last, self._reader.today())
        previous = period.previous()
        flt = request.flt
        both = Period(previous.first, period.last)
        states, billing = await self._reader.billing(both, flt, personal=self._personal)
        rows = await self._stats.facts(
            both.since, both.until, flt, hourly=False, group_by=None, by_provider=True
        )
        costs = _Costs(rows, billing, both)
        parts = []
        for part in (period, previous):
            totals = _sum([row for row in rows if _in(row.bucket.date(), part)])
            parts.append(PeriodTotals(part.first, part.last, totals, costs.money(part.since, part.until)))
        return Summary(parts[0], parts[1], self._reader.completeness(parts[0].totals, states))


class GetUsageTimeseries:
    def __init__(
        self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock, *, personal: bool = False
    ) -> None:
        self._reader, self._stats, self._personal = _Reader(uow, stats, clock), stats, personal

    async def execute(
        self,
        context: SecurityContext,
        request: StatsRequest,
        *,
        interval: Interval = Interval.AUTO,
        group_by: GroupBy | None = None,
        compare: bool = False,
    ) -> Timeseries:
        if self._personal:
            request = _personal(context, request)
            allowed = MY_GROUPS
        else:
            context.require(Permission.USAGE_READ)
            allowed = SERIES_GROUPS
        if group_by is not None and group_by not in allowed:
            raise InvalidQueryParameterError(
                "group_by", "invalid_group_by", "This grouping is not available here."
            )
        period = check_period(request.first, request.last, self._reader.today())
        chosen = choose_interval(interval, period)
        series, totals, states = await self._series(period, chosen, request.flt, group_by)
        previous = None
        if compare:
            previous, _, _ = await self._series(period.previous(), chosen, request.flt, group_by)
        return Timeseries(period, chosen, series, previous, self._reader.completeness(totals, states))

    async def _series(
        self, period: Period, interval: Interval, flt: UsageFilter, group_by: GroupBy | None
    ) -> tuple[tuple[Series, ...], Totals, list[BillingState]]:
        merge = group_by in (None, GroupBy.PROVIDER) and interval is not Interval.HOUR
        states, billing = await self._reader.billing(period, flt, personal=self._personal)
        rows = await self._stats.facts(
            period.since,
            period.until,
            flt,
            hourly=interval is Interval.HOUR,
            group_by=group_by,
            by_provider=merge,
        )
        grouped: dict[str | None, list[FactRow]] = {}
        for row in rows:
            grouped.setdefault(row.group, []).append(row)
        if group_by is None:
            grouped.setdefault(None, [])
        labels = (
            await self._stats.labels(group_by, [key for key in grouped if key is not None])
            if group_by
            else {}
        )
        result: list[Series] = []
        all_buckets = buckets(period, interval)
        for key in sorted(grouped, key=lambda value: (value is None, value or "")):
            group_rows = grouped[key]
            by_bucket: dict[datetime, list[FactRow]] = {}
            for row in group_rows:
                by_bucket.setdefault(bucket_of(row.bucket, interval), []).append(row)
            costs = _Costs(group_rows, billing if merge else _Billing(), period)
            points = []
            for start in all_buckets:
                totals = _sum(by_bucket.get(start, []))
                money = (
                    costs.money(max(start, period.since), min(_next(start, interval), period.until))
                    if merge
                    else _estimate_only(totals)
                )
                points.append(Point(start, totals, money))
            result.append(Series(key, labels.get(key, key) if key is not None else None, tuple(points)))
        return tuple(result), _sum(rows), states


class GetUsageBreakdown:
    def __init__(
        self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock, *, personal: bool = False
    ) -> None:
        self._reader, self._stats, self._personal = _Reader(uow, stats, clock), stats, personal

    async def execute(
        self, context: SecurityContext, request: StatsRequest, *, group_by: GroupBy, limit: int = 10
    ) -> Breakdown:
        if self._personal:
            request = _personal(context, request)
            if group_by not in MY_GROUPS:
                raise InvalidQueryParameterError(
                    "group_by", "invalid_group_by", "This grouping is not available here."
                )
        else:
            context.require(Permission.USAGE_READ)
        if not 1 <= limit <= MAX_BREAKDOWN_ROWS:
            raise InvalidQueryParameterError(
                "limit", "invalid_limit", f"The limit must be 1-{MAX_BREAKDOWN_ROWS}."
            )
        today = self._reader.today()
        period = check_period(request.first, request.last, today)
        flt = request.flt
        merge = group_by is GroupBy.PROVIDER
        states, billing = await self._reader.billing(period, flt, personal=self._personal)
        rows = await self._stats.facts(
            period.since, period.until, flt, hourly=False, group_by=group_by, by_provider=merge
        )
        grouped: dict[str | None, list[FactRow]] = {}
        for row in rows:
            grouped.setdefault(row.group, []).append(row)
        ranked = sorted(
            grouped.items(),
            key=lambda item: (-_sum(item[1]).cost_estimate, -_sum(item[1]).requests, item[0] or ""),
        )
        top, rest = ranked[:limit], ranked[limit:]
        keys = [key for key, _ in top if key is not None]
        labels = await self._stats.labels(group_by, keys)
        month_start = today.replace(day=1)
        month = Period(month_start, today)
        month_rows = await self._stats.facts(
            month.since, month.until, flt, hourly=False, group_by=group_by, by_provider=False, groups=keys
        )
        month_cost: dict[str | None, Decimal] = {}
        for row in month_rows:
            month_cost[row.group] = month_cost.get(row.group, ZERO) + row.totals.cost_estimate
        spark_first = max(period.first, period.last - timedelta(days=SPARKLINE_DAYS - 1))
        days = [
            spark_first + timedelta(days=offset) for offset in range((period.last - spark_first).days + 1)
        ]
        result: list[BreakdownRow] = []
        for key, group_rows in top:
            totals = _sum(group_rows)
            money = _Costs(group_rows, billing, period).money() if merge else _estimate_only(totals)
            daily: dict[date, Decimal] = {}
            for row in group_rows:
                daily[row.bucket.date()] = daily.get(row.bucket.date(), ZERO) + row.totals.cost_estimate
            result.append(
                BreakdownRow(
                    key=key,
                    label=labels.get(key) if key is not None else None,
                    totals=totals,
                    money=money,
                    month_cost=month_cost.get(key, ZERO),
                    sparkline=tuple(daily.get(day, ZERO) for day in days),
                )
            )
        if rest:
            other_rows = [row for _, group_rows in rest for row in group_rows]
            totals = _sum(other_rows)
            result.append(
                BreakdownRow(
                    key=None,
                    label=None,
                    totals=totals,
                    money=_Costs(other_rows, billing, period).money() if merge else _estimate_only(totals),
                    month_cost=ZERO,
                    sparkline=(),
                    other=True,
                )
            )
        return Breakdown(period, group_by, tuple(result), self._reader.completeness(_sum(rows), states))


class GetUsageReconciliation:
    """Billed against estimated, per provider with billing and day."""

    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock) -> None:
        self._reader, self._stats = _Reader(uow, stats, clock), stats

    async def execute(self, context: SecurityContext, request: StatsRequest) -> Reconciliation:
        context.require(Permission.USAGE_READ)
        period = check_period(request.first, request.last, self._reader.today())
        flt = UsageFilter(provider_ids=request.flt.provider_ids, provider_types=request.flt.provider_types)
        states, billing = await self._reader.billing_states(flt)
        providers = [state.provider_id for state in states]
        billed_rows = await self._stats.billed(period.first, period.last, providers) if providers else []
        billed: dict[tuple[date, UUID], Decimal] = {}
        for row in billed_rows:
            billed[(row.day, row.provider_id)] = billed.get((row.day, row.provider_id), ZERO) + row.amount
        estimate: dict[tuple[date, UUID], Decimal] = {}
        totals = Totals()
        if providers:
            facts = await self._stats.facts(
                period.since,
                period.until,
                replace(flt, provider_ids=tuple(providers)),
                hourly=False,
                group_by=None,
                by_provider=True,
            )
            totals = _sum(facts)
            for fact in facts:
                if fact.provider_id is not None:
                    key = (fact.bucket.date(), fact.provider_id)
                    estimate[key] = estimate.get(key, ZERO) + fact.totals.cost_estimate
        rows: list[ReconciliationRow] = []
        for provider_id in providers:
            until = billing.complete_until.get(provider_id)
            for offset in range(period.days):
                day = period.first + timedelta(days=offset)
                amount = billed.get((day, provider_id))
                value = estimate.get((day, provider_id), ZERO)
                if amount is None and value == ZERO:
                    continue
                rows.append(
                    ReconciliationRow(provider_id, day, amount, value, until is not None and day < until)
                )
        return Reconciliation(period, tuple(rows), self._reader.completeness(totals, states))


class ListUsageEvents:
    def __init__(self, stats: UsageStats, clock: Clock) -> None:
        self._stats, self._clock = stats, clock

    async def execute(
        self, context: SecurityContext, request: StatsRequest, page: PageRequest
    ) -> Page[EventRow]:
        context.require(Permission.USAGE_READ)
        period = check_period(request.first, request.last, self._clock.now().astimezone(UTC).date())
        return await self._stats.events(period.since, period.until, request.flt, page)


class ExportUsageEvents:
    """``export.csv``: at most 100 000 events, 5 exports per hour per user, audited."""

    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock, limiter: RateLimiter) -> None:
        self._uow, self._stats, self._clock, self._limiter = uow, stats, clock, limiter

    async def execute(
        self, context: SecurityContext, client: ClientInfo, request: StatsRequest
    ) -> tuple[Period, list[EventRow]]:
        context.require(Permission.USAGE_READ)
        period = check_period(request.first, request.last, self._clock.now().astimezone(UTC).date())
        limit = Limit(f"usage_export:user:{context.user_id}:1h", EXPORT_PER_HOUR, 3600)
        try:
            status = await self._limiter.hit(
                limit.name, limit=limit.limit, window_seconds=limit.window_seconds
            )
        except RateLimiterUnavailableError:
            raise ServiceUnavailableError() from None
        if not status.allowed:
            raise RateLimitedError(status.retry_after_seconds)
        rows = await self._stats.export(period.since, period.until, request.flt, MAX_EXPORT_ROWS + 1)
        if len(rows) > MAX_EXPORT_ROWS:
            raise InvalidQueryParameterError(
                "from", "export_too_large", f"More than {MAX_EXPORT_ROWS} events: choose a shorter period."
            )
        async with self._uow() as uow:
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USAGE_EXPORTED,
                    target_type="usage",
                    target_id=context.user_id,
                    details={
                        "from": period.first.isoformat(),
                        "to": period.last.isoformat(),
                        "rows": len(rows),
                    },
                )
            )
            await uow.commit()
        return period, rows
