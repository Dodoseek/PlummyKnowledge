"""AI usage accounting on PostgreSQL (ADR-031 §3): event inserts, window rollups, retention.

Every statement here is fixed SQL with bound values; nothing is assembled from user input.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from plummy.application.ports import Clock
from plummy.application.usage.model import MAX_ERROR_CODE_LENGTH, UsageEvent
from plummy.application.usage.retention import UsagePruned
from plummy.infrastructure.db.models import AIUsageEventModel, DocumentModel, KnowledgeBaseSourceModel

HOURLY_ROLLUP_RETENTION: Final = timedelta(days=8)
# One rollup at a time: a second refresh of the same window waits instead of doubling the rows.
_ROLLUP_LOCK: Final = 0x41_55_53_31  # "AUS1"

_ROLLUP_INSERT: Final = text(
    """
    INSERT INTO ai_usage_rollups (
        granularity, bucket_start, provider_id, provider_type, model_id, operation, status, error_code,
        assistant_id, user_id, knowledge_base_id,
        event_count, tokens_unknown_count, input_tokens, cached_input_tokens, cache_write_tokens,
        output_tokens, reasoning_tokens, compute_ms, estimated_cost, cached_savings,
        unpriced_input_tokens, unpriced_output_tokens
    )
    SELECT
        CAST(:granularity AS text), date_trunc(CAST(:granularity AS text), e.occurred_at, 'UTC') AS bucket,
        e.provider_id, e.provider_type, e.model_id, e.operation, e.status, e.error_code, e.assistant_id,
        e.user_id, e.knowledge_base_id,
        count(*),
        count(*) FILTER (WHERE e.tokens_unknown),
        coalesce(sum(e.input_tokens), 0),
        coalesce(sum(e.cached_input_tokens), 0),
        coalesce(sum(e.cache_write_tokens), 0),
        coalesce(sum(e.output_tokens), 0),
        coalesce(sum(e.reasoning_tokens), 0),
        coalesce(sum(e.compute_ms), 0),
        coalesce(sum(e.estimated_cost), 0),
        coalesce(sum(
            (p.input_per_mtok - coalesce(p.cached_input_per_mtok, p.input_per_mtok))
            * coalesce(e.cached_input_tokens, 0) / 1000000
        ), 0),
        coalesce(sum(e.input_tokens) FILTER (WHERE e.estimated_cost IS NULL), 0),
        coalesce(sum(e.output_tokens) FILTER (WHERE e.estimated_cost IS NULL), 0)
    FROM ai_usage_events e
    LEFT JOIN model_prices p ON p.id = e.price_id
    WHERE e.occurred_at >= :since AND e.occurred_at < :until
    GROUP BY bucket, e.provider_id, e.provider_type, e.model_id, e.operation, e.status, e.error_code,
        e.assistant_id, e.user_id, e.knowledge_base_id
    """
)


# Prices the given events (ADR-031 §4): the row valid at ``occurred_at``; exact before prefix (longest first)
# before any, then the highest tier the prompt reaches; an administrator's row before a built-in one. Missing
# part prices fall back to the input price; unknown tokens or no price leave the cost NULL. The runtime role
# may update exactly these three columns.
_PRICE_EVENTS: Final = text(
    """
    UPDATE ai_usage_events e
    SET price_id = c.price_id, estimated_cost = c.cost, cost_calculated_at = :now
    FROM (
        SELECT ev.id,
            CASE WHEN ev.tokens_unknown THEN NULL ELSE p.id END AS price_id,
            CASE WHEN ev.tokens_unknown OR p.id IS NULL THEN NULL ELSE (
                greatest(coalesce(ev.input_tokens, 0) - coalesce(ev.cached_input_tokens, 0)
                    - coalesce(ev.cache_write_tokens, 0), 0) * p.input_per_mtok
                + coalesce(ev.cached_input_tokens, 0) * coalesce(p.cached_input_per_mtok, p.input_per_mtok)
                + coalesce(ev.cache_write_tokens, 0) * coalesce(p.cache_write_per_mtok, p.input_per_mtok)
                + coalesce(ev.output_tokens, 0) * coalesce(p.output_per_mtok, p.input_per_mtok)
            ) / 1000000 END AS cost
        FROM ai_usage_events ev
        LEFT JOIN LATERAL (
            SELECT mp.id, mp.input_per_mtok, mp.cached_input_per_mtok, mp.cache_write_per_mtok,
                mp.output_per_mtok
            FROM model_prices mp
            WHERE mp.provider_type = ev.provider_type
                AND mp.effective_from <= ev.occurred_at
                AND (mp.effective_to IS NULL OR mp.effective_to > ev.occurred_at)
                AND mp.min_prompt_tokens <= coalesce(ev.input_tokens, 0)
                AND (mp.match = 'any' OR (mp.match = 'exact' AND mp.model_id = ev.model_id)
                    OR (mp.match = 'prefix' AND starts_with(ev.model_id, mp.model_id)))
            ORDER BY CASE mp.match WHEN 'exact' THEN 0 WHEN 'prefix' THEN 1 ELSE 2 END,
                char_length(mp.model_id) DESC, mp.min_prompt_tokens DESC, mp.effective_from DESC,
                (mp.source = 'admin') DESC
            LIMIT 1
        ) p ON true
        WHERE ev.id = ANY(CAST(:ids AS uuid[]))
    ) c
    WHERE e.id = c.id
    """
)


async def price_events(session: AsyncSession, ids: list[UUID], now: datetime) -> int:
    if not ids:
        return 0
    result = await session.execute(_PRICE_EVENTS, {"ids": ids, "now": now})
    return int(getattr(result, "rowcount", 0) or 0)


def _bounded(value: str | None, limit: int) -> str | None:
    return None if value is None else value[:limit]


class SqlUsageRecorder:
    """Writes one event per provider call in its own short transaction (ADR-031 §2)."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        self._sessions, self._clock = sessions, clock

    async def record(self, event: UsageEvent) -> UUID | None:
        usage, who = event.usage, event.attribution
        event_id = uuid.uuid4()
        async with self._sessions() as session:
            knowledge_base_id = who.knowledge_base_id
            if knowledge_base_id is None and who.document_id is not None:
                knowledge_base_id = await self._knowledge_base_of(session, who.document_id)
            statement = (
                insert(AIUsageEventModel)
                .values(
                    id=event_id,
                    occurred_at=event.occurred_at or self._clock.now(),
                    operation=event.operation.value,
                    status=event.status.value,
                    provider_id=event.provider_id,
                    provider_type=event.provider_type.value,
                    model_id=event.model_id[:200],
                    model_config_id=who.model_config_id,
                    embedding_profile_id=who.embedding_profile_id,
                    user_id=who.user_id,
                    assistant_id=who.assistant_id,
                    conversation_id=who.conversation_id,
                    knowledge_base_id=knowledge_base_id,
                    document_id=who.document_id,
                    job_id=who.job_id,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cached_input_tokens=usage.cached_input_tokens,
                    cache_write_tokens=usage.cache_write_tokens,
                    reasoning_tokens=usage.reasoning_tokens,
                    compute_ms=usage.compute_ms,
                    tokens_unknown=usage.tokens_unknown,
                    error_code=_bounded(event.error_code, MAX_ERROR_CODE_LENGTH),
                    provider_request_id=_bounded(usage.provider_request_id, 128),
                    idempotency_key=event.idempotency_key,
                )
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
                .returning(AIUsageEventModel.id)
            )
            stored = (await session.execute(statement)).scalar_one_or_none()
            if stored is not None:
                await price_events(session, [stored], self._clock.now())
            await session.commit()
        return stored

    @staticmethod
    async def _knowledge_base_of(session: AsyncSession, document_id: UUID) -> UUID | None:
        """A source belongs to one knowledge base (ADR-020 §6), so the document's is unambiguous."""
        return (
            await session.execute(
                select(KnowledgeBaseSourceModel.knowledge_base_id)
                .join(DocumentModel, DocumentModel.data_source_id == KnowledgeBaseSourceModel.data_source_id)
                .where(DocumentModel.id == document_id)
            )
        ).scalar_one_or_none()


