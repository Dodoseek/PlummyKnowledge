"""Usage statistics (ADR-031 §8) on PostgreSQL and Redis: the installation with ``usage.read`` and one's own
usage under ``/me/usage``.

Facts before today come from the daily rollups, today's from the events; billed amounts replace the estimate
only for providers with complete billing data and only when the question is about providers.
"""

from __future__ import annotations

import csv
import io
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from plummy.application.ai.ports import UsageReport
from plummy.application.usage.model import UsageAttribution, UsageEvent
from plummy.domain.ai import ProviderType
from plummy.domain.usage import UsageOperation, UsageStatus
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.usage import SqlUsageRecorder, SqlUsageRollups
from tests.integration.harness import ADMIN_NAME, Harness, running_auth_app
from tests.integration.rbac import activate, audit_actions, invite, setup_admin_client, token_from

pytestmark = pytest.mark.integration

MODEL = "stats-model"  # priced by the test: $1 per million input tokens, $2 per million output tokens
MILLION = 1_000_000


def today() -> date:
    return datetime.now(UTC).date()


def at(day: date, hour: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 30, tzinfo=UTC)


@dataclass
class Env:
    harness: Harness
    admin: httpx.AsyncClient
    member: httpx.AsyncClient
    admin_id: UUID
    member_id: UUID
    provider_id: UUID


async def _user_id(harness: Harness, email: str) -> UUID:
    [(user_id,)] = await harness.sql("SELECT id FROM users WHERE email = :email", email=email)
    return UUID(str(user_id))


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    async with running_auth_app(migrated_database_url, redis_url, tmp_path / "bootstrap") as harness:
        admin = await setup_admin_client(harness)
        created = await invite(admin, "member@example.com", roles=["member"])
        member = harness.new_client()
        assert (await activate(member, token_from(created["activation"]["url"]))).status_code == 200
        provider = await admin.post(
            "/api/v1/providers",
            json={
                "name": "OpenAI",
                "provider_type": "openai",
                "base_url": "https://1.1.1.1/v1",
                "api_key": "sk-proj-0123456789abcdefghij",
            },
        )
        assert provider.status_code == 201, provider.text
        price = await admin.post(
            "/api/v1/usage/prices",
            json={
                "provider_type": "openai",
                "model_id": MODEL,
                "input_per_mtok": "1",
                "output_per_mtok": "2",
                "effective_from": "2025-01-01T00:00:00Z",
            },
        )
        assert price.status_code == 201, price.text
        yield Env(
            harness,
            admin,
            member,
            await _user_id(harness, "admin@example.com"),
            await _user_id(harness, "member@example.com"),
            UUID(provider.json()["id"]),
        )
        await member.aclose()


async def record(
    env: Env,
    when: datetime,
    *,
    user: UUID | None = None,
    input_tokens: int | None = MILLION,
    output_tokens: int = 0,
    status: UsageStatus = UsageStatus.SUCCEEDED,
    model: str = MODEL,
    operation: UsageOperation = UsageOperation.CHAT_ANSWER,
) -> None:
    usage = UsageReport(
        input_tokens=input_tokens, output_tokens=output_tokens if input_tokens is not None else None
    )
    recorder = SqlUsageRecorder(env.harness.resources.session_factory, SystemClock())
    await recorder.record(
        UsageEvent(
            operation=operation,
            status=status,
            provider_id=env.provider_id,
            provider_type=ProviderType.OPENAI,
            model_id=model,
            usage=usage,
            attribution=UsageAttribution(user_id=user),
            occurred_at=when,
        )
    )


async def rollup(env: Env) -> None:
    """Daily sums of every day before today, as the 5-minute task keeps them."""
    now = datetime.now(UTC)
    start = now - timedelta(days=60)
    await SqlUsageRollups(env.harness.resources.session_factory, SystemClock()).rebuild(
        now - timedelta(days=7), now + timedelta(hours=1), start
    )


