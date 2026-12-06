"""Usage statistics (ADR-031 §8): ``/api/v1/usage/*`` with ``usage.read`` and ``/api/v1/me/usage/*`` for
one's own events. Filters are comma-separated lists of closed values or UUIDs (each parameter at most once,
ADR-014). ``/me/usage`` takes no ``user_id``: the user comes from the session only."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import CurrentContext, client_info, require_permission
from plummy.api.v1.common import allow_query, no_store, page_request
from plummy.api.v1.usage.limits_router import ChatLimitListResponse, ChatLimitResponse, UsageLimitResponse
from plummy.api.v1.usage.stats_schemas import (
    ALL_METRICS,
    BreakdownResponse,
    ReconciliationResponse,
    SummaryResponse,
    TimeseriesResponse,
    UsageEventListResponse,
)
from plummy.application.errors import InvalidQueryParameterError
from plummy.application.pagination import SortSpec
from plummy.application.security import SecurityContext
from plummy.application.usage.stats import EventRow, GroupBy, Interval, Metric, StatsRequest, UsageFilter
from plummy.domain.ai import ProviderType
from plummy.domain.identity import Permission
from plummy.domain.usage import UsageOperation, UsageStatus

router = APIRouter(prefix="/usage", tags=["usage"], dependencies=[Depends(no_store)])
me_router = APIRouter(prefix="/me/usage", tags=["usage"], dependencies=[Depends(no_store)])

Reader = Annotated[SecurityContext, Depends(require_permission(Permission.USAGE_READ))]

PERIOD: Final = ("from", "to")
FILTERS: Final = (
    "provider_id",
    "provider_type",
    "model_id",
    "assistant_id",
    "user_id",
    "knowledge_base_id",
    "operation",
    "status",
)
MY_FILTERS: Final = ("assistant_id", "model_id", "operation", "status")
MAX_VALUES: Final = 50
EVENT_SORTS: Final = (
    SortSpec("-occurred_at", "occurred_at", True, datetime),
    SortSpec("occurred_at", "occurred_at", False, datetime),
)
CSV_COLUMNS: Final = (
    "id",
    "occurred_at",
    "operation",
    "status",
    "provider_id",
    "provider_type",
    "model_id",
    "user_id",
    "assistant_id",
    "conversation_id",
    "knowledge_base_id",
    "document_id",
    "input_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
    "compute_ms",
    "tokens_unknown",
    "error_code",
    "estimated_cost",
    "price_id",
)
FORMULA_START: Final = ("=", "+", "-", "@", "\t", "\r")


def _values(request: Request, name: str) -> list[str]:
    raw = request.query_params.get(name)
    if raw is None:
        return []
    values = [value.strip() for value in raw.split(",") if value.strip()]
    if not values or len(values) > MAX_VALUES:
        raise InvalidQueryParameterError(name, "invalid_filter", f"1-{MAX_VALUES} comma-separated values.")
    return values


def _uuids(request: Request, name: str) -> tuple[UUID, ...]:
    try:
        return tuple(UUID(value) for value in _values(request, name))
    except ValueError:
        raise InvalidQueryParameterError(name, "invalid_filter", "Values must be UUIDs.") from None


def _closed[E: StrEnum](request: Request, name: str, kind: type[E]) -> tuple[str, ...]:
    try:
        return tuple(kind(value).value for value in _values(request, name))
    except ValueError:
        raise InvalidQueryParameterError(name, "invalid_filter", "Unknown value.") from None


def _texts(request: Request, name: str) -> tuple[str, ...]:
    values = _values(request, name)
    if any(len(value) > 200 for value in values):
        raise InvalidQueryParameterError(name, "invalid_filter", "A value is too long.")
    return tuple(values)


def _date(request: Request, name: str) -> date | None:
    raw = request.query_params.get(name)
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise InvalidQueryParameterError(name, "invalid_date", "Use a date like 2026-12-31.") from None


def _enum[E: StrEnum](request: Request, name: str, kind: type[E], default: E | None) -> E | None:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    try:
        return kind(raw)
    except ValueError:
        raise InvalidQueryParameterError(name, "invalid_value", "Unknown value.") from None


def stats_request(request: Request) -> StatsRequest:
    return StatsRequest(
        first=_date(request, "from"),
        last=_date(request, "to"),
        flt=UsageFilter(
            provider_ids=_uuids(request, "provider_id"),
            provider_types=_closed(request, "provider_type", ProviderType),
            model_ids=_texts(request, "model_id"),
            assistant_ids=_uuids(request, "assistant_id"),
            user_ids=_uuids(request, "user_id"),
            knowledge_base_ids=_uuids(request, "knowledge_base_id"),
            operations=_closed(request, "operation", UsageOperation),
            statuses=_closed(request, "status", UsageStatus),
        ),
    )


def _metrics(request: Request) -> frozenset[Metric]:
    if request.query_params.get("metrics") is None:
        return ALL_METRICS
    return frozenset(Metric(value) for value in _closed(request, "metrics", Metric))


def _limit(request: Request) -> int:
    raw = request.query_params.get("limit")
    if raw is None:
        return 10
    if not raw.isdigit():
        raise InvalidQueryParameterError("limit", "invalid_limit", "The limit must be a number.")
    return int(raw)


# --- the installation -----------------------------------------------------------------------------------


@router.get(
    "/summary", response_model=SummaryResponse, dependencies=[Depends(allow_query(*PERIOD, *FILTERS))]
)
async def usage_summary(request: Request, context: Reader, resources: ResourcesDep) -> SummaryResponse:
    return SummaryResponse.build(await resources.usage.summary.execute(context, stats_request(request)))


@router.get(
    "/timeseries",
    response_model=TimeseriesResponse,
    dependencies=[Depends(allow_query(*PERIOD, *FILTERS, "interval", "group_by", "metrics", "compare"))],
)
async def usage_timeseries(request: Request, context: Reader, resources: ResourcesDep) -> TimeseriesResponse:
    group_by = _enum(request, "group_by", GroupBy, None)
    compare = request.query_params.get("compare")
    if compare not in (None, "previous"):
        raise InvalidQueryParameterError("compare", "invalid_value", "Only compare=previous is supported.")
    result = await resources.usage.timeseries.execute(
        context,
        stats_request(request),
        interval=_enum(request, "interval", Interval, Interval.AUTO) or Interval.AUTO,
        group_by=group_by,
        compare=compare == "previous",
    )
    return TimeseriesResponse.build(result, group_by.value if group_by else None, _metrics(request))


@router.get(
    "/breakdown",
    response_model=BreakdownResponse,
    dependencies=[Depends(allow_query(*PERIOD, *FILTERS, "group_by", "limit"))],
)
async def usage_breakdown(request: Request, context: Reader, resources: ResourcesDep) -> BreakdownResponse:
    group_by = _enum(request, "group_by", GroupBy, GroupBy.MODEL) or GroupBy.MODEL
    result = await resources.usage.breakdown.execute(
        context, stats_request(request), group_by=group_by, limit=_limit(request)
    )
    return BreakdownResponse.build(result)


@router.get(
    "/events",
    response_model=UsageEventListResponse,
    dependencies=[Depends(allow_query(*PERIOD, *FILTERS, "sort", "limit", "cursor"))],
)
async def usage_events(
    request: Request,
    context: Reader,
    resources: ResourcesDep,
    sort: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> UsageEventListResponse:
    page = page_request(sort, limit, cursor, EVENT_SORTS, EVENT_SORTS[0])
    return UsageEventListResponse.from_page(
        await resources.usage.events.execute(context, stats_request(request), page)
    )


def _cell(value: object) -> str:
    """Spreadsheet-safe: a cell that could start a formula gets a leading quote."""
    if value is None:
        text = ""
    elif isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, Decimal):
        text = format(value, "f")
    elif isinstance(value, datetime):
        text = value.isoformat()
    else:
        text = str(value)
    return "'" + text if text.startswith(FORMULA_START) else text


def _csv(rows: list[EventRow]) -> Iterator[str]:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for index, row in enumerate(rows, 1):
        writer.writerow([_cell(getattr(row, name)) for name in CSV_COLUMNS])
        if index % 1000 == 0:
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
    yield buffer.getvalue()


@router.get("/export.csv", dependencies=[Depends(allow_query(*PERIOD, *FILTERS))])
async def usage_export(request: Request, context: Reader, resources: ResourcesDep) -> StreamingResponse:
    period, rows = await resources.usage.export.execute(context, client_info(request), stats_request(request))
    name = f"usage-{period.first.isoformat()}-{period.last.isoformat()}.csv"
    return StreamingResponse(
        _csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )


@router.get(
    "/reconciliation",
    response_model=ReconciliationResponse,
    dependencies=[Depends(allow_query(*PERIOD, "provider_id", "provider_type"))],
)
async def usage_reconciliation(
    request: Request, context: Reader, resources: ResourcesDep
) -> ReconciliationResponse:
    return ReconciliationResponse.build(
        await resources.usage.reconciliation.execute(context, stats_request(request))
    )


# --- one's own usage ------------------------------------------------------------------------------------


class MySummaryResponse(SummaryResponse):
    """The summary of one's own usage and one's own monthly limit, if an administrator set one."""

    limit: UsageLimitResponse | None


@me_router.get(
    "/summary", response_model=MySummaryResponse, dependencies=[Depends(allow_query(*PERIOD, *MY_FILTERS))]
)
async def my_usage_summary(
    request: Request, context: CurrentContext, resources: ResourcesDep
) -> MySummaryResponse:
    summary = SummaryResponse.build(await resources.usage.my_summary.execute(context, stats_request(request)))
    limit = await resources.usage.my_limit.execute(context)
    return MySummaryResponse(
        current=summary.current,
        previous=summary.previous,
        completeness=summary.completeness,
        limit=None if limit is None else UsageLimitResponse.build(limit),
    )


@me_router.get(
    "/limits",
    response_model=ChatLimitListResponse,
    dependencies=[Depends(allow_query("assistant_id", "model_config_id"))],
)
async def my_chat_limits(
    request: Request, context: CurrentContext, resources: ResourcesDep
) -> ChatLimitListResponse:
    """Limits that a chat message to the assistant with the chosen model would be checked against
    (ADR-038 §3); an empty list when none is set."""
    assistants = _uuids(request, "assistant_id")
    if len(assistants) != 1:
        raise InvalidQueryParameterError("assistant_id", "required", "One assistant_id is required.")
    models = _uuids(request, "model_config_id")
    if len(models) > 1:
        raise InvalidQueryParameterError("model_config_id", "invalid_filter", "At most one model_config_id.")
    items = await resources.usage.chat_limits.execute(context, assistants[0], models[0] if models else None)
    return ChatLimitListResponse(items=[ChatLimitResponse.build(item) for item in items])


@me_router.get(
    "/timeseries",
    response_model=TimeseriesResponse,
    dependencies=[Depends(allow_query(*PERIOD, *MY_FILTERS, "interval", "group_by", "metrics", "compare"))],
)
async def my_usage_timeseries(
    request: Request, context: CurrentContext, resources: ResourcesDep
) -> TimeseriesResponse:
    group_by = _enum(request, "group_by", GroupBy, None)
    compare = request.query_params.get("compare")
    if compare not in (None, "previous"):
        raise InvalidQueryParameterError("compare", "invalid_value", "Only compare=previous is supported.")
    result = await resources.usage.my_timeseries.execute(
        context,
        stats_request(request),
        interval=_enum(request, "interval", Interval, Interval.AUTO) or Interval.AUTO,
        group_by=group_by,
        compare=compare == "previous",
    )
    return TimeseriesResponse.build(result, group_by.value if group_by else None, _metrics(request))


@me_router.get(
    "/breakdown",
    response_model=BreakdownResponse,
    dependencies=[Depends(allow_query(*PERIOD, *MY_FILTERS, "group_by", "limit"))],
)
async def my_usage_breakdown(
    request: Request, context: CurrentContext, resources: ResourcesDep
) -> BreakdownResponse:
    group_by = _enum(request, "group_by", GroupBy, GroupBy.ASSISTANT) or GroupBy.ASSISTANT
    result = await resources.usage.my_breakdown.execute(
        context, stats_request(request), group_by=group_by, limit=_limit(request)
    )
    return BreakdownResponse.build(result)
