"""DTOs of the usage statistics (ADR-031 §8, API_CONTRACTS.md §2.19). Money is a decimal string."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from plummy.api.v1.usage.schemas import Money
from plummy.application.pagination import Page
from plummy.application.usage.stats import (
    Breakdown,
    BreakdownRow,
    Completeness,
    EventRow,
    Metric,
    Point,
    Reconciliation,
    Series,
    Summary,
    Timeseries,
    Totals,
)
from plummy.application.usage.stats import (
    Money as MoneyResult,
)


def _money(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def metric_values(totals: Totals, money: MoneyResult, metrics: frozenset[Metric]) -> dict[str, Any]:
    """Only the requested metrics; money as decimal strings."""
    values: dict[Metric, Any] = {
        Metric.COST_TOTAL: _money(money.total),
        Metric.COST_BILLED: _money(money.billed),
        Metric.COST_ESTIMATE: _money(money.estimate),
        Metric.INPUT_TOKENS: totals.input_tokens,
        Metric.CACHED_INPUT_TOKENS: totals.cached_input_tokens,
        Metric.CACHE_WRITE_TOKENS: totals.cache_write_tokens,
        Metric.OUTPUT_TOKENS: totals.output_tokens,
        Metric.REASONING_TOKENS: totals.reasoning_tokens,
        Metric.REQUESTS: totals.requests,
        Metric.ERRORS: totals.errors,
        Metric.COMPUTE_MS: totals.compute_ms,
        Metric.CACHED_SAVINGS: _money(totals.cached_savings),
        Metric.TOKENS_UNKNOWN: totals.tokens_unknown,
    }
    return {metric.value: value for metric, value in values.items() if metric in metrics}


ALL_METRICS = frozenset(Metric)


class BillingStateResponse(BaseModel):
    provider_id: UUID
    scope: str
    status: str | None
    last_sync_at: datetime | None
    data_complete_until: datetime | None
    error_code: str | None


class CompletenessResponse(BaseModel):
    currency: str
    tokens_unknown_share: float
    unpriced_token_share: float
    billing: list[BillingStateResponse]

    @classmethod
    def build(cls, value: Completeness) -> CompletenessResponse:
        return cls(
            currency=value.currency,
            tokens_unknown_share=value.tokens_unknown_share,
            unpriced_token_share=value.unpriced_token_share,
            billing=[
                BillingStateResponse(
                    provider_id=state.provider_id,
                    scope=state.scope,
                    status=state.status,
                    last_sync_at=state.last_sync_at,
                    data_complete_until=state.data_complete_until,
                    error_code=state.error_code,
                )
                for state in value.billing
            ],
        )


class TotalsResponse(BaseModel):
    """Every metric of a period; ``cost_billed`` is ``null`` when no billed amount applies."""

    requests: int
    errors: int
    tokens_unknown: int
    input_tokens: int
    cached_input_tokens: int
    cache_write_tokens: int
    output_tokens: int
    reasoning_tokens: int
    compute_ms: int
    cost_estimate: Money
    cost_billed: Money | None
    cost_total: Money
    cost_source: str
    cached_savings: Money

    @classmethod
    def build(cls, totals: Totals, money: MoneyResult) -> TotalsResponse:
        return cls(
            requests=totals.requests,
            errors=totals.errors,
            tokens_unknown=totals.tokens_unknown,
            input_tokens=totals.input_tokens,
            cached_input_tokens=totals.cached_input_tokens,
            cache_write_tokens=totals.cache_write_tokens,
            output_tokens=totals.output_tokens,
            reasoning_tokens=totals.reasoning_tokens,
            compute_ms=totals.compute_ms,
            cost_estimate=money.estimate,
            cost_billed=money.billed,
            cost_total=money.total,
            cost_source=money.source.value,
            cached_savings=totals.cached_savings,
        )


class SummaryResponse(BaseModel):
    current: dict[str, Any]
    previous: dict[str, Any]
    completeness: CompletenessResponse

    @classmethod
    def build(cls, summary: Summary) -> SummaryResponse:
        def period(part: Any) -> dict[str, Any]:
            totals = TotalsResponse.build(part.totals, part.money).model_dump(mode="json")
            return {"from": part.first.isoformat(), "to": part.last.isoformat(), "totals": totals}

        return cls(
            current=period(summary.current),
            previous=period(summary.previous),
            completeness=CompletenessResponse.build(summary.completeness),
        )


class PointResponse(BaseModel):
    bucket_start: datetime
    source: str
    values: dict[str, Any]

    @classmethod
    def build(cls, point: Point, metrics: frozenset[Metric]) -> PointResponse:
        return cls(
            bucket_start=point.bucket,
            source=point.money.source.value,
            values=metric_values(point.totals, point.money, metrics),
        )


class SeriesResponse(BaseModel):
    group: str | None
    label: str | None
    points: list[PointResponse]

    @classmethod
    def build(cls, series: Series, metrics: frozenset[Metric]) -> SeriesResponse:
        return cls(
            group=series.group,
            label=series.label,
            points=[PointResponse.build(point, metrics) for point in series.points],
        )


class TimeseriesResponse(BaseModel):
    from_: date = Field(serialization_alias="from")
    to: date
    interval: str
    group_by: str | None
    series: list[SeriesResponse]
    previous: list[SeriesResponse] | None
    completeness: CompletenessResponse

    @classmethod
    def build(
        cls, result: Timeseries, group_by: str | None, metrics: frozenset[Metric]
    ) -> TimeseriesResponse:
        return cls(
            from_=result.period.first,
            to=result.period.last,
            interval=result.interval.value,
            group_by=group_by,
            series=[SeriesResponse.build(series, metrics) for series in result.series],
            previous=(
                [SeriesResponse.build(series, metrics) for series in result.previous]
                if result.previous is not None
                else None
            ),
            completeness=CompletenessResponse.build(result.completeness),
        )


class BreakdownRowResponse(BaseModel):
    key: str | None
    label: str | None
    other: bool
    totals: TotalsResponse
    month_cost: Money
    sparkline: list[Money]

    @classmethod
    def build(cls, row: BreakdownRow) -> BreakdownRowResponse:
        return cls(
            key=row.key,
            label=row.label,
            other=row.other,
            totals=TotalsResponse.build(row.totals, row.money),
            month_cost=row.month_cost,
            sparkline=list(row.sparkline),
        )


class BreakdownResponse(BaseModel):
    from_: date = Field(serialization_alias="from")
    to: date
    group_by: str
    items: list[BreakdownRowResponse]
    completeness: CompletenessResponse

    @classmethod
    def build(cls, result: Breakdown) -> BreakdownResponse:
        return cls(
            from_=result.period.first,
            to=result.period.last,
            group_by=result.group_by.value,
            items=[BreakdownRowResponse.build(row) for row in result.rows],
            completeness=CompletenessResponse.build(result.completeness),
        )


class UsageEventResponse(BaseModel):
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
    estimated_cost: Money | None
    price_id: UUID | None

    @classmethod
    def build(cls, row: EventRow) -> UsageEventResponse:
        return cls(**{name: getattr(row, name) for name in cls.model_fields})


class UsageEventListResponse(BaseModel):
    items: list[UsageEventResponse]
    next_cursor: str | None

    @classmethod
    def from_page(cls, page: Page[EventRow]) -> UsageEventListResponse:
        return cls(items=[UsageEventResponse.build(row) for row in page.items], next_cursor=page.next_cursor)


class ReconciliationRowResponse(BaseModel):
    provider_id: UUID
    day: date
    billed: Money | None
    estimate: Money
    difference: Money | None
    complete: bool


class ReconciliationResponse(BaseModel):
    from_: date = Field(serialization_alias="from")
    to: date
    items: list[ReconciliationRowResponse]
    completeness: CompletenessResponse

    @classmethod
    def build(cls, result: Reconciliation) -> ReconciliationResponse:
        return cls(
            from_=result.period.first,
            to=result.period.last,
            items=[
                ReconciliationRowResponse(
                    provider_id=row.provider_id,
                    day=row.day,
                    billed=row.billed,
                    estimate=row.estimate,
                    difference=row.billed - row.estimate if row.billed is not None else None,
                    complete=row.complete,
                )
                for row in result.rows
            ],
            completeness=CompletenessResponse.build(result.completeness),
        )