@dataclass(frozen=True, slots=True)
class RollupReport:
    hourly_rows: int
    daily_rows: int


class SqlUsageRollups:
    """Rebuilds the sums of a window from the events: delete, then insert, under one lock (ADR-031 §3)."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        self._sessions, self._clock = sessions, clock

    async def refresh_recent(self) -> RollupReport:
        """Last two hours and last two days: chat events can be written up to a generation timeout late."""
        now = self._clock.now()
        hour = now.replace(minute=0, second=0, microsecond=0)
        day = hour.replace(hour=0)
        return await self.rebuild(
            hour - timedelta(hours=1), now + timedelta(hours=1), day - timedelta(days=1)
        )

    async def rebuild(self, hours_from: datetime, until: datetime, days_from: datetime) -> RollupReport:
        """Hour buckets from ``hours_from``, day buckets from ``days_from``, both up to ``until``."""
        async with self._sessions() as session:
            await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ROLLUP_LOCK})
            hourly = await self._window(session, "hour", hours_from, until)
            daily = await self._window(session, "day", days_from, until)
            await session.execute(
                text("DELETE FROM ai_usage_rollups WHERE granularity = 'hour' AND bucket_start < :cutoff"),
                {"cutoff": self._clock.now() - HOURLY_ROLLUP_RETENTION},
            )
            await session.commit()
        return RollupReport(hourly, daily)

    @staticmethod
    async def _window(session: AsyncSession, granularity: str, since: datetime, until: datetime) -> int:
        await session.execute(
            text(
                "DELETE FROM ai_usage_rollups WHERE granularity = :granularity "
                "AND bucket_start >= :since AND bucket_start < :until"
            ),
            {"granularity": granularity, "since": since, "until": until},
        )
        result = await session.execute(
            _ROLLUP_INSERT, {"granularity": granularity, "since": since, "until": until}
        )
        return int(getattr(result, "rowcount", 0) or 0)


class SqlUsageRetention:
    """``maintenance prune-usage`` (schema owner): events and daily sums past their retention, in batches."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], clock: Clock, *, batch: int = 5000
    ) -> None:
        self._sessions, self._clock, self._batch = sessions, clock, batch

    async def prune(
        self, events_retention: timedelta, rollups_retention: timedelta, *, dry_run: bool = False
    ) -> UsagePruned:
        now = self._clock.now()
        events_cutoff, rollups_cutoff = now - events_retention, now - rollups_retention
        if dry_run:
            async with self._sessions() as session:
                events = await self._count(session, "ai_usage_events", "occurred_at", events_cutoff)
                rollups = await self._count(session, "ai_usage_rollups", "bucket_start", rollups_cutoff)
            return UsagePruned(events_cutoff, rollups_cutoff, events, rollups, dry_run=True)
        events = await self._delete("ai_usage_events", "occurred_at", "id", events_cutoff)
        rollups = await self._delete("ai_usage_rollups", "bucket_start", "id", rollups_cutoff)
        return UsagePruned(events_cutoff, rollups_cutoff, events, rollups, dry_run=False)

    @staticmethod
    async def _count(session: AsyncSession, table: str, column: str, cutoff: datetime) -> int:
        statement = text(f"SELECT count(*) FROM {table} WHERE {column} < :cutoff")  # noqa: S608 - fixed names
        return int((await session.execute(statement, {"cutoff": cutoff})).scalar_one())

    async def _delete(self, table: str, column: str, key: str, cutoff: datetime) -> int:
        statement = text(
            f"DELETE FROM {table} WHERE {key} IN "  # noqa: S608 - fixed names
            f"(SELECT {key} FROM {table} WHERE {column} < :cutoff LIMIT :limit)"
        )
        deleted = 0
        while True:
            async with self._sessions() as session:
                result = await session.execute(statement, {"cutoff": cutoff, "limit": self._batch})
                await session.commit()
            removed = int(getattr(result, "rowcount", 0) or 0)
            deleted += removed
            if removed < self._batch:
                return deleted


