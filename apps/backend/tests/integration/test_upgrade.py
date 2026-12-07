"""The installed version and the release notice (ADR-041 §6, §7) against PostgreSQL and Redis."""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from redis.asyncio import Redis

from plummy.application.system.updates import LatestRelease, UpdateCheckErrorCode, UpdateCheckResult
from plummy.cli.app import main
from plummy.composition import build_cli_services
from plummy.core.version import get_version
from plummy.infrastructure.redis.update_status import KEY, RedisUpdateStatusStore
from tests.integration.harness import Harness, fast_hasher, running_auth_app
from tests.integration.rbac import active_user, login, setup_admin_client

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)
MEMBER = "member@example.com"


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)
    await client.delete(KEY)
    try:
        yield client
    finally:
        await client.delete(KEY)
        await client.aclose()


async def test_the_status_store_round_trips_and_expires(redis: Redis) -> None:
    store = RedisUpdateStatusStore(redis)
    assert await store.load() is None
    result = UpdateCheckResult(NOW, LatestRelease("1.2.0", NOW), UpdateCheckErrorCode.UNAVAILABLE)
    await store.save(result)
    assert await store.load() == result
    assert 0 < await redis.ttl(KEY) <= 7 * 24 * 3600
    await store.save(UpdateCheckResult(NOW, None))
    assert await store.load() == UpdateCheckResult(NOW, None)


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        json.dumps({"checked_at": "yesterday", "latest": None}),
        json.dumps({"checked_at": NOW.isoformat(), "latest": {"version": "<b>9</b>"}}),
        json.dumps({"checked_at": NOW.isoformat(), "latest": None, "error": "boom"}),
    ],
)
async def test_a_damaged_stored_status_reads_as_none(redis: Redis, raw: str) -> None:
    await redis.set(KEY, raw)
    assert await RedisUpdateStatusStore(redis).load() is None


async def test_the_update_status_is_off_by_default(harness: Harness, redis: Redis) -> None:
    await RedisUpdateStatusStore(redis).save(UpdateCheckResult(NOW, LatestRelease("99.0.0", NOW)))
    admin = await setup_admin_client(harness)
    response = await admin.get("/api/v1/system/updates")
    assert response.status_code == 200
    assert response.json() == {
        "current_version": get_version(),
        "check_enabled": False,
        "checked_at": None,
        "latest": None,
        "update_available": False,
        "major_upgrade": False,
        "last_error": None,
    }


async def test_the_update_status_shows_a_newer_release_to_administrators_only(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path, redis: Redis
) -> None:
    await RedisUpdateStatusStore(redis).save(UpdateCheckResult(NOW, LatestRelease("99.0.0", NOW)))
    async with running_auth_app(
        migrated_database_url, redis_url, tmp_path / "bootstrap", update_check_enabled=True
    ) as harness:
        admin = await setup_admin_client(harness)
        body = (await admin.get("/api/v1/system/updates")).json()
        assert body["check_enabled"] is True
        assert body["update_available"] is True
        assert body["major_upgrade"] is True
        assert body["latest"] == {
            "version": "99.0.0",
            "published_at": "2026-12-07T12:00:00Z",
            "release_url": "https://github.com/Dodoseek/PlummyKnowledge/releases/tag/v99.0.0",
        }

        await active_user(harness, admin, MEMBER, ["member"])
        async with harness.new_client() as member:
            await login(member, MEMBER)
            assert (await member.get("/api/v1/system/updates")).status_code == 403
        async with harness.new_client() as anonymous:
            assert (await anonymous.get("/api/v1/system/updates")).status_code == 401


def _record(harness: Harness) -> tuple[int, str]:
    out = io.StringIO()
    code = main(
        ["upgrade", "record-version"],
        services_factory=lambda s: build_cli_services(s, password_hasher=fast_hasher()),
        settings=harness.settings,
        stdout=out,
        stderr=io.StringIO(),
    )
    return code, out.getvalue()


async def _upgrade_events(harness: Harness) -> list[dict[str, object]]:
    rows = await harness.sql(
        "SELECT details FROM audit_logs WHERE action = 'system.upgraded' ORDER BY created_at, id"
    )
    return [row[0] if isinstance(row[0], dict) else json.loads(row[0]) for row in rows]


async def test_migrate_records_the_installed_version_and_audits_a_change(harness: Harness) -> None:
    current = get_version()
    await harness.sql("UPDATE instance_state SET installed_version = NULL, installed_at = NULL")
    before = len(await _upgrade_events(harness))

    code, out = await asyncio.to_thread(_record, harness)
    assert (code, out) == (0, f"Installed version: {current}\n")
    code, out = await asyncio.to_thread(_record, harness)
    assert (code, out) == (0, f"Installed version: {current} (unchanged)\n")

    await harness.sql("UPDATE instance_state SET installed_version = '1.0.0'")
    code, out = await asyncio.to_thread(_record, harness)
    assert (code, out) == (0, f"Installed version: 1.0.0 → {current}\n")

    events = (await _upgrade_events(harness))[before:]
    assert events == [{"to": current}, {"from": "1.0.0", "to": current}]
    rows = await harness.sql("SELECT installed_version, installed_at IS NOT NULL FROM instance_state")
    assert [tuple(row) for row in rows] == [(current, True)]


async def test_the_database_refuses_a_malformed_installed_version(harness: Harness) -> None:
    with pytest.raises(Exception, match="installed_version"):
        await harness.sql("UPDATE instance_state SET installed_version = 'latest'")