def problem(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    assert body["code"] == code, body
    return body


def query(**params: Any) -> dict[str, str]:
    return {key.rstrip("_"): str(value) for key, value in params.items()}


# --- summary ---------------------------------------------------------------------------------------------


async def test_summary_counts_rollups_and_todays_events(env: Env) -> None:
    yesterday, now = today() - timedelta(days=1), today()
    await record(env, at(yesterday), user=env.admin_id)
    await record(env, at(yesterday, 5), user=env.member_id, output_tokens=MILLION)
    await record(env, at(yesterday - timedelta(days=3)), user=env.admin_id)  # the previous period
    await record(env, at(now), user=env.member_id, input_tokens=None, status=UsageStatus.FAILED)
    await rollup(env)
    await record(env, at(now), user=env.admin_id)  # after the rollup: read from the events

    response = await env.admin.get(
        "/api/v1/usage/summary", params=query(from_=yesterday - timedelta(days=1), to=now)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    current = body["current"]
    assert (current["from"], current["to"]) == ((yesterday - timedelta(days=1)).isoformat(), now.isoformat())
    totals = current["totals"]
    assert (totals["requests"], totals["errors"], totals["tokens_unknown"]) == (4, 1, 1)
    assert totals["input_tokens"] == 3 * MILLION
    assert totals["output_tokens"] == MILLION
    assert Decimal(totals["cost_estimate"]) == Decimal(5)  # 3 x $1 input + $2 output
    assert (totals["cost_billed"], totals["cost_source"]) == (None, "estimate")
    assert isinstance(totals["cost_total"], str)
    previous = body["previous"]["totals"]
    assert (previous["requests"], Decimal(previous["cost_estimate"])) == (1, Decimal(1))
    completeness = body["completeness"]
    assert completeness["currency"] == "USD"
    assert completeness["tokens_unknown_share"] == 0.25
    assert completeness["billing"] == []


async def test_filters_narrow_the_facts(env: Env) -> None:
    await record(env, at(today()), user=env.admin_id)
    await record(env, at(today()), user=env.member_id)
    await record(env, at(today()), user=env.member_id, model="unpriced-model")

    async def requests(**params: Any) -> int:
        response = await env.admin.get("/api/v1/usage/summary", params=query(**params))
        assert response.status_code == 200, response.text
        value: int = response.json()["current"]["totals"]["requests"]
        return value

    assert await requests() == 3
    assert await requests(user_id=env.member_id) == 2
    assert await requests(user_id=f"{env.member_id},{env.admin_id}") == 3
    assert await requests(model_id="unpriced-model") == 1
    assert await requests(provider_type="ollama") == 0
    assert await requests(operation="document_embedding") == 0
    assert await requests(provider_id="00000000-0000-0000-0000-000000000000") == 0
    body = (await env.admin.get("/api/v1/usage/summary")).json()
    assert body["completeness"]["unpriced_token_share"] == pytest.approx(1 / 3, abs=1e-6)


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2026-13-01"},
        {"from": "2026-12-05", "to": "2026-12-01"},
        {"from": "2024-01-01", "to": "2026-01-01"},  # more than 400 days
        {"user_id": "not-a-uuid"},
        {"operation": "mining"},
        {"provider_type": "openai,unknown"},
        {"unknown": "1"},
        {"user_id": ""},
    ],
)
async def test_invalid_statistics_queries(env: Env, params: dict[str, str]) -> None:
    response = await env.admin.get("/api/v1/usage/summary", params=params)
    assert response.status_code == 422, response.text


async def test_statistics_need_usage_read(env: Env) -> None:
    for path in ("summary", "timeseries", "breakdown", "events", "export.csv", "reconciliation"):
        problem(await env.member.get(f"/api/v1/usage/{path}"), 403, "permission_denied")
    anonymous = env.harness.new_client()
    problem(await anonymous.get("/api/v1/usage/summary"), 401, "unauthenticated")
    problem(await anonymous.get("/api/v1/me/usage/summary"), 401, "unauthenticated")
    await anonymous.aclose()


# --- timeseries ------------------------------------------------------------------------------------------


