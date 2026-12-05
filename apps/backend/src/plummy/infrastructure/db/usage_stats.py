"""Statistics queries of AI usage (ADR-031 §8) on PostgreSQL.

Facts are the rollups before the start of today (UTC) and the events since then, one ``UNION ALL``. Every
statement is SQLAlchemy Core over the model tables: dimensions, metrics and filters come from closed
enumerations and bound values, never from strings of the request.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy import Integer, Select, Text, case, cast, func, literal, null, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import Clock
from plummy.application.usage.stats import (
    BilledRow,
    EventRow,
    FactRow,
    GroupBy,
    Totals,
    UsageFilter,
)
from plummy.infrastructure.db.models import (
    AIProviderModel,
    AIUsageEventModel,
    AIUsageRollupModel,
    AssistantModel,
    KnowledgeBaseModel,
    ModelPriceModel,
    ProviderBillingCostModel,
    UserModel,
)
from plummy.infrastructure.db.paging import paginate

EVENTS = AIUsageEventModel.__table__
ROLLUPS = AIUsageRollupModel.__table__
PRICES = ModelPriceModel.__table__

_GROUP_COLUMN: Final = {
    GroupBy.PROVIDER: "provider_id",
    GroupBy.MODEL: "model_id",
    GroupBy.OPERATION: "operation",
    GroupBy.ASSISTANT: "assistant_id",
    GroupBy.USER: "user_id",
    GroupBy.KNOWLEDGE_BASE: "knowledge_base_id",
    GroupBy.STATUS: "status",
    GroupBy.ERROR_CODE: "error_code",
}
_DIMENSIONS: Final = (
    "provider_id",
    "provider_type",
    "model_id",
    "operation",
    "status",
    "error_code",
    "assistant_id",
    "user_id",
    "knowledge_base_id",
)
_METRICS: Final = (
    "requests",
    "errors",
    "tokens_unknown",
    "input_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
    "compute_ms",
    "cost_estimate",
    "cached_savings",
    "unpriced_tokens",
)


def _filters(table: Any, flt: UsageFilter) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    for column, values in (
        ("provider_id", flt.provider_ids),
        ("provider_type", flt.provider_types),
        ("model_id", flt.model_ids),
        ("assistant_id", flt.assistant_ids),
        ("user_id", flt.user_ids),
        ("knowledge_base_id", flt.knowledge_base_ids),
        ("operation", flt.operations),
        ("status", flt.statuses),
    ):
        if values:
            conditions.append(table.c[column].in_(list(values)))
    return conditions


def _today(clock: Clock) -> datetime:
    return clock.now().astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def _facts_source(
    since: datetime, until: datetime, today: datetime, flt: UsageFilter, granularity: str
) -> Any:
    """One row per rollup (before today) or event (since today), with the same columns."""
    r = ROLLUPS
    rollups = select(
        r.c.bucket_start.label("t"),
        *[r.c[name] for name in _DIMENSIONS],
        r.c.event_count.label("requests"),
        case((r.c.status != "succeeded", r.c.event_count), else_=0).label("errors"),
        r.c.tokens_unknown_count.label("tokens_unknown"),
        r.c.input_tokens,
        r.c.cached_input_tokens,
        r.c.cache_write_tokens,
        r.c.output_tokens,
        r.c.reasoning_tokens,
        r.c.compute_ms,
        r.c.estimated_cost.label("cost_estimate"),
        r.c.cached_savings,
        (r.c.unpriced_input_tokens + r.c.unpriced_output_tokens).label("unpriced_tokens"),
    ).where(
        r.c.granularity == granularity,
        r.c.bucket_start >= since,
        r.c.bucket_start < min(until, today),
        *_filters(r, flt),
    )
    e, p = EVENTS, PRICES
    zero = literal(0)
    events = (
        select(
            e.c.occurred_at.label("t"),
            *[e.c[name] for name in _DIMENSIONS],
            literal(1).label("requests"),
            case((e.c.status != "succeeded", 1), else_=0).label("errors"),
            cast(e.c.tokens_unknown, Integer).label("tokens_unknown"),
            func.coalesce(e.c.input_tokens, zero).label("input_tokens"),
            func.coalesce(e.c.cached_input_tokens, zero).label("cached_input_tokens"),
            func.coalesce(e.c.cache_write_tokens, zero).label("cache_write_tokens"),
            func.coalesce(e.c.output_tokens, zero).label("output_tokens"),
            func.coalesce(e.c.reasoning_tokens, zero).label("reasoning_tokens"),
            func.coalesce(e.c.compute_ms, zero).label("compute_ms"),
            func.coalesce(e.c.estimated_cost, zero).label("cost_estimate"),
            func.coalesce(
                (p.c.input_per_mtok - func.coalesce(p.c.cached_input_per_mtok, p.c.input_per_mtok))
                * func.coalesce(e.c.cached_input_tokens, zero)
                / 1000000,
                zero,
            ).label("cached_savings"),
            case(
                (
                    e.c.estimated_cost.is_(None),
                    func.coalesce(e.c.input_tokens, zero) + func.coalesce(e.c.output_tokens, zero),
                ),
                else_=0,
            ).label("unpriced_tokens"),
        )
        .select_from(e.outerjoin(p, p.c.id == e.c.price_id))
        .where(e.c.occurred_at >= max(since, today), e.c.occurred_at < until, *_filters(e, flt))
    )
    return union_all(rollups, events).subquery("facts")


def _totals(row: Any) -> Totals:
    return Totals(
        requests=int(row.requests or 0),
        errors=int(row.errors or 0),
        tokens_unknown=int(row.tokens_unknown or 0),
        input_tokens=int(row.input_tokens or 0),
        cached_input_tokens=int(row.cached_input_tokens or 0),
        cache_write_tokens=int(row.cache_write_tokens or 0),
        output_tokens=int(row.output_tokens or 0),
        reasoning_tokens=int(row.reasoning_tokens or 0),
        compute_ms=int(row.compute_ms or 0),
        cost_estimate=Decimal(row.cost_estimate or 0),
        cached_savings=Decimal(row.cached_savings or 0),
        unpriced_tokens=int(row.unpriced_tokens or 0),
    )


def _event(row: AIUsageEventModel) -> EventRow:
    return EventRow(
        id=row.id,
        occurred_at=row.occurred_at,
        operation=row.operation,
        status=row.status,
        provider_id=row.provider_id,
        provider_type=row.provider_type,
        model_id=row.model_id,
        user_id=row.user_id,
        assistant_id=row.assistant_id,
        conversation_id=row.conversation_id,
        knowledge_base_id=row.knowledge_base_id,
        document_id=row.document_id,
        input_tokens=row.input_tokens,
        cached_input_tokens=row.cached_input_tokens,
        cache_write_tokens=row.cache_write_tokens,
        output_tokens=row.output_tokens,
        reasoning_tokens=row.reasoning_tokens,
        compute_ms=row.compute_ms,
        tokens_unknown=row.tokens_unknown,
        error_code=row.error_code,
        estimated_cost=row.estimated_cost,
        price_id=row.price_id,
    )


def _event_query(since: datetime, until: datetime, flt: UsageFilter) -> Select[Any]:
    model = AIUsageEventModel
    return select(model).where(model.occurred_at >= since, model.occurred_at < until, *_filters(EVENTS, flt))


class SqlUsageStats:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        self._sessions, self._clock = sessions, clock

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
        granularity = "hour" if hourly else "day"
        facts = _facts_source(since, until, _today(self._clock), flt, granularity)
        bucket = func.date_trunc(granularity, facts.c.t, "UTC")
        columns: list[Any] = [bucket.label("bucket")]
        grouping: list[Any] = [bucket]
        group = cast(facts.c[_GROUP_COLUMN[group_by]], Text) if group_by is not None else None
        if group is not None:
            columns.append(group.label("grp"))
            grouping.append(group)
        if by_provider:
            columns.append(facts.c.provider_id.label("prov"))
            grouping.append(facts.c.provider_id)
        statement = select(*columns, *[func.sum(facts.c[name]).label(name) for name in _METRICS]).group_by(
            *grouping
        )
        if groups is not None and group is not None:
            if not groups:
                return []
            statement = statement.where(group.in_(list(groups)))
        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()
        return [
            FactRow(
                bucket=row.bucket,
                totals=_totals(row),
                group=row.grp if group_by is not None else None,
                provider_id=row.prov if by_provider else None,
            )
            for row in rows
        ]

    async def billed(self, first: date, last: date, provider_ids: Sequence[UUID]) -> list[BilledRow]:
        if not provider_ids:
            return []
        model = ProviderBillingCostModel
        statement = (
            select(model.day, model.provider_id, func.sum(model.amount))
            .where(
                model.day >= first,
                model.day <= last,
                model.provider_id.in_(list(provider_ids)),
                model.currency == "USD",
            )
            .group_by(model.day, model.provider_id)
        )
        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()
        return [BilledRow(row[0], row[1], Decimal(row[2])) for row in rows]

    async def labels(self, group_by: GroupBy, keys: Sequence[str]) -> dict[str, str | None]:
        table: Any
        if group_by is GroupBy.PROVIDER:
            table, name, live = AIProviderModel, AIProviderModel.name, AIProviderModel.deleted_at.is_(None)
        elif group_by is GroupBy.ASSISTANT:
            table, name, live = AssistantModel, AssistantModel.name, AssistantModel.deleted_at.is_(None)
        elif group_by is GroupBy.USER:
            table, name, live = UserModel, UserModel.display_name, UserModel.deleted_at.is_(None)
        elif group_by is GroupBy.KNOWLEDGE_BASE:
            table, name, live = (
                KnowledgeBaseModel,
                KnowledgeBaseModel.name,
                KnowledgeBaseModel.deleted_at.is_(None),
            )
        else:
            return {key: key for key in keys}
        ids: list[UUID] = []
        for key in keys:
            try:
                ids.append(UUID(key))
            except ValueError:
                continue
        found: dict[str, str | None] = dict.fromkeys(keys)
        if not ids:
            return found
        statement = select(table.id, case((live, name), else_=null())).where(table.id.in_(ids))
        async with self._sessions() as session:
            for row in (await session.execute(statement)).all():
                found[str(row[0])] = None if row[1] is None else str(row[1])
        return found

    async def events(
        self, since: datetime, until: datetime, flt: UsageFilter, page: PageRequest
    ) -> Page[EventRow]:
        async with self._sessions() as session:
            return await paginate(session, _event_query(since, until, flt), AIUsageEventModel, page, _event)

    async def export(self, since: datetime, until: datetime, flt: UsageFilter, limit: int) -> list[EventRow]:
        statement = (
            _event_query(since, until, flt)
            .order_by(AIUsageEventModel.occurred_at.desc(), AIUsageEventModel.id.desc())
            .limit(limit)
        )
        async with self._sessions() as session:
            return [_event(row) for row in (await session.scalars(statement)).all()]