class SqlUsageCosts:
    """Batch recalculation of estimated costs (ADR-031 §4), each batch its own transaction."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], clock: Clock, *, batch: int = 5000
    ) -> None:
        self._sessions, self._clock, self._batch = sessions, clock, batch
        self._rollups = SqlUsageRollups(sessions, clock)

    async def recalculate(
        self, since: datetime, until: datetime, *, after: UUID | None
    ) -> tuple[int, UUID | None]:
        async with self._sessions() as session:
            statement = (
                select(AIUsageEventModel.id)
                .where(AIUsageEventModel.occurred_at >= since, AIUsageEventModel.occurred_at < until)
                .order_by(AIUsageEventModel.id)
                .limit(self._batch)
            )
            if after is not None:
                statement = statement.where(AIUsageEventModel.id > after)
            ids = list((await session.scalars(statement)).all())
            await price_events(session, ids, self._clock.now())
            await session.commit()
        last = ids[-1] if len(ids) == self._batch else None
        return len(ids), last

    async def rebuild_rollups(self, since: datetime, until: datetime) -> None:
        kept = (self._clock.now() - HOURLY_ROLLUP_RETENTION).replace(minute=0, second=0, microsecond=0)
        hours_from = max(since, kept + timedelta(hours=1))  # whole hours only: a bucket is rebuilt whole
        await self._rollups.rebuild(hours_from, until, since)