async def test_timeseries_has_every_bucket_and_groups(env: Env) -> None:
    day = today() - timedelta(days=2)
    await record(env, at(day), user=env.admin_id)
    await record(env, at(today()), user=env.admin_id, model="other-model")
    await rollup(env)
    params = query(
        from_=day - timedelta(days=1), to=today(), interval="day", metrics="requests,cost_estimate"
    )
    response = await env.admin.get("/api/v1/usage/timeseries", params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["interval"], body["group_by"]) == ("day", None)
    [series] = body["series"]
    points = series["points"]
    assert len(points) == 4
    assert [point["values"]["requests"] for point in points] == [0, 1, 0, 1]
    assert points[1]["values"] == {"requests": 1, "cost_estimate": "1.000000000000"}
    assert points[1]["source"] == "estimate"

    grouped = await env.admin.get(
        "/api/v1/usage/timeseries", params={**params, "group_by": "model", "compare": "previous"}
    )
    body = grouped.json()
    assert sorted(series["group"] for series in body["series"]) == sorted([MODEL, "other-model"])
    assert body["previous"] is not None


async def test_timeseries_intervals(env: Env) -> None:
    await record(env, at(today(), 3), user=env.admin_id)
    auto = (await env.admin.get("/api/v1/usage/timeseries", params=query(from_=today(), to=today()))).json()
    assert auto["interval"] == "hour"
    assert len(auto["series"][0]["points"]) == 24
    assert auto["series"][0]["points"][3]["values"]["requests"] == 1
    month = await env.admin.get(
        "/api/v1/usage/timeseries", params=query(from_=today() - timedelta(days=200), to=today())
    )
    assert month.json()["interval"] == "week"
    problem(
        await env.admin.get(
            "/api/v1/usage/timeseries",
            params=query(from_=today() - timedelta(days=10), to=today(), interval="hour"),
        ),
        422,
        "invalid_query_parameter",
    )
    problem(
        await env.admin.get("/api/v1/usage/timeseries", params={"group_by": "user"}),
        422,
        "invalid_query_parameter",
    )


# --- breakdown -------------------------------------------------------------------------------------------


async def test_breakdown_top_rows_and_the_rest(env: Env) -> None:
    await record(env, at(today()), user=env.admin_id, output_tokens=MILLION)
    await record(env, at(today()), user=env.member_id)
    await record(env, at(today()))
    response = await env.admin.get("/api/v1/usage/breakdown", params={"group_by": "user", "limit": "1"})
    assert response.status_code == 200, response.text
    body = response.json()
    first, other = body["items"]
    assert (first["key"], first["label"], first["other"]) == (str(env.admin_id), ADMIN_NAME, False)
    assert Decimal(first["totals"]["cost_estimate"]) == Decimal(3)
    assert Decimal(first["month_cost"]) == Decimal(3)
    assert len(first["sparkline"]) == 30
    assert Decimal(first["sparkline"][-1]) == Decimal(3)
    assert other["other"] is True
    assert other["totals"]["requests"] == 2
    problem(
        await env.admin.get("/api/v1/usage/breakdown", params={"group_by": "user", "limit": "51"}),
        422,
        "invalid_query_parameter",
    )


# --- events and export -----------------------------------------------------------------------------------


async def test_events_are_listed_newest_first_with_a_cursor(env: Env) -> None:
    for hour in range(3):
        await record(env, at(today(), hour), user=env.admin_id)
    first = (await env.admin.get("/api/v1/usage/events", params={"limit": "2"})).json()
    assert len(first["items"]) == 2
    assert first["items"][0]["occurred_at"] > first["items"][1]["occurred_at"]
    assert first["items"][0]["estimated_cost"] == "1.000000000000"
    rest = (
        await env.admin.get("/api/v1/usage/events", params={"limit": "2", "cursor": first["next_cursor"]})
    ).json()
    assert len(rest["items"]) == 1
    assert rest["next_cursor"] is None


async def test_export_is_spreadsheet_safe_audited_and_limited(env: Env) -> None:
    await record(env, at(today()), user=env.admin_id, model="=HYPERLINK(evil)")
    response = await env.admin.get("/api/v1/usage/export.csv")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 1
    assert rows[0]["model_id"] == "'=HYPERLINK(evil)"
    assert "usage.exported" in await audit_actions(env.harness)
    for _ in range(4):
        assert (await env.admin.get("/api/v1/usage/export.csv")).status_code == 200
    problem(await env.admin.get("/api/v1/usage/export.csv"), 429, "rate_limited")


