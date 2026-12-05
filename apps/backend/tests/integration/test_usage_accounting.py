"""AI usage accounting storage (ADR-031 §3) on real PostgreSQL.

One event per provider call, written once (an idempotency key keeps a retried write from counting twice); the
services' runtime role may insert and read events and set only their cost; deleting what an event names keeps
the event; rollups are rebuilt by window without doubling; retention deletes only old rows, under the schema
owner, and is recorded in the audit log.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from plummy.application.ai.ports import UsageReport
from plummy.application.usage.model import UsageAttribution, UsageEvent
from plummy.application.usage.recording import record_usage
from plummy.application.usage.retention import PruneUsage
from plummy.cli.app import main
from plummy.composition import build_restore_services
from plummy.domain.ai import ProviderType
from plummy.domain.usage import UsageOperation, UsageStatus
from plummy.infrastructure.db.engine import create_session_factory
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.db.usage import SqlUsageRecorder, SqlUsageRetention, SqlUsageRollups
from tests.conftest import make_settings
from tests.integration.conftest import Migrator, runtime_role, runtime_url
from tests.integration.test_database_roles import denied, run

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 5, 12, 30, tzinfo=UTC)


class FixedClock:
    def __init__(self, now: datetime = NOW) -> None:
        self.current = now

    def now(self) -> datetime:
        return self.current


@pytest.fixture
async def owner(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def runtime(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    if runtime_role() is None:
        pytest.skip(
            "needs the runtime role of the dev stack (ADR-024): TEST_OWNER_DATABASE_URL and DATABASE_URL"
        )
    engine = create_async_engine(runtime_url(migrated_database_url))
    try:
        yield engine
    finally:
        await engine.dispose()


def recorder(engine: AsyncEngine) -> SqlUsageRecorder:
    return SqlUsageRecorder(create_session_factory(engine), FixedClock())


def event(**overrides: Any) -> UsageEvent:
    values: dict[str, Any] = {
        "operation": UsageOperation.CHAT_ANSWER,
        "status": UsageStatus.SUCCEEDED,
        "provider_id": None,
        "provider_type": ProviderType.OPENAI,
        "model_id": "gpt-5-mini",
        "usage": UsageReport(
            input_tokens=1200,
            output_tokens=300,
            cached_input_tokens=1000,
            reasoning_tokens=100,
            provider_request_id="req_1",
        ),
    }
    return UsageEvent(**(values | overrides))


async def insert_user(engine: AsyncEngine) -> UUID:
    user_id = uuid4()
    await run(
        engine,
        "INSERT INTO users (id, email, display_name) VALUES (CAST(:id AS uuid), :email, 'U')",
        id=str(user_id),
        email=f"{user_id.hex}@example.com",
    )
    return user_id


async def insert_event(
    engine: AsyncEngine,
    occurred_at: datetime,
    *,
    model: str = "gpt-5-mini",
    input_tokens: int | None = 100,
    cached: int | None = 0,
    output_tokens: int | None = 10,
    cost: str | None = None,
    status: str = "succeeded",
) -> None:
    await run(
        engine,
        "INSERT INTO ai_usage_events (id, occurred_at, operation, status, provider_type, model_id, "
        "input_tokens, cached_input_tokens, output_tokens, tokens_unknown, estimated_cost, price_id, "
        "currency) "
        "VALUES (gen_random_uuid(), :at, 'chat_answer', :status, 'openai', :model, :input, :cached, :output, "
        ":unknown, CAST(:cost AS numeric), CASE WHEN CAST(:cost AS numeric) IS NULL THEN NULL ELSE "
        "(SELECT id FROM model_prices WHERE provider_type = 'openai' AND model_id = :model) END, 'USD')",
        at=occurred_at,
        status=status,
        model=model,
        input=input_tokens,
        cached=cached,
        output=output_tokens,
        unknown=input_tokens is None and output_tokens is None,
        cost=cost,
    )


# --- the migration ---------------------------------------------------------------------------------------


async def test_the_migration_seeds_prices_and_the_permission_and_downgrades(
    migrator: Migrator, database_url: str
) -> None:
    await migrator.upgrade()
    engine = create_async_engine(database_url)
    try:
        prices = await run(
            engine,
            "SELECT provider_type, model_id, min_prompt_tokens, input_per_mtok, cached_input_per_mtok, "
            "cache_write_per_mtok, output_per_mtok, currency, source FROM model_prices "
            "WHERE model_id IN ('gpt-5-mini', 'claude-haiku-5-5') ORDER BY model_id, min_prompt_tokens",
        )
        assert prices == [
            ("anthropic", "claude-haiku-5-5", 0, Decimal("0.1"), Decimal("0.01"), Decimal("0.125"),
             Decimal("0.5"), "USD", "builtin"),
            ("anthropic", "claude-haiku-5-5", 100001, Decimal("0.5"), Decimal("0.05"), Decimal("0.625"),
             Decimal("2.5"), "USD", "builtin"),
            ("openai", "gpt-5-mini", 0, Decimal("0.25"), Decimal("0.025"), None, Decimal("2"), "USD",
             "builtin"),
        ]  # fmt: skip
        [(local,)] = await run(
            engine, "SELECT input_per_mtok FROM model_prices WHERE provider_type = 'ollama' AND match = 'any'"
        )
        assert local == 0
        granted = await run(
            engine,
            "SELECT r.key FROM role_permissions rp JOIN roles r ON r.id = rp.role_id "
            "JOIN permissions p ON p.id = rp.permission_id WHERE p.key = 'usage.read'",
        )
        assert granted == [("admin",)]  # Administrator only (ADR-031 §7)

        await migrator.downgrade("0022")
        tables = await run(
            engine,
            "SELECT count(*) FROM information_schema.tables WHERE table_name IN "
            "('ai_usage_events', 'ai_usage_rollups', 'model_prices')",
        )
        assert tables == [(0,)]
        assert await run(engine, "SELECT count(*) FROM permissions WHERE key = 'usage.read'") == [(0,)]
        await migrator.upgrade()
        assert await run(engine, "SELECT count(*) FROM permissions WHERE key = 'usage.read'") == [(1,)]
    finally:
        await engine.dispose()


# --- recording -------------------------------------------------------------------------------------------


async def test_an_event_keeps_the_providers_counters_and_is_written_once(
    owner: AsyncEngine, migrated_database_url: str
) -> None:
    engine = owner
    if runtime_role() is not None:  # the services write as the runtime role
        engine = create_async_engine(runtime_url(migrated_database_url))
    try:
        user_id = await insert_user(owner)
        stored = recorder(engine)
        first = await stored.record(
            event(idempotency_key="chat_answer:1", attribution=UsageAttribution(user_id=user_id))
        )
        again = await stored.record(event(idempotency_key="chat_answer:1", usage=UsageReport(input_tokens=1)))
        assert first is not None
        assert again is None  # the same call is never counted twice
        [row] = await run(
            owner,
            "SELECT id, occurred_at, operation, status, provider_type, model_id, user_id, input_tokens, "
            "output_tokens, cached_input_tokens, cache_write_tokens, reasoning_tokens, compute_ms, "
            "tokens_unknown, provider_request_id, estimated_cost, currency FROM ai_usage_events",
        )
        assert tuple(row) == (
            first, NOW, "chat_answer", "succeeded", "openai", "gpt-5-mini", user_id, 1200, 300, 1000, None,
            100, None, False, "req_1", Decimal("0.000675"), "USD",
        )  # fmt: skip

        # Without a key every call is its own event; unknown counters stay NULL, not zero.
        local = event(
            provider_type=ProviderType.OLLAMA,
            model_id="m" * 300,
            usage=UsageReport(compute_ms=1234),
            status=UsageStatus.FAILED,
            error_code="provider_timeout" + "x" * 100,
        )
        assert await stored.record(local) is not None
        assert await stored.record(local) is not None
        rows = await run(
            owner,
            "SELECT length(model_id), input_tokens, output_tokens, compute_ms, tokens_unknown, "
            "length(error_code) FROM ai_usage_events WHERE provider_type = 'ollama'",
        )
        assert rows == [(200, None, None, 1234, True, 64)] * 2
    finally:
        if engine is not owner:
            await engine.dispose()


async def test_a_failed_write_never_breaks_the_call(owner: AsyncEngine) -> None:
    await run(owner, "ALTER TABLE ai_usage_events RENAME TO ai_usage_events_gone")
    try:
        assert await record_usage(recorder(owner), event()) is None
    finally:
        await run(owner, "ALTER TABLE ai_usage_events_gone RENAME TO ai_usage_events")


async def test_the_runtime_role_cannot_rewrite_usage_facts(owner: AsyncEngine, runtime: AsyncEngine) -> None:
    event_id = await recorder(runtime).record(event())
    assert event_id is not None
    assert await denied(runtime, "UPDATE ai_usage_events SET input_tokens = 1")
    assert await denied(runtime, "UPDATE ai_usage_events SET occurred_at = now() - interval '1 year'")
    assert await denied(runtime, "DELETE FROM ai_usage_events")
    assert await denied(runtime, "TRUNCATE ai_usage_events")
    # Only the cost may be (re)calculated (ADR-031 §4).
    await run(
        runtime,
        "UPDATE ai_usage_events SET estimated_cost = 0.000781250000, cost_calculated_at = now(), "
        "price_id = (SELECT id FROM model_prices WHERE model_id = 'gpt-5-mini')",
    )
    assert await run(owner, "SELECT estimated_cost, input_tokens FROM ai_usage_events") == [
        (Decimal("0.000781250000"), 1200)
    ]


async def test_deleting_what_an_event_names_keeps_the_event(owner: AsyncEngine, runtime: AsyncEngine) -> None:
    user_id = await insert_user(owner)
    await recorder(runtime).record(event(attribution=UsageAttribution(user_id=user_id)))
    await run(runtime, "DELETE FROM users WHERE id = :id", id=user_id)  # ON DELETE SET NULL as the owner
    assert await run(owner, "SELECT user_id, input_tokens FROM ai_usage_events") == [(None, 1200)]


# --- rollups ---------------------------------------------------------------------------------------------


async def rollups(engine: AsyncEngine, granularity: str) -> list[Any]:
    return await run(
        engine,
        "SELECT bucket_start, status, event_count, tokens_unknown_count, input_tokens, cached_input_tokens, "
        "output_tokens, estimated_cost, cached_savings, unpriced_input_tokens, unpriced_output_tokens "
        "FROM ai_usage_rollups WHERE granularity = :granularity ORDER BY bucket_start, status",
        granularity=granularity,
    )


async def test_rollups_sum_each_window_and_a_rebuild_does_not_double(owner: AsyncEngine) -> None:
    hour = NOW.replace(minute=0)
    await insert_event(owner, hour + timedelta(minutes=5), input_tokens=1000, cached=800, cost="0.00012")
    await insert_event(owner, hour + timedelta(minutes=20), input_tokens=200, cost="0.00003")
    await insert_event(
        owner,
        hour - timedelta(minutes=10),
        output_tokens=None,
        input_tokens=None,
        cached=None,
        status="failed",
    )
    await insert_event(owner, hour - timedelta(days=1))  # unpriced, yesterday
    clock = FixedClock()
    sums = SqlUsageRollups(create_session_factory(owner), clock)

    report = await sums.refresh_recent()
    again = await sums.refresh_recent()
    assert report == again
    saved = Decimal("0.225") * 800 / 1_000_000  # (input - cached input price) per cached token
    assert await rollups(owner, "hour") == [
        (hour - timedelta(hours=1), "failed", 1, 1, 0, 0, 0, Decimal(0), Decimal(0), 0, 0),
        (hour, "succeeded", 2, 0, 1200, 800, 20, Decimal("0.00015"), saved, 0, 0),
    ]
    day = hour.replace(hour=0)
    assert await rollups(owner, "day") == [
        (day - timedelta(days=1), "succeeded", 1, 0, 100, 0, 10, Decimal(0), Decimal(0), 100, 10),
        (day, "failed", 1, 1, 0, 0, 0, Decimal(0), Decimal(0), 0, 0),
        (day, "succeeded", 2, 0, 1200, 800, 20, Decimal("0.00015"), saved, 0, 0),
    ]

    # Hourly sums are kept for eight days; daily sums stay for the charts.
    clock.current = NOW + timedelta(days=9)
    await sums.refresh_recent()
    assert await rollups(owner, "hour") == []
    assert len(await rollups(owner, "day")) == 3


# --- retention -------------------------------------------------------------------------------------------


def prune(engine: AsyncEngine, *, batch: int = 2) -> PruneUsage:
    sessions = create_session_factory(engine)
    return PruneUsage(
        SqlAlchemyUnitOfWorkFactory(sessions), SqlUsageRetention(sessions, FixedClock(), batch=batch)
    )


async def test_prune_usage_deletes_only_old_rows_and_records_the_run(owner: AsyncEngine) -> None:
    for days in (401, 402, 500):
        await insert_event(owner, NOW - timedelta(days=days))
    await insert_event(owner, NOW - timedelta(days=399))
    await SqlUsageRollups(create_session_factory(owner), FixedClock()).rebuild(
        NOW - timedelta(days=2000), NOW, NOW - timedelta(days=2000)
    )
    await run(owner, "DELETE FROM ai_usage_rollups WHERE granularity = 'hour'")
    await run(
        owner,
        "UPDATE ai_usage_rollups SET bucket_start = bucket_start - interval '1500 days' "
        "WHERE bucket_start < :cutoff",
        cutoff=NOW - timedelta(days=450),
    )  # the 500-day-old sum is now past five years

    dry = await prune(owner).execute(timedelta(days=400), timedelta(days=1830), dry_run=True)
    assert (dry.events, dry.rollups, dry.dry_run) == (3, 1, True)
    assert await run(owner, "SELECT count(*) FROM ai_usage_events") == [(4,)]
    assert await run(owner, "SELECT count(*) FROM audit_logs WHERE action = 'maintenance.usage_pruned'") == [
        (0,)
    ]

    report = await prune(owner, batch=2).execute(timedelta(days=400), timedelta(days=1830))
    assert (report.events, report.rollups) == (3, 1)
    assert await run(owner, "SELECT count(*) FROM ai_usage_events") == [(1,)]
    assert await run(owner, "SELECT count(*) FROM ai_usage_rollups") == [(3,)]  # history beyond the events
    [(details,)] = await run(
        owner, "SELECT details FROM audit_logs WHERE action = 'maintenance.usage_pruned'"
    )
    assert details == {
        "events_cutoff": report.events_cutoff.isoformat(),
        "rollups_cutoff": report.rollups_cutoff.isoformat(),
        "events_deleted": 3,
        "rollups_deleted": 1,
    }
    with pytest.raises(ValueError, match="positive"):
        await prune(owner).execute(timedelta(0), timedelta(days=1))


async def test_prune_usage_is_refused_under_the_runtime_role(
    owner: AsyncEngine, runtime: AsyncEngine
) -> None:
    await insert_event(owner, NOW - timedelta(days=500))
    with pytest.raises(DBAPIError):
        await prune(runtime).execute(timedelta(days=400), timedelta(days=1830))
    assert await run(owner, "SELECT count(*) FROM ai_usage_events") == [(1,)]


def cli(settings: Any, *argv: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(
        list(argv), maintenance_factory=build_restore_services, settings=settings, stdout=out, stderr=err
    )
    return code, err.getvalue()


async def test_the_prune_usage_command(
    owner: AsyncEngine, runtime: AsyncEngine, migrated_database_url: str
) -> None:
    await insert_event(owner, datetime.now(UTC) - timedelta(days=500))
    as_owner = make_settings(database_url=migrated_database_url, usage_events_retention_days=400)
    as_runtime = make_settings(database_url=runtime_url(migrated_database_url))

    code, err = await asyncio.to_thread(cli, as_runtime, "maintenance", "prune-usage")
    assert code == 1
    assert "migrate container" in err
    code, err = await asyncio.to_thread(cli, as_owner, "maintenance", "prune-usage", "--dry-run")
    assert (code, "(400 days): 1 would be deleted" in err, "(1830 days): 0 would be deleted" in err) == (
        0,
        True,
        True,
    )
    code, err = await asyncio.to_thread(cli, as_owner, "maintenance", "prune-usage")
    assert (code, "(400 days): 1 deleted" in err) == (0, True)
    assert await run(owner, "SELECT count(*) FROM ai_usage_events") == [(0,)]
