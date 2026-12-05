"""The price list, the cost of an event and cost recalculation (ADR-031 §4, §5) on PostgreSQL and Redis.

An event is priced when it is written, with the price valid at its time; a price change closes the old row and
never rewrites history; a recalculation job prices the events of a period again and rebuilds their sums.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from plummy.application.ai.ports import UsageReport
from plummy.application.usage.model import UsageEvent
from plummy.application.usage.prices import RunRecalculation
from plummy.domain.ai import ProviderType
from plummy.domain.usage import RecalculationStatus, UsageOperation, UsageStatus
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.db.usage import SqlUsageCosts, SqlUsageRecorder, SqlUsageRollups
from tests.integration.harness import Harness, running_auth_app
from tests.integration.rbac import activate, invite, setup_admin_client, token_from

pytestmark = pytest.mark.integration

PRICES = "/api/v1/usage/prices"
AFTER_BUILTIN = datetime(2026, 12, 6, 12, tzinfo=UTC)  # the built-in prices start on 2026-12-05


@dataclass
class Env:
    harness: Harness
    admin: httpx.AsyncClient
    auditor: httpx.AsyncClient
    member: httpx.AsyncClient


async def signed_in(harness: Harness, admin: httpx.AsyncClient, email: str, role: str) -> httpx.AsyncClient:
    created = await invite(admin, email, roles=[role])
    client = harness.new_client()
    assert (await activate(client, token_from(created["activation"]["url"]))).status_code == 200
    return client


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    async with running_auth_app(migrated_database_url, redis_url, tmp_path / "bootstrap") as harness:
        admin = await setup_admin_client(harness)
        auditor = await signed_in(harness, admin, "auditor@example.com", "auditor")
        member = await signed_in(harness, admin, "member@example.com", "member")
        yield Env(harness, admin, auditor, member)
        await auditor.aclose()
        await member.aclose()


async def record(env: Env, **overrides: Any) -> UUID:
    values: dict[str, Any] = {
        "operation": UsageOperation.CHAT_ANSWER,
        "status": UsageStatus.SUCCEEDED,
        "provider_id": None,
        "provider_type": ProviderType.OPENAI,
        "model_id": "gpt-5-mini",
        "usage": UsageReport(input_tokens=1200, cached_input_tokens=1000, output_tokens=300),
        "occurred_at": AFTER_BUILTIN,
    }
    recorder = SqlUsageRecorder(env.harness.resources.session_factory, SystemClock())
    event_id = await recorder.record(UsageEvent(**(values | overrides)))
    assert event_id is not None
    return event_id


async def cost(env: Env, event_id: UUID) -> tuple[Decimal | None, bool]:
    [(estimated, priced)] = await env.harness.sql(
        "SELECT estimated_cost, price_id IS NOT NULL FROM ai_usage_events WHERE id = :id", id=event_id
    )
    return estimated, priced


def problem(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    assert body["code"] == code
    return body


# --- the cost of an event --------------------------------------------------------------------------------


async def test_an_event_is_priced_when_it_is_written(env: Env) -> None:
    # (1200 - 1000 cached) x 0.25 + 1000 x 0.025 + 300 x 2.00, per million tokens.
    assert await cost(env, await record(env)) == (Decimal("0.000675"), True)
    # Claude Haiku 5.5 above 100 000 prompt tokens: the long-context tier.
    long = await record(
        env,
        provider_type=ProviderType.ANTHROPIC,
        model_id="claude-haiku-5-5",
        usage=UsageReport(input_tokens=150_000, output_tokens=1000),
    )
    assert await cost(env, long) == (Decimal("0.0775"), True)
    short = await record(
        env,
        provider_type=ProviderType.ANTHROPIC,
        model_id="claude-haiku-5-5",
        usage=UsageReport(input_tokens=1000, cache_write_tokens=400, output_tokens=10),
    )
    assert await cost(env, short) == (Decimal("0.000115"), True)  # 600 x 0.10 + 400 x 0.125 + 10 x 0.50
    # Local models cost nothing by default; unknown tokens and unknown models stay without a cost.
    local = await record(env, provider_type=ProviderType.OLLAMA, model_id="qwen3:8b")
    assert await cost(env, local) == (Decimal(0), True)
    assert await cost(env, await record(env, usage=UsageReport())) == (None, False)
    assert await cost(env, await record(env, model_id="gpt-unknown")) == (None, False)
    # Before the built-in prices started there was no price.
    early = await record(env, occurred_at=datetime(2026, 1, 1, tzinfo=UTC))
    assert await cost(env, early) == (None, False)


# --- the price list --------------------------------------------------------------------------------------


async def test_the_price_list_is_read_with_usage_read(env: Env) -> None:
    response = await env.admin.get(PRICES)
    assert response.status_code == 200, response.text
    body = response.json()
    mini = next(item for item in body["items"] if item["model_id"] == "gpt-5-mini")
    assert mini["input_per_mtok"] == "0.250000"  # decimal strings, never floats
    assert mini["cached_input_per_mtok"] == "0.025000"
    assert mini["cache_write_per_mtok"] is None
    assert (mini["source"], mini["match"], mini["effective_to"]) == ("builtin", "exact", None)
    assert body["unpriced"] == []
    problem(await env.auditor.get(PRICES), 403, "permission_denied")
    problem(await env.member.get(PRICES), 403, "permission_denied")
    problem(await env.admin.get(PRICES, params={"model_id": "x"}), 422, "invalid_query_parameter")


async def test_models_without_a_price_are_listed(env: Env) -> None:
    await record(env, model_id="gpt-unknown", occurred_at=datetime.now(UTC) - timedelta(hours=3))
    await SqlUsageRollups(env.harness.resources.session_factory, SystemClock()).refresh_recent()
    [unpriced] = (await env.admin.get(PRICES)).json()["unpriced"]
    assert unpriced | {"last_seen_at": None} == {
        "provider_type": "openai",
        "model_id": "gpt-unknown",
        "events": 1,
        "input_tokens": 1200,
        "output_tokens": 300,
        "last_seen_at": None,
    }


async def test_a_price_change_closes_the_old_row_and_keeps_history(env: Env) -> None:
    created = await env.admin.post(
        PRICES,
        json={
            "provider_type": "openai_compatible",
            "model_id": "llama-",
            "match": "prefix",
            "input_per_mtok": "0.1",
            "output_per_mtok": "0.2",
            "effective_from": "2026-12-01T00:00:00Z",
        },
    )
    assert created.status_code == 201, created.text
    first = created.json()
    assert (first["source"], first["input_per_mtok"], first["cached_input_per_mtok"]) == (
        "admin",
        "0.100000",
        None,
    )
    before = await record(
        env, provider_type=ProviderType.OPENAI_COMPATIBLE, model_id="llama-3.3-70b", occurred_at=AFTER_BUILTIN
    )
    assert await cost(env, before) == (Decimal("0.00018"), True)  # (1200 x 0.1 + 300 x 0.2) / 1e6

    changed = await env.admin.patch(
        f"{PRICES}/{first['id']}",
        json={"input_per_mtok": "0.3", "output_per_mtok": "0.6", "effective_from": "2026-12-07T00:00:00Z"},
    )
    assert changed.status_code == 200, changed.text
    second = changed.json()
    assert second["id"] != first["id"]
    assert (second["effective_from"], second["match"], second["model_id"]) == (
        "2026-12-07T00:00:00Z",
        "prefix",
        "llama-",
    )
    history = (await env.admin.get(PRICES, params={"include_closed": "true"})).json()["items"]
    old = next(item for item in history if item["id"] == first["id"])
    assert old["effective_to"] == "2026-12-07T00:00:00Z"
    assert first["id"] not in {item["id"] for item in (await env.admin.get(PRICES)).json()["items"]}
    assert await cost(env, before) == (Decimal("0.00018"), True)  # the old event keeps its price
    after = await record(
        env,
        provider_type=ProviderType.OPENAI_COMPATIBLE,
        model_id="llama-3.3-70b",
        occurred_at=datetime(2026, 12, 8, tzinfo=UTC),
    )
    assert await cost(env, after) == (Decimal("0.00054"), True)

    problem(
        await env.admin.patch(f"{PRICES}/{first['id']}", json={"input_per_mtok": "1"}), 409, "price_closed"
    )
    problem(
        await env.admin.patch(
            f"{PRICES}/{second['id']}", json={"input_per_mtok": "1", "effective_from": "2026-12-07T00:00:00Z"}
        ),
        409,
        "price_conflict",
    )
    problem(
        await env.admin.post(
            PRICES,
            json={
                "provider_type": "openai_compatible",
                "model_id": "llama-",
                "match": "prefix",
                "input_per_mtok": "1",
                "effective_from": "2026-12-02T00:00:00Z",
            },
        ),
        409,
        "price_conflict",
    )
    missing = await env.admin.patch(f"{PRICES}/{UUID(int=1)}", json={"input_per_mtok": "1"})
    problem(missing, 404, "not_found")
    events = await env.harness.sql(
        "SELECT action, details FROM audit_logs WHERE action LIKE 'usage.price.%' ORDER BY created_at"
    )
    assert [action for action, _ in events] == ["usage.price.created", "usage.price.updated"]
    assert all("0.1" not in str(details) and "0.3" not in str(details) for _, details in events)


async def test_an_administrator_price_overrides_the_built_in_one(env: Env) -> None:
    created = await env.admin.post(
        PRICES,
        json={
            "provider_type": "openai",
            "model_id": "gpt-5-mini",
            "input_per_mtok": "0.5",
            "effective_from": "2026-12-06T00:00:00Z",
        },
    )
    assert created.status_code == 201, created.text
    # Every part falls back to the input price: 1500 tokens x 0.5.
    assert await cost(env, await record(env)) == (Decimal("0.00075"), True)
    early = await record(env, occurred_at=datetime(2026, 12, 5, 12, tzinfo=UTC))
    assert await cost(env, early) == (Decimal("0.000675"), True)  # the built-in price, closed at the change


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"input_per_mtok": "-1"}, "input_per_mtok"),
        ({"input_per_mtok": "0.0000001"}, "input_per_mtok"),
        ({"input_per_mtok": "1", "output_per_mtok": "2000000"}, "output_per_mtok"),
        ({"input_per_mtok": "1", "match": "any"}, "model_id"),
        ({"input_per_mtok": "1", "model_id": ""}, "model_id"),
        ({"input_per_mtok": "1", "min_prompt_tokens": -1}, "min_prompt_tokens"),
        ({"input_per_mtok": "1", "provider_type": "other"}, "provider_type"),
        ({"input_per_mtok": "1", "effective_from": "2026-12-01T00:00:00"}, "effective_from"),
        ({"input_per_mtok": "1", "unknown": 1}, "unknown"),
    ],
)
async def test_invalid_prices(env: Env, body: dict[str, Any], field: str) -> None:
    request = {"provider_type": "openai", "model_id": "custom"} | body
    response = await env.admin.post(PRICES, json=request)
    assert response.status_code == 422, response.text
    assert any(error["field"].endswith(field) for error in response.json()["errors"]), response.text


async def test_changing_prices_needs_providers_manage(env: Env) -> None:
    body = {"provider_type": "openai", "model_id": "x", "input_per_mtok": "1"}
    for client in (env.auditor, env.member):
        problem(await client.post(PRICES, json=body), 403, "permission_denied")
        problem(await client.post(f"{PRICES}/recalculate", json={"from": "2026-12-01", "to": "2026-12-02"}),
                403, "permission_denied")  # fmt: skip


# --- recalculation ---------------------------------------------------------------------------------------


async def test_a_recalculation_prices_the_period_again_and_rebuilds_its_sums(env: Env) -> None:
    now = datetime.now(UTC)
    event = await record(env, model_id="custom-model", occurred_at=now - timedelta(seconds=5))
    assert await cost(env, event) == (None, False)
    sessions = env.harness.resources.session_factory
    await SqlUsageRollups(sessions, SystemClock()).refresh_recent()
    created = await env.admin.post(
        PRICES,
        json={
            "provider_type": "openai",
            "model_id": "custom-model",
            "input_per_mtok": "1",
            "effective_from": (now - timedelta(days=2)).isoformat(),
        },
    )
    assert created.status_code == 201, created.text
    assert await cost(env, event) == (None, False)  # a new price changes nothing by itself

    day = now.date().isoformat()
    requested = await env.admin.post(f"{PRICES}/recalculate", json={"from": day, "to": day})
    assert requested.status_code == 202, requested.text
    job = requested.json()
    assert (job["type"], job["kind"], job["status"]) == ("usage", "cost_recalculation", "queued")
    problem(await env.admin.post(f"{PRICES}/recalculate", json={"from": day, "to": day}), 409,
            "usage_recalculation_running")  # fmt: skip

    uow = SqlAlchemyUnitOfWorkFactory(sessions)
    run = RunRecalculation(uow, SqlUsageCosts(sessions, SystemClock(), batch=1), SystemClock())
    assert await run.execute(UUID(job["id"])) is RecalculationStatus.SUCCEEDED
    assert await run.execute(UUID(job["id"])) is None  # a redelivered message does nothing
    assert await cost(env, event) == (Decimal("0.0015"), True)
    [(rolled,)] = await env.harness.sql(
        "SELECT sum(estimated_cost) FROM ai_usage_rollups "
        "WHERE granularity = 'day' AND model_id = 'custom-model'"
    )
    assert rolled == Decimal("0.0015")

    listed = (await env.admin.get("/api/v1/jobs", params={"type": "usage"})).json()["items"]
    assert [(item["id"], item["status"], item["events_updated"]) for item in listed] == [
        (job["id"], "succeeded", 1)
    ]
    fetched = await env.admin.get(f"/api/v1/jobs/usage/{job['id']}")
    assert fetched.json()["status"] == "succeeded"
    problem(await env.admin.post(f"/api/v1/jobs/usage/{job['id']}/retry"), 409, "job_not_retryable")
    problem(await env.admin.post(f"/api/v1/jobs/usage/{job['id']}/cancel"), 409, "job_not_cancellable")
    assert (await env.admin.get("/api/v1/jobs", params={"type": "usage", "status": "dead"})).json()[
        "items"
    ] == []
    problem(await env.admin.get(f"/api/v1/jobs/usage/{UUID(int=1)}"), 404, "not_found")
    [(details,)] = await env.harness.sql(
        "SELECT details FROM audit_logs WHERE action = 'usage.recalculate.requested'"
    )
    assert details == {"from": day, "to": day}


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"from": "2026-12-05", "to": "2026-12-01"}, "to"),
        ({"from": "2025-01-01", "to": "2026-12-01"}, "from"),
        ({"from": "2999-01-01", "to": "2999-01-02"}, "from"),
        ({"from": "2026-12-01"}, "to"),
    ],
)
async def test_invalid_recalculation_periods(env: Env, body: dict[str, Any], field: str) -> None:
    response = await env.admin.post(f"{PRICES}/recalculate", json=body)
    assert response.status_code == 422, response.text
    assert any(error["field"].endswith(field) for error in response.json()["errors"]), response.text
