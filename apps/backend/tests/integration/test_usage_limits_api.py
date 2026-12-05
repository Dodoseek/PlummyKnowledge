"""Spending limits and notifications (ADR-031 §9) on PostgreSQL and Redis.

A limit is read with ``usage.read`` and changed with ``providers.manage``; the month's spending is the
estimated cost; the guard refuses provider calls only for hard limits; each threshold notifies once a month.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from plummy.application.errors import UsageLimitReachedError
from plummy.application.notifications import Notifier
from plummy.application.usage.limits import CheckUsageLimits, UsageLimitGuard
from plummy.application.usage.notice_mail import UsageMailNotices
from plummy.domain.mail import MailTemplate
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.db.usage_stats import SqlUsageStats
from tests.integration.harness import Harness, running_auth_app
from tests.integration.rbac import activate, audit_actions, invite, setup_admin_client, token_from
from tests.integration.spending import limit, spend

pytestmark = pytest.mark.integration

URL = "/api/v1/usage/limits"


@dataclass
class Env:
    harness: Harness
    admin: httpx.AsyncClient
    member: httpx.AsyncClient
    admin_id: UUID
    member_id: UUID
    provider_id: UUID


@dataclass
class Letters:
    """A mail queue that keeps what it was given."""

    sent: list[tuple[MailTemplate, dict[str, str]]] = field(default_factory=list)

    async def enqueue_mail(self, template: MailTemplate, params: Mapping[str, str]) -> None:
        self.sent.append((template, dict(params)))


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
        yield Env(
            harness,
            admin,
            member,
            await _user_id(harness, "admin@example.com"),
            await _user_id(harness, "member@example.com"),
            UUID(provider.json()["id"]),
        )
        await member.aclose()


def problem(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    assert body["code"] == code, body
    return body


def guard(env: Env) -> UsageLimitGuard:
    sessions = env.harness.resources.session_factory
    clock = SystemClock()
    return UsageLimitGuard(SqlAlchemyUnitOfWorkFactory(sessions), SqlUsageStats(sessions, clock), clock)


def checker(env: Env, letters: Letters) -> CheckUsageLimits:
    sessions = env.harness.resources.session_factory
    clock = SystemClock()
    return CheckUsageLimits(
        SqlAlchemyUnitOfWorkFactory(sessions), SqlUsageStats(sessions, clock), clock, Notifier(clock, letters)
    )


# --- CRUD ---------------------------------------------------------------------------------------------------


async def test_a_limit_is_created_listed_changed_and_deleted_with_audit(env: Env) -> None:
    created = await limit(env.admin, amount="100.5", hard=True)
    assert created["scope"] == "instance"
    assert created["scope_id"] is None
    assert created["amount"] == "100.500000000000" or Decimal(created["amount"]) == Decimal("100.5")
    assert created["thresholds"] == [50, 80, 100]
    assert created["notify_email"] is True
    assert created["period"] == "month"
    assert created["currency"] == "USD"
    assert Decimal(created["spent"]) == 0
    assert created["used_percent"] == 0

    await spend(env.harness, "50.25")
    listed = await env.admin.get(URL)
    assert listed.status_code == 200, listed.text
    [item] = listed.json()["items"]
    assert Decimal(item["spent"]) == Decimal("50.25")
    assert item["used_percent"] == 50

    changed = await env.admin.patch(f"{URL}/{created['id']}", json={"amount": "60", "thresholds": [90, 10]})
    assert changed.status_code == 200, changed.text
    assert Decimal(changed.json()["amount"]) == 60
    assert changed.json()["thresholds"] == [10, 90]
    assert changed.json()["used_percent"] == 83
    unchanged = await env.admin.patch(f"{URL}/{created['id']}", json={"hard": True})
    assert unchanged.status_code == 200

    assert (await env.admin.delete(f"{URL}/{created['id']}")).status_code == 204
    problem(await env.admin.delete(f"{URL}/{created['id']}"), 404, "not_found")
    problem(await env.admin.patch(f"{URL}/{uuid4()}", json={"hard": False}), 404, "not_found")
    assert (await env.admin.get(URL)).json()["items"] == []

    actions = await audit_actions(env.harness)
    assert actions.count("usage.limit.created") == 1
    assert actions.count("usage.limit.updated") == 1  # the unchanged PATCH writes nothing
    assert actions.count("usage.limit.deleted") == 1
    [(details,)] = await env.harness.sql(
        "SELECT details FROM audit_logs WHERE action = 'usage.limit.updated'"
    )
    assert details["fields"] == "amount,thresholds"
    assert "60" not in str(details)


async def test_targets_are_checked_and_one_limit_per_target(env: Env) -> None:
    await limit(env.admin, "provider", env.provider_id)
    await limit(env.admin, "user", env.member_id)
    problem(
        await env.admin.post(
            URL, json={"scope": "provider", "scope_id": str(env.provider_id), "amount": "5"}
        ),
        409,
        "usage_limit_exists",
    )
    await limit(env.admin)
    problem(await env.admin.post(URL, json={"scope": "instance", "amount": "5"}), 409, "usage_limit_exists")
    for body, field_name in [
        ({"scope": "instance", "scope_id": str(env.provider_id), "amount": "1"}, "scope_id"),
        ({"scope": "provider", "amount": "1"}, "scope_id"),
        ({"scope": "assistant", "scope_id": str(uuid4()), "amount": "1"}, "scope_id"),
        ({"scope": "user", "scope_id": str(uuid4()), "amount": "1"}, "scope_id"),
        ({"scope": "planet", "amount": "1"}, "scope"),
        ({"scope": "instance", "amount": "0"}, "amount"),
        ({"scope": "instance", "amount": "-1"}, "amount"),
        ({"scope": "instance", "amount": "1.0000001"}, "amount"),
        ({"scope": "instance", "amount": "1000000000001"}, "amount"),
        ({"scope": "instance", "amount": "1", "thresholds": []}, "thresholds"),
        ({"scope": "instance", "amount": "1", "thresholds": [0]}, "thresholds"),
        ({"scope": "instance", "amount": "1", "thresholds": [101]}, "thresholds"),
        ({"scope": "instance", "amount": "1", "thresholds": [50, 50]}, "thresholds"),
        ({"scope": "instance", "amount": "1", "extra": True}, "extra"),
    ]:
        response = await env.admin.post(URL, json=body)
        assert response.status_code in (409, 422), (body, response.text)
        if response.status_code == 422:
            assert any(field_name in error["field"] for error in response.json()["errors"]), (
                body,
                response.text,
            )


async def test_limits_need_usage_read_and_providers_manage(env: Env) -> None:
    created = await limit(env.admin)
    problem(await env.member.get(URL), 403, "permission_denied")
    problem(await env.member.post(URL, json={"scope": "instance", "amount": "1"}), 403, "permission_denied")
    problem(await env.member.patch(f"{URL}/{created['id']}", json={"hard": True}), 403, "permission_denied")
    problem(await env.member.delete(f"{URL}/{created['id']}"), 403, "permission_denied")
    anonymous = env.harness.new_client()
    try:
        problem(await anonymous.get(URL), 401, "unauthenticated")
    finally:
        await anonymous.aclose()


async def test_ones_own_limit_shows_in_the_personal_summary(env: Env) -> None:
    await limit(env.admin, "user", env.member_id, amount="10", hard=True)
    await spend(env.harness, "2.5", user_id=env.member_id)
    await spend(env.harness, "7", user_id=env.admin_id)
    mine = await env.member.get("/api/v1/me/usage/summary")
    assert mine.status_code == 200, mine.text
    own = mine.json()["limit"]
    assert own["scope"] == "user"
    assert own["scope_id"] == str(env.member_id)
    assert own["hard"] is True
    assert Decimal(own["spent"]) == Decimal("2.5")
    assert own["used_percent"] == 25
    theirs = await env.admin.get("/api/v1/me/usage/summary")
    assert theirs.status_code == 200
    assert theirs.json()["limit"] is None


# --- the guard ----------------------------------------------------------------------------------------------


async def test_a_hard_limit_refuses_and_a_soft_one_does_not(env: Env) -> None:
    check = guard(env)
    soft = await limit(env.admin, amount="1", hard=False)
    await spend(env.harness, "3", provider_id=env.provider_id)
    await check.check(provider_ids=[env.provider_id])  # soft: notifications only
    assert (await env.admin.patch(f"{URL}/{soft['id']}", json={"hard": True})).status_code == 200
    with pytest.raises(UsageLimitReachedError) as raised:
        await check.check(provider_ids=[])
    assert raised.value.code == "usage_limit_reached"
    assert raised.value.scope == "instance"
    assert (await env.admin.patch(f"{URL}/{soft['id']}", json={"amount": "3.000001"})).status_code == 200
    await check.check(provider_ids=[env.provider_id])  # just under the amount
    assert (await env.admin.delete(f"{URL}/{soft['id']}")).status_code == 204
    await check.check(provider_ids=[env.provider_id])


async def test_only_limits_that_cover_the_call_apply(env: Env) -> None:
    check = guard(env)
    await limit(env.admin, "provider", env.provider_id, amount="1", hard=True)
    await limit(env.admin, "user", env.member_id, amount="1", hard=True)
    await spend(env.harness, "2", provider_id=env.provider_id, user_id=env.member_id)
    with pytest.raises(UsageLimitReachedError):
        await check.check(provider_ids=[env.provider_id])
    await check.check(provider_ids=[uuid4()], user_id=env.admin_id)  # another provider, another user
    with pytest.raises(UsageLimitReachedError) as raised:
        await check.check(provider_ids=[uuid4()], user_id=env.member_id)
    assert raised.value.scope == "user"


async def test_last_months_spending_does_not_count(env: Env) -> None:
    await limit(env.admin, amount="1", hard=True)
    await spend(env.harness, "5")
    await env.harness.sql(
        "UPDATE ai_usage_events SET occurred_at = date_trunc('month', now()) - interval '1 day'"
    )
    await guard(env).check(provider_ids=[])


# --- thresholds and notifications ---------------------------------------------------------------------------


async def notifications(client: httpx.AsyncClient, **params: Any) -> list[dict[str, Any]]:
    response = await client.get("/api/v1/me/notifications", params=params)
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


async def test_each_threshold_notifies_once_a_month_by_app_and_mail(env: Env) -> None:
    letters = Letters()
    run = checker(env, letters)
    created = await limit(env.admin, amount="10", hard=True)
    await spend(env.harness, "4")
    report = await run.execute()
    assert report.notifications == 0
    assert letters.sent == []

    await spend(env.harness, "4.5")  # 85 %: 50 and 80 crossed at once, only 80 announced
    assert (await run.execute()).notifications == 1
    [note] = await notifications(env.admin)
    assert note["kind"] == "usage_limit_threshold"
    assert note["read_at"] is None
    assert note["params"]["threshold"] == 80
    assert note["params"]["used_percent"] == 85
    assert note["params"]["limit_id"] == created["id"]
    assert note["params"]["hard"] is True
    assert Decimal(note["params"]["spent"]) == Decimal("8.5")
    assert note["params"]["scope"] == "instance"
    assert letters.sent == [(MailTemplate.USAGE_NOTICE, {"notification_id": note["id"]})]
    assert await notifications(env.member) == []  # no providers.manage

    assert (await run.execute()).notifications == 0  # once a month
    await spend(env.harness, "2")
    assert (await run.execute()).notifications == 1
    reached = (await notifications(env.admin))[0]
    assert reached["kind"] == "usage_limit_reached"
    assert reached["params"]["threshold"] == 100

    # A new amount notifies afresh.
    assert (await env.admin.patch(f"{URL}/{created['id']}", json={"amount": "12"})).status_code == 200
    assert (await run.execute()).notifications == 1
    assert (await notifications(env.admin))[0]["params"]["threshold"] == 80
    rows = await env.harness.sql("SELECT count(*) FROM usage_limit_alerts")
    assert rows[0][0] == 2  # 50 and 80 of the new amount this month


async def test_a_users_limit_notifies_the_user_too_and_mail_can_be_off(env: Env) -> None:
    letters = Letters()
    await limit(env.admin, "user", env.member_id, amount="1", notify_email=False, thresholds=[100])
    await spend(env.harness, "1", user_id=env.member_id)
    assert (await checker(env, letters).execute()).notifications == 2
    [mine] = await notifications(env.member)
    [admins] = await notifications(env.admin)
    assert mine["kind"] == admins["kind"] == "usage_limit_reached"
    assert letters.sent == []


async def test_notifications_are_ones_own_and_can_be_read(env: Env) -> None:
    await limit(env.admin, "user", env.member_id, amount="1", thresholds=[50, 100])
    await spend(env.harness, "0.6", user_id=env.member_id)
    await checker(env, Letters()).execute()
    await spend(env.harness, "1", user_id=env.member_id)
    await checker(env, Letters()).execute()
    mine = await notifications(env.member)
    assert [note["params"]["threshold"] for note in mine] == [100, 50]  # newest first
    admins = await notifications(env.admin)
    assert len(admins) == 2

    count = await env.member.get("/api/v1/me/notifications/unread-count")
    assert count.status_code == 200
    assert count.json() == {"unread": 2}
    problem(await env.member.post(f"/api/v1/me/notifications/{admins[0]['id']}/read"), 404, "not_found")
    problem(await env.member.post(f"/api/v1/me/notifications/{uuid4()}/read"), 404, "not_found")
    assert (await env.member.post(f"/api/v1/me/notifications/{mine[0]['id']}/read")).status_code == 204
    assert (await env.member.post(f"/api/v1/me/notifications/{mine[0]['id']}/read")).status_code == 204
    assert [note["id"] for note in await notifications(env.member, unread="true")] == [mine[1]["id"]]
    first = await env.member.get("/api/v1/me/notifications", params={"limit": 1})
    assert len(first.json()["items"]) == 1
    assert first.json()["next_cursor"]
    second = await env.member.get(
        "/api/v1/me/notifications", params={"limit": 1, "cursor": first.json()["next_cursor"]}
    )
    assert second.json()["items"][0]["id"] == mine[1]["id"]

    done = await env.member.post("/api/v1/me/notifications/read-all")
    assert done.status_code == 200
    assert done.json() == {"marked": 1}
    assert (await env.member.get("/api/v1/me/notifications/unread-count")).json() == {"unread": 0}
    assert (await env.admin.get("/api/v1/me/notifications/unread-count")).json() == {"unread": 2}
    problem(
        await env.member.get("/api/v1/me/notifications", params={"user_id": str(env.admin_id)}),
        422,
        "invalid_query_parameter",
    )


async def test_old_notifications_are_pruned(env: Env) -> None:
    await limit(env.admin, amount="1", thresholds=[100])
    await spend(env.harness, "1")
    await checker(env, Letters()).execute()
    old = datetime.now(UTC) - timedelta(days=91)
    await env.harness.sql("UPDATE notifications SET created_at = :old", old=old)
    report = await checker(env, Letters()).execute()
    assert report.pruned == 1
    assert await notifications(env.admin) == []


@dataclass
class Outbox:
    messages: list[Any] = field(default_factory=list)

    async def send(self, message: Any) -> None:
        self.messages.append(message)


async def test_the_mail_worker_sends_only_to_active_recipients(env: Env) -> None:
    letters = Letters()
    await limit(env.admin, "user", env.member_id, amount="1", thresholds=[100], hard=True)
    await spend(env.harness, "1", user_id=env.member_id)
    await checker(env, letters).execute()
    assert len(letters.sent) == 2
    uow = SqlAlchemyUnitOfWorkFactory(env.harness.resources.session_factory)
    outbox = Outbox()
    notices = UsageMailNotices(uow, outbox, public_url="https://kb.example.com")  # type: ignore[arg-type]
    await env.harness.sql("UPDATE users SET status = 'disabled' WHERE id = :id", id=env.member_id)
    outcomes = sorted([await notices.send(params, 1) for _, params in letters.sent])
    assert outcomes == ["sent", "skipped"]
    [message] = outbox.messages
    assert message.to == "admin@example.com"
    assert "https://kb.example.com/admin/usage" in message.text
    off = UsageMailNotices(uow, None, public_url="https://kb.example.com")
    assert await off.send(letters.sent[0][1], 1) == "disabled"
    assert await notices.send({"notification_id": str(uuid4())}, 1) == "skipped"
    assert "mail.sent" in await audit_actions(env.harness)
