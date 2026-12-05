"""Billing settings and the billing sync (ADR-031 §6) on PostgreSQL and Redis.

The admin key is write-only and stored encrypted; a sync rewrites the days of its window; provider failures
leave a typed code and count up; only a manual sync is audited, without amounts. The provider side is a fake
gateway here; the wire formats are covered by ``tests/contract/test_billing_providers.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from plummy.application.notifications import Notifier
from plummy.application.security import SecurityContext
from plummy.application.usage.billing import (
    BillingClient,
    BillingError,
    BillingReport,
    RunBillingSync,
    ScheduleBillingSyncs,
    TestBilling,
)
from plummy.domain.ai import ProviderType
from plummy.domain.billing import BillingCost, BillingErrorCode, BillingStatus
from plummy.domain.identity import Permission
from plummy.domain.mail import MailTemplate
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.redis.rate_limiter import RedisRateLimiter
from tests.integration.harness import Harness, running_auth_app
from tests.integration.rbac import activate, audit_actions, invite, setup_admin_client, token_from
from tests.integration.test_usage_limits_api import Letters

pytestmark = pytest.mark.integration

ADMIN_KEY = "sk-admin-abcdefghijklmnopqrstuvwxyz0123456789"  # fake test value; secret-scan: allow
OTHER_KEY = "sk-admin-zyxwvutsrqponmlkjihgfedcba9876543210"  # fake test value; secret-scan: allow
NOW = datetime(2026, 12, 5, 12, 30, tzinfo=UTC)
TODAY = NOW.date()


class FixedClock:
    def __init__(self, now: datetime = NOW) -> None:
        self.current = now

    def now(self) -> datetime:
        return self.current


@dataclass
class FakeBilling:
    """Answers with ``costs`` or raises ``error``; records the calls (never the key itself)."""

    costs: list[BillingCost] = field(default_factory=list)
    error: BillingErrorCode | None = None
    complete: datetime | None = None
    calls: list[tuple[date, date, str | None]] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)

    async def fetch_costs(
        self, key: SecretValue, day_from: date, day_to: date, scope_filter: str | None
    ) -> BillingReport:
        self.calls.append((day_from, day_to, scope_filter))
        self.keys.append(key.reveal())
        if self.error is not None:
            raise BillingError(self.error)
        return BillingReport(tuple(self.costs), self.complete)


@dataclass
class FakeGateway:
    billing: FakeBilling

    def client(self, provider_type: ProviderType) -> BillingClient | None:
        return self.billing if provider_type in (ProviderType.OPENAI, ProviderType.ANTHROPIC) else None


@dataclass
class Env:
    harness: Harness
    admin: httpx.AsyncClient
    member: httpx.AsyncClient
    fake: FakeBilling
    clock: FixedClock

    @property
    def uow(self) -> SqlAlchemyUnitOfWorkFactory:
        return SqlAlchemyUnitOfWorkFactory(self.harness.resources.session_factory)

    def sync(self) -> RunBillingSync:
        return RunBillingSync(self.uow, self.clock, self.harness.resources.secrets, FakeGateway(self.fake))


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    async with running_auth_app(migrated_database_url, redis_url, tmp_path / "bootstrap") as harness:
        admin = await setup_admin_client(harness)
        created = await invite(admin, "member@example.com", roles=["member"])
        member = harness.new_client()
        assert (await activate(member, token_from(created["activation"]["url"]))).status_code == 200
        yield Env(harness, admin, member, FakeBilling(), FixedClock())
        await member.aclose()


async def provider(env: Env, provider_type: str = "openai", name: str = "OpenAI") -> str:
    body: dict[str, Any] = {"name": name, "provider_type": provider_type}
    if provider_type in ("openai", "anthropic"):
        body |= {"base_url": "https://1.1.1.1/v1", "api_key": "sk-proj-0123456789abcdefghij"}
    else:
        body |= {"base_url": "https://1.1.1.1"}
    response = await env.admin.post("/api/v1/providers", json=body)
    assert response.status_code == 201, response.text
    provider_id: str = response.json()["id"]
    return provider_id


def billing(provider_id: str) -> str:
    return f"/api/v1/providers/{provider_id}/billing"


def problem(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    assert body["code"] == code, body
    return body


async def costs(env: Env, provider_id: str) -> list[tuple[Any, ...]]:
    return [
        tuple(row)
        for row in await env.harness.sql(
            "SELECT day, line_item, token_type, scope, amount FROM provider_billing_costs "
            "WHERE provider_id = :id ORDER BY day, line_item",
            id=UUID(provider_id),
        )
    ]


def manager_context() -> SecurityContext:
    return SecurityContext(
        user_id=uuid4(),
        session_id=uuid4(),
        email="admin@example.com",
        display_name="Admin",
        roles=frozenset({"admin"}),
        permissions=frozenset({Permission.PROVIDERS_MANAGE.value}),
        session_expires_at=NOW + timedelta(hours=1),
        session_idle_expires_at=NOW + timedelta(hours=1),
    )


# --- settings --------------------------------------------------------------------------------------------


async def test_billing_settings_keep_the_admin_key_write_only(env: Env) -> None:
    provider_id = await provider(env)
    empty = (await env.admin.get(billing(provider_id))).json()
    assert empty["supported"] is True
    assert (empty["configured"], empty["key_configured"], empty["scope"]) == (False, False, "organization")

    # The first PUT needs the key.
    problem(
        await env.admin.put(billing(provider_id), json={"scope_filter": "proj_1"}), 422, "validation_error"
    )
    response = await env.admin.put(
        billing(provider_id), json={"admin_key": ADMIN_KEY, "scope_filter": "proj_1"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["configured"], body["key_configured"], body["enabled"]) == (True, True, True)
    assert (body["scope_filter"], body["scope"]) == ("proj_1", "project:proj_1")
    assert ADMIN_KEY not in response.text
    assert "admin_key" not in body
    assert ADMIN_KEY not in (await env.admin.get(billing(provider_id))).text

    [(kind, ciphertext)] = await env.harness.sql(
        "SELECT s.kind, s.ciphertext FROM provider_billing_settings b "
        "JOIN secret_references s ON s.id = b.admin_key_secret_id"
    )
    assert kind == "billing_admin_key"
    assert ADMIN_KEY.encode() not in bytes(ciphertext)

    # Later calls change one field at a time; the key stays.
    off = await env.admin.put(billing(provider_id), json={"enabled": False})
    assert (off.json()["enabled"], off.json()["key_configured"], off.json()["scope_filter"]) == (
        False,
        True,
        "proj_1",
    )
    whole = await env.admin.put(billing(provider_id), json={"scope_filter": None})
    assert whole.json()["scope"] == "organization"
    assert (await env.admin.put(billing(provider_id), json={"admin_key": OTHER_KEY})).status_code == 200

    actions = await audit_actions(env.harness)
    assert actions.count("provider.billing.key_set") == 2
    assert actions.count("provider.billing.updated") == 3  # the scope on creation, then two changes
    details = await env.harness.sql(
        "SELECT details::text FROM audit_logs WHERE action LIKE 'provider.billing.%'"
    )
    assert all(ADMIN_KEY not in row[0] and OTHER_KEY not in row[0] for row in details)


async def test_removing_billing_deletes_the_key_but_keeps_billed_amounts(env: Env) -> None:
    provider_id = await provider(env)
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY})
    env.fake.costs = [BillingCost(TODAY, "gpt-5-mini, input", Decimal("1.5"), "gpt-5-mini", "input")]
    await env.sync().execute(UUID(provider_id), requested_by=None)

    response = await env.admin.delete(billing(provider_id))
    assert response.status_code == 204
    assert (await env.admin.get(billing(provider_id))).json()["configured"] is False
    assert await env.harness.sql("SELECT 1 FROM secret_references WHERE kind = 'billing_admin_key'") == []
    assert len(await costs(env, provider_id)) == 1
    assert "provider.billing.removed" in await audit_actions(env.harness)
    assert (await env.admin.delete(billing(provider_id))).status_code == 204  # idempotent


@pytest.mark.parametrize(
    "body",
    [
        {"admin_key": ""},
        {"admin_key": " sk-admin-padded "},
        {"admin_key": ADMIN_KEY, "scope_filter": "proj 1; DROP"},
        {"admin_key": ADMIN_KEY, "scope_filter": "x" * 201},
        {"admin_key": ADMIN_KEY, "unknown": 1},
    ],
)
async def test_invalid_billing_input(env: Env, body: dict[str, Any]) -> None:
    provider_id = await provider(env)
    problem(await env.admin.put(billing(provider_id), json=body), 422, "validation_error")


async def test_local_providers_have_no_billing_api(env: Env) -> None:
    provider_id = await provider(env, "ollama", "Local")
    assert (await env.admin.get(billing(provider_id))).json()["supported"] is False
    problem(
        await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY}), 409, "billing_not_supported"
    )
    problem(await env.admin.post(billing(provider_id) + "/sync"), 409, "billing_not_supported")


async def test_billing_permissions_and_unknown_providers(env: Env) -> None:
    provider_id = await provider(env)
    for method, suffix, body in (
        ("GET", "", None),
        ("PUT", "", {"admin_key": ADMIN_KEY}),
        ("DELETE", "", None),
        ("POST", "/test", None),
        ("POST", "/sync", None),
    ):
        response = await env.member.request(method, billing(provider_id) + suffix, json=body)
        problem(response, 403, "permission_denied")
    unknown = "00000000-0000-0000-0000-000000000000"
    problem(await env.admin.get(billing(unknown)), 404, "not_found")
    problem(await env.admin.put(billing(unknown), json={"admin_key": ADMIN_KEY}), 404, "not_found")


async def test_sync_and_test_need_a_configured_key(env: Env) -> None:
    provider_id = await provider(env)
    problem(await env.admin.post(billing(provider_id) + "/sync"), 409, "billing_not_configured")
    problem(await env.admin.post(billing(provider_id) + "/test"), 409, "billing_not_configured")
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY, "enabled": False})
    problem(await env.admin.post(billing(provider_id) + "/sync"), 409, "billing_not_configured")


async def test_manual_sync_is_queued_at_most_every_five_minutes(env: Env) -> None:
    provider_id = await provider(env)
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY})
    first = await env.admin.post(billing(provider_id) + "/sync")
    assert (first.status_code, first.json()) == (202, {"status": "queued"})
    problem(await env.admin.post(billing(provider_id) + "/sync"), 429, "rate_limited")


async def test_key_test_reports_only_a_typed_code(env: Env) -> None:
    provider_id = await provider(env)
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY})
    resources = env.harness.resources
    context = manager_context()
    limiter = RedisRateLimiter(resources.redis)
    test = TestBilling(env.uow, env.clock, resources.secrets, FakeGateway(env.fake), limiter)
    ok = await test.execute(context, UUID(provider_id))
    assert (ok.status, ok.error_code) == (BillingStatus.OK, None)
    assert env.fake.keys == [ADMIN_KEY]  # decrypted only at the point of use
    env.fake.error = BillingErrorCode.FORBIDDEN
    failed = await test.execute(context, UUID(provider_id))
    assert (failed.status, failed.error_code) == (BillingStatus.FAILED, "billing_forbidden")


# --- the sync -------------------------------------------------------------------------------------------


async def test_a_sync_rewrites_the_days_of_its_window(env: Env) -> None:
    provider_id = await provider(env)
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY, "scope_filter": "proj_1"})
    old = TODAY - timedelta(days=10)
    env.fake.costs = [
        BillingCost(old, "gpt-5, input", Decimal("9"), "gpt-5", "input", "proj_1"),
        BillingCost(TODAY, "gpt-5-mini, input", Decimal("0.000000140000"), "gpt-5-mini", "input", "proj_1"),
        BillingCost(
            TODAY - timedelta(days=1), "gpt-5-mini, output", Decimal("2"), "gpt-5-mini", "output", "proj_1"
        ),
    ]
    env.fake.complete = datetime(2026, 12, 5, tzinfo=UTC)
    result = await env.sync().execute(UUID(provider_id), requested_by=None)
    assert (result.status, result.lines) == (BillingStatus.OK, 2)  # the day outside the window is dropped
    assert env.fake.calls == [(TODAY - timedelta(days=2), TODAY + timedelta(days=1), "proj_1")]
    assert await costs(env, provider_id) == [
        (TODAY - timedelta(days=1), "gpt-5-mini, output", "output", "proj_1", Decimal("2.000000000000")),
        (TODAY, "gpt-5-mini, input", "input", "proj_1", Decimal("1.40000E-7")),
    ]
    state = (await env.admin.get(billing(provider_id))).json()
    assert (state["last_sync_status"], state["last_error_code"]) == ("ok", None)
    assert state["data_complete_until"] == "2026-12-05T00:00:00Z"

    # The provider revised yesterday and dropped today's line: the window is replaced, not merged.
    env.fake.costs = [
        BillingCost(
            TODAY - timedelta(days=1), "gpt-5-mini, output", Decimal("3"), "gpt-5-mini", "output", "proj_1"
        )
    ]
    await env.sync().execute(UUID(provider_id), requested_by=None)
    assert await costs(env, provider_id) == [
        (TODAY - timedelta(days=1), "gpt-5-mini, output", "output", "proj_1", Decimal("3.000000000000"))
    ]
    # Scheduled syncs are not audited.
    assert "provider.billing.synced" not in await audit_actions(env.harness)


async def test_failures_keep_the_data_and_count_up(env: Env) -> None:
    provider_id = await provider(env, "anthropic", "Anthropic")
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY})
    env.fake.costs = [BillingCost(TODAY, "claude-opus-5-5", Decimal("4"), "claude-opus-5-5", "output_tokens")]
    await env.sync().execute(UUID(provider_id), requested_by=None)
    assert env.fake.calls[0][0] == TODAY - timedelta(days=7)  # Anthropic revises a week back

    env.fake.error = BillingErrorCode.KEY_INVALID
    for expected in (1, 2, 3):
        result = await env.sync().execute(UUID(provider_id), requested_by=None)
        assert (result.status, result.error_code, result.failures) == (
            BillingStatus.FAILED,
            "billing_key_invalid",
            expected,
        )
    assert len(await costs(env, provider_id)) == 1
    state = (await env.admin.get(billing(provider_id))).json()
    assert (state["last_sync_status"], state["last_error_code"], state["consecutive_failures"]) == (
        "failed",
        "billing_key_invalid",
        3,
    )
    # A new key starts over.
    reset = (await env.admin.put(billing(provider_id), json={"admin_key": OTHER_KEY})).json()
    assert (reset["consecutive_failures"], reset["last_sync_status"]) == (0, None)


async def test_a_manual_sync_is_audited_without_amounts(env: Env) -> None:
    provider_id = await provider(env)
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY})
    env.fake.costs = [BillingCost(TODAY, "gpt-5, input", Decimal("123.45"), "gpt-5", "input")]
    [(admin_id,)] = await env.harness.sql("SELECT id FROM users WHERE email = 'admin@example.com'")
    await env.sync().execute(UUID(provider_id), requested_by=admin_id)
    [(actor_type, actor, details)] = await env.harness.sql(
        "SELECT actor_type, actor_user_id, details::text FROM audit_logs "
        "WHERE action = 'provider.billing.synced'"
    )
    assert (actor_type, actor) == ("worker", admin_id)
    assert "123.45" not in details
    assert '"lines": 1' in details


async def test_nothing_happens_without_a_key_or_when_turned_off(env: Env) -> None:
    provider_id = await provider(env)
    assert (await env.sync().execute(UUID(provider_id), requested_by=None)).status is None
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY, "enabled": False})
    assert (await env.sync().execute(UUID(provider_id), requested_by=None)).status is None
    assert env.fake.calls == []


async def test_the_schedule_sends_providers_not_synced_this_hour(env: Env) -> None:
    synced, due, off = (
        await provider(env, name="A"),
        await provider(env, name="B"),
        await provider(env, name="C"),
    )
    for provider_id in (synced, due, off):
        await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY})
    await env.admin.put(billing(off), json={"enabled": False})
    await env.sync().execute(UUID(synced), requested_by=None)

    sent: list[tuple[UUID, UUID | None]] = []

    class Jobs:
        async def enqueue_billing_sync(self, provider_id: UUID, *, requested_by: UUID | None) -> str:
            sent.append((provider_id, requested_by))
            return "job"

    count = await ScheduleBillingSyncs(env.uow, Jobs(), env.clock).execute()  # type: ignore[arg-type]
    assert (count, sent) == (1, [(UUID(due), None)])
    env.clock.current = NOW + timedelta(hours=1)
    sent.clear()
    assert await ScheduleBillingSyncs(env.uow, Jobs(), env.clock).execute() == 2  # type: ignore[arg-type]


async def test_three_failures_in_a_row_notify_the_managers_once(env: Env) -> None:
    """ADR-031 §9: ``billing_sync_failed`` to the holders of providers.manage, in the app and by mail."""
    provider_id = await provider(env, "anthropic", "Anthropic")
    await env.admin.put(billing(provider_id), json={"admin_key": ADMIN_KEY})
    letters = Letters()
    sync = RunBillingSync(
        env.uow,
        env.clock,
        env.harness.resources.secrets,
        FakeGateway(env.fake),
        notifier=Notifier(env.clock, letters),
    )
    env.fake.error = BillingErrorCode.KEY_INVALID
    for _ in range(5):
        await sync.execute(UUID(provider_id), requested_by=None)
    response = await env.admin.get("/api/v1/me/notifications")
    [note] = response.json()["items"]
    assert note["kind"] == "billing_sync_failed"
    assert note["params"] == {"provider_id": provider_id, "failures": 3, "error_code": "billing_key_invalid"}
    assert letters.sent == [(MailTemplate.USAGE_NOTICE, {"notification_id": note["id"]})]
    assert (await env.member.get("/api/v1/me/notifications")).json()["items"] == []