# --- billing ---------------------------------------------------------------------------------------------


async def bill(env: Env, day: date, amount: str, *, complete_until: date) -> None:
    await env.harness.sql(
        "INSERT INTO provider_billing_settings (provider_id, enabled, last_sync_status, data_complete_until) "
        "VALUES (:id, true, 'ok', :until) "
        "ON CONFLICT (provider_id) DO UPDATE SET data_complete_until = :until",
        id=env.provider_id,
        until=datetime(complete_until.year, complete_until.month, complete_until.day, tzinfo=UTC),
    )
    await env.harness.sql(
        "INSERT INTO provider_billing_costs (provider_id, day, line_item, amount, currency, fetched_at) "
        "VALUES (:id, :day, 'stats-model, input', :amount, 'USD', now())",
        id=env.provider_id,
        day=day,
        amount=Decimal(amount),
    )


async def test_billed_amounts_replace_the_estimate_for_complete_days(env: Env) -> None:
    yesterday = today() - timedelta(days=1)
    await record(env, at(yesterday), user=env.admin_id)
    await record(env, at(today()), user=env.admin_id)
    await rollup(env)
    await bill(env, yesterday, "0.80", complete_until=today())
    await bill(env, today(), "9", complete_until=today())  # today is not complete yet: ignored

    body = (await env.admin.get("/api/v1/usage/summary", params=query(from_=yesterday, to=today()))).json()
    totals = body["current"]["totals"]
    assert Decimal(totals["cost_estimate"]) == Decimal(2)
    assert Decimal(totals["cost_billed"]) == Decimal("0.80")
    assert Decimal(totals["cost_total"]) == Decimal("1.80")  # billed yesterday + estimated today
    assert totals["cost_source"] == "mixed"
    [state] = body["completeness"]["billing"]
    assert (state["provider_id"], state["scope"]) == (str(env.provider_id), "organization")

    series = (
        await env.admin.get(
            "/api/v1/usage/timeseries", params=query(from_=yesterday, to=today(), interval="day")
        )
    ).json()["series"][0]["points"]
    assert [point["source"] for point in series] == ["billed", "estimate"]
    assert series[0]["values"]["cost_total"] == "0.800000000000"

    # A question about users is not about providers: estimate only.
    by_user = (
        await env.admin.get(
            "/api/v1/usage/summary", params=query(from_=yesterday, to=today(), user_id=env.admin_id)
        )
    ).json()["current"]["totals"]
    assert (by_user["cost_billed"], by_user["cost_source"], Decimal(by_user["cost_total"])) == (
        None,
        "estimate",
        Decimal(2),
    )

    reconciliation = (
        await env.admin.get("/api/v1/usage/reconciliation", params=query(from_=yesterday, to=today()))
    ).json()["items"]
    assert [(row["day"], row["complete"]) for row in reconciliation] == [
        (yesterday.isoformat(), True),
        (today().isoformat(), False),
    ]
    assert Decimal(reconciliation[0]["difference"]) == Decimal("-0.2")


# --- one's own usage -------------------------------------------------------------------------------------


async def test_my_usage_shows_only_my_events(env: Env) -> None:
    await record(env, at(today()), user=env.member_id)
    await record(env, at(today()), user=env.admin_id, output_tokens=MILLION)
    mine = (await env.member.get("/api/v1/me/usage/summary")).json()
    assert mine["current"]["totals"]["requests"] == 1
    assert mine["completeness"]["billing"] == []
    series = (await env.member.get("/api/v1/me/usage/timeseries", params={"group_by": "model"})).json()
    assert [row["group"] for row in series["series"]] == [MODEL]
    breakdown = (await env.member.get("/api/v1/me/usage/breakdown")).json()
    assert breakdown["group_by"] == "assistant"
    assert sum(row["totals"]["requests"] for row in breakdown["items"]) == 1
    # Someone else's events are never reachable.
    problem(
        await env.member.get("/api/v1/me/usage/summary", params={"user_id": str(env.admin_id)}),
        422,
        "invalid_query_parameter",
    )
    problem(
        await env.member.get("/api/v1/me/usage/breakdown", params={"group_by": "user"}),
        422,
        "invalid_query_parameter",
    )
