"""Yandex Disk sources (ADR-040) on real PostgreSQL and Redis against a fake Yandex ID and Disk on loopback.

The OAuth client comes from the settings page only (no server configuration): the administrator saves it,
a user connects a Disk to a knowledge base, chooses a folder, and the sync engine takes the files in. The
real ``YandexOAuthClient`` and ``YandexDiskConnector`` run through the app's ``SafeHttpClient`` and network
policy; ``tests.fake_yandex`` checks the client secret, PKCE, single-use codes and device-bound revocation.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from redis import Redis

from plummy.application.sources.oauth import state_key
from plummy.application.sources.sync import SyncRunOutcome, SyncRunResult
from plummy.infrastructure.integrations.sources.yandex_disk import path_ref
from plummy.infrastructure.redis.oauth_state import KEY_PREFIX
from tests.fake_http import FakeHttpServer, Reply, serve
from tests.fake_yandex import CLIENT_ID, CLIENT_SECRET, FakeYandex, connector_config
from tests.integration.harness import ADMIN_EMAIL, ADMIN_PASSWORD, Harness, running_auth_app
from tests.integration.rbac import active_user, login, setup_admin_client
from tests.integration.test_data_sources_api import callback, outcome, problem
from tests.integration.test_source_sync import (
    _keyword_hits,
    _process,
    active_job,
    deleted,
    documents,
    jobs_of,
    run_sync,
    source_row,
    stats,
)

pytestmark = pytest.mark.integration

URL = "/api/v1/data-sources"
CLIENT = {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "current_password": ADMIN_PASSWORD}
ALPHA = b"Alpha policy: leave is 28 days.\n"
BETA = b"# Beta\n\nBeta contract terms.\n"


@dataclass
class Env:
    harness: Harness
    admin: httpx.AsyncClient
    yandex: FakeYandex
    server: FakeHttpServer
    kb_id: str


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    yandex = FakeYandex()
    async with serve(yandex.handle) as server:
        config = tmp_path / "plummy.toml"
        config.write_text(connector_config(server.port))
        async with running_auth_app(
            migrated_database_url, redis_url, tmp_path / "bootstrap", config_file=config
        ) as harness:
            admin = await setup_admin_client(harness)
            provider = await admin.post(
                "/api/v1/providers",
                json={
                    "name": "OpenAI",
                    "provider_type": "openai",
                    "base_url": "https://1.1.1.1/v1",
                    "api_key": "sk-test-not-a-real-key",
                },
            )
            assert provider.status_code == 201, provider.text
            profile = await admin.post(
                "/api/v1/embedding-profiles",
                json={
                    "name": "Small",
                    "provider_id": provider.json()["id"],
                    "model_id": "m",
                    "dimensions": 8,
                },
            )
            assert profile.status_code == 201, profile.text
            kb = await admin.post(
                "/api/v1/knowledge-bases",
                json={"name": "Legal", "embedding_profile_id": profile.json()["id"]},
            )
            assert kb.status_code == 201, kb.text
            saved = await admin.put("/api/v1/connectors/yandex_disk", json=CLIENT)
            assert saved.status_code == 200, saved.text
            yield Env(harness, admin, yandex, server, str(kb.json()["id"]))


def ref(path: str) -> str:
    value = path_ref(path)
    assert value is not None
    return value


ROOT = ref("disk:/")


async def create_source(env: Env, **extra: Any) -> dict[str, Any]:
    body = {"type": "yandex_disk", "name": "Legal Disk", "knowledge_base_id": env.kb_id, **extra}
    response = await env.admin.post(URL, json=body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def start(env: Env, source_id: str, client: httpx.AsyncClient | None = None) -> str:
    """Starts connecting: Yandex shows the code on its own page, so the start says ``code`` (ADR-040 §1a)."""
    response = await (client or env.admin).post(f"{URL}/{source_id}/oauth/start")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["completion"] == "code"
    url: str = body["authorization_url"]
    assert body["state"] == parse_qs(urlsplit(url).query)["state"][0]
    return url


async def submit(
    env: Env, source_id: str, state: str, code: str, client: httpx.AsyncClient | None = None
) -> httpx.Response:
    return await (client or env.admin).post(
        f"{URL}/{source_id}/oauth/code", json={"state": state, "code": code}
    )


async def connect(env: Env, source_id: str) -> dict[str, str]:
    """The user opens the consent page, copies the code Yandex shows and pastes it into the source card."""
    code, state = env.yandex.authorize(await start(env, source_id))
    response = await submit(env, source_id, state, code)
    if response.status_code == 200:
        assert response.json()["credentials"]["status"] == "valid"
        return {"oauth": "connected"}
    assert response.status_code == 409, response.text
    return {"reason": response.json()["code"]}


async def connected_source(env: Env, folder: str | None = None) -> str:
    source = await create_source(env)
    assert (await connect(env, source["id"]))["oauth"] == "connected"
    if folder is not None:
        patched = await env.admin.patch(f"{URL}/{source['id']}", json={"folder_id": folder})
        assert patched.status_code == 200, patched.text
        assert patched.json()["status"] == "active"
    return str(source["id"])


# --- the settings page and the connection -------------------------------------------------------------


async def test_the_settings_page_lists_yandex_and_the_client_is_write_only(env: Env) -> None:
    listed = {item["type"]: item for item in (await env.admin.get("/api/v1/connectors")).json()["items"]}
    view = listed["yandex_disk"]
    assert (view["source"], view["configured"], view["client_id"], view["tenant_id"]) == (
        "database",
        True,
        CLIENT_ID,
        None,
    )
    assert view["client_secret_configured"] is True
    settings = await env.admin.get("/api/v1/system/settings")
    # API-access apps of Yandex have a fixed redirect to Yandex's own code page (ADR-040 §1a).
    code_page = f"http://127.0.0.1:{env.server.port}/verification_code"
    assert view["redirect_uri"] == code_page
    assert settings.json()["connectors"]["yandex_disk"] == {"configured": True, "redirect_uri": code_page}
    google = settings.json()["connectors"]["google_drive"]
    assert google["redirect_uri"] in (None, env.harness.settings.oauth_redirect_uri)
    assert CLIENT_SECRET not in settings.text
    with_tenant = await env.admin.put("/api/v1/connectors/yandex_disk", json=CLIENT | {"tenant_id": "x"})
    assert problem(with_tenant, 422, "validation_error")["errors"][0]["code"] == "tenant_not_allowed"


async def test_without_a_client_a_yandex_source_cannot_be_created(env: Env) -> None:
    deleted_settings = await env.admin.post(
        "/api/v1/connectors/yandex_disk/delete", json={"current_password": ADMIN_PASSWORD}
    )
    assert deleted_settings.status_code == 200, deleted_settings.text
    response = await env.admin.post(
        URL, json={"type": "yandex_disk", "name": "X", "knowledge_base_id": env.kb_id}
    )
    problem(response, 409, "connector_not_configured")


async def test_connect_stores_an_encrypted_device_token(env: Env) -> None:
    source = await create_source(env)
    assert (source["type"], source["status"], source["credentials"]) == ("yandex_disk", "paused", None)
    assert source["sync"]["interval_minutes"] == 60  # no change feed: hourly by default (ADR-040 §5)

    url = await start(env, source["id"])
    query = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
    assert url.startswith(f"http://127.0.0.1:{env.server.port}/authorize?")
    assert query["client_id"] == CLIENT_ID
    assert query["scope"].split() == ["cloud_api:disk.read", "cloud_api:disk.info"]
    assert query["redirect_uri"] == f"http://127.0.0.1:{env.server.port}/verification_code"
    assert re.fullmatch(r"[0-9a-f]{32}", query["device_id"])  # revocable at Yandex, one per connection
    assert parse_qs(urlsplit(await start(env, source["id"])).query)["device_id"][0] != query["device_id"]
    assert query["code_challenge_method"] == "S256"
    assert query["force_confirm"] == "yes"

    code, state = env.yandex.authorize(url)
    response = await submit(env, source["id"], state, f"  {code}\n")  # pasted with spaces around it
    assert response.status_code == 200, response.text
    assert response.json()["credentials"]["status"] == "valid"
    assert env.yandex.token_requests[0]["code"] == code
    shown = (await env.admin.get(f"{URL}/{source['id']}")).json()
    assert shown["credentials"]["granted_scopes"] == ["cloud_api:disk.info", "cloud_api:disk.read"]
    assert shown["credentials"]["account_label"] == "Disk Bot <disk-bot>"
    assert shown["credentials"]["status"] == "valid"

    [refresh] = env.yandex.refresh_tokens
    assert env.yandex.refresh_tokens[refresh] == query["device_id"]
    rows = await env.harness.sql(
        "SELECT s.kind, s.ciphertext FROM secret_references s "
        "JOIN data_source_credentials c ON c.secret_ref_id = s.id"
    )
    assert len(rows) == 1
    assert rows[0][0] == "oauth_refresh_token"
    assert refresh.encode() not in bytes(rows[0][1])
    exchange = env.yandex.token_requests[0]
    secrets_seen = [refresh, code, exchange["code_verifier"], CLIENT_SECRET, *env.yandex.access_tokens]
    audit = json.dumps(await env.harness.sql("SELECT action, details::text FROM audit_logs"), default=str)
    rendered = json.dumps(shown) + audit
    assert not [value for value in secrets_seen if value in rendered]
    assert "disk-bot" not in audit


async def test_a_mistyped_code_may_be_entered_again_five_times(env: Env) -> None:
    source = await create_source(env)
    code, state = env.yandex.authorize(await start(env, source["id"]))
    for left in ("4", "3"):
        body = problem(await submit(env, source["id"], state, "0000000"), 422, "oauth_code_invalid")
        assert body["attempts_left"] == left
    blank = problem(await submit(env, source["id"], state, "   "), 422, "oauth_code_invalid")
    assert blank["attempts_left"] == "2"  # never sent to Yandex
    assert len(env.yandex.token_requests) == 2
    response = await submit(env, source["id"], state, code)
    assert response.status_code == 200, response.text
    assert response.json()["credentials"]["status"] == "valid"
    # The start is used up: the same code or state does not connect anything again.
    problem(await submit(env, source["id"], state, code), 409, "oauth_not_pending")
    failures = await env.harness.sql(
        "SELECT details->>'reason' FROM audit_logs WHERE action = 'data_source.oauth.failed'"
    )
    assert failures == [("oauth_code_invalid",)] * 3
    audit = json.dumps(await env.harness.sql("SELECT details::text FROM audit_logs"), default=str)
    assert code not in audit
    assert "0000000" not in audit


async def test_after_five_wrong_codes_the_start_is_gone(env: Env) -> None:
    source = await create_source(env)
    code, state = env.yandex.authorize(await start(env, source["id"]))
    for left in ("4", "3", "2", "1", "0"):
        body = problem(await submit(env, source["id"], state, f"9{left}99999"), 422, "oauth_code_invalid")
        assert body["attempts_left"] == left
    problem(await submit(env, source["id"], state, code), 409, "oauth_not_pending")
    assert await env.harness.sql("SELECT count(*) FROM data_source_credentials") == [(0,)]


async def test_an_expired_start_takes_no_code(env: Env) -> None:
    source = await create_source(env)
    code, state = env.yandex.authorize(await start(env, source["id"]))
    redis = Redis.from_url(env.harness.settings.redis_url.get_secret_value())
    try:  # ten minutes later: the start ends whatever the Redis TTL says
        key = KEY_PREFIX + state_key(state)
        entry = json.loads(redis.get(key) or b"{}")
        assert entry["attempts_left"] == 5
        entry["expires_at"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        redis.set(key, json.dumps(entry), keepttl=True)
    finally:
        redis.close()
    body = problem(await submit(env, source["id"], state, "1234567"), 422, "oauth_code_invalid")
    assert body["attempts_left"] == "0"
    problem(await submit(env, source["id"], state, code), 409, "oauth_not_pending")


async def test_a_code_of_another_session_source_or_user_is_refused(env: Env) -> None:
    first = await create_source(env)
    other = await create_source(env, name="Other Disk")
    code, state = env.yandex.authorize(await start(env, first["id"]))
    # Another source: the start is burnt, it does not wait to be guessed further.
    problem(await submit(env, other["id"], state, code), 409, "oauth_not_pending")
    problem(await submit(env, first["id"], state, code), 409, "oauth_not_pending")

    code, state = env.yandex.authorize(await start(env, first["id"]))
    async with env.harness.new_client() as second:  # the same administrator, another session
        assert (await login(second, ADMIN_EMAIL)).status_code == 200
        problem(await submit(env, first["id"], state, code, second), 409, "oauth_not_pending")
    problem(await submit(env, first["id"], state, code), 409, "oauth_not_pending")

    await active_user(env.harness, env.admin, "member@example.com", ["member"])
    code, state = env.yandex.authorize(await start(env, first["id"]))
    async with env.harness.new_client() as member:
        assert (await login(member, "member@example.com")).status_code == 200
        # Without data_sources.manage the route refuses before it reads the start.
        problem(await submit(env, first["id"], state, code, member), 403, "permission_denied")
    response = await submit(env, first["id"], state, code)  # still waiting for its own session
    assert response.status_code == 200, response.text

    reasons = await env.harness.sql(
        "SELECT details->>'reason' FROM audit_logs WHERE action = 'data_source.oauth.failed'"
    )
    assert reasons == [("oauth_session_mismatch",)] * 2
    assert len(env.yandex.token_requests) == 1  # no foreign attempt reached Yandex


async def test_a_code_start_never_completes_through_the_callback(env: Env) -> None:
    source = await create_source(env)
    code, state = env.yandex.authorize(await start(env, source["id"]))
    result = outcome(await callback(env.admin, state=state, code=code))
    assert (result["oauth"], result["reason"]) == ("failed", "oauth_state_invalid")
    problem(await submit(env, source["id"], state, code), 409, "oauth_not_pending")
    assert env.yandex.token_requests == []


async def test_malformed_code_requests_are_rejected(env: Env) -> None:
    source = await create_source(env)
    code, state = env.yandex.authorize(await start(env, source["id"]))
    for body in ({"state": state}, {"code": code}, {"state": state, "code": ""}, {"state": "", "code": code}):
        response = await env.admin.post(f"{URL}/{source['id']}/oauth/code", json=body)
        problem(response, 422, "validation_error")
    too_long = await submit(env, source["id"], state, "x" * 2049)
    problem(too_long, 422, "validation_error")
    problem(await submit(env, source["id"], "short", code), 409, "oauth_not_pending")
    problem(await submit(env, source["id"], "x" * 64, code), 409, "oauth_not_pending")
    async with env.harness.new_client() as anonymous:
        problem(await submit(env, source["id"], state, code, anonymous), 401, "unauthenticated")
    # None of the above took the start; a code sent to an unknown source does, like any foreign source.
    missing = await submit(env, "00000000-0000-0000-0000-000000000000", state, code)
    problem(missing, 409, "oauth_not_pending")
    problem(await submit(env, source["id"], state, code), 409, "oauth_not_pending")
    assert env.yandex.token_requests == []


async def test_missing_disk_read_is_refused_and_the_token_revoked(env: Env) -> None:
    env.yandex.granted_scope = "cloud_api:disk.info"
    source = await create_source(env)
    assert (await connect(env, source["id"]))["reason"] == "oauth_scope_missing"
    assert await env.harness.sql("SELECT count(*) FROM data_source_credentials") == [(0,)]
    assert await env.harness.sql(
        "SELECT count(*) FROM secret_references WHERE kind = 'oauth_refresh_token'"
    ) == [(0,)]
    assert env.yandex.revoke_requests  # the refused grant does not stay alive at Yandex
    assert env.yandex.refresh_tokens == {}


async def test_grant_without_refresh_token_is_refused(env: Env) -> None:
    env.yandex.issue_refresh_token = False
    source = await create_source(env)
    assert (await connect(env, source["id"]))["reason"] == "oauth_no_refresh_token"
    assert await env.harness.sql("SELECT count(*) FROM data_source_credentials") == [(0,)]


async def test_provider_failure_is_reported_without_details(env: Env) -> None:
    env.yandex.token_status = 503
    source = await create_source(env)
    assert (await connect(env, source["id"]))["reason"] == "oauth_exchange_failed"
    assert (await env.admin.get(f"{URL}/{source['id']}")).json()["credentials"] is None


async def test_reconnect_revokes_the_previous_connection_and_keeps_the_new_one(env: Env) -> None:
    source = await create_source(env)
    await connect(env, source["id"])
    [first] = env.yandex.refresh_tokens.values()
    assert (await connect(env, source["id"]))["oauth"] == "connected"
    assert await env.harness.sql("SELECT count(*) FROM data_source_credentials") == [(1,)]
    [second] = env.yandex.refresh_tokens.values()  # the first device was revoked, the new one lives
    assert second != first
    assert (await env.admin.get(f"{URL}/{source['id']}/browse")).status_code == 200


async def test_disconnect_revokes_the_token_at_yandex(env: Env) -> None:
    source_id = await connected_source(env)
    response = await env.admin.post(f"{URL}/{source_id}/disconnect")
    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["credentials"]) == ("disconnected", None)
    assert env.yandex.refresh_tokens == {}
    assert env.yandex.access_tokens == {}
    assert env.yandex.revoke_requests[-1]["client_id"] == CLIENT_ID
    assert await env.harness.sql(
        "SELECT count(*) FROM secret_references WHERE kind = 'oauth_refresh_token'"
    ) == [(0,)]
    [(details,)] = await env.harness.sql(
        "SELECT details FROM audit_logs WHERE action = 'data_source.disconnected'"
    )
    assert details["revoked_at_provider"] is True


async def test_disconnect_still_removes_the_token_when_yandex_fails(env: Env) -> None:
    source_id = await connected_source(env)
    env.yandex.token_status = 503  # neither refresh nor revoke works
    response = await env.admin.post(f"{URL}/{source_id}/disconnect")
    assert response.status_code == 200, response.text
    assert await env.harness.sql("SELECT count(*) FROM data_source_credentials") == [(0,)]
    [(details,)] = await env.harness.sql(
        "SELECT details FROM audit_logs WHERE action = 'data_source.disconnected'"
    )
    assert details["revoked_at_provider"] is False


async def test_a_foreign_source_is_invisible(env: Env) -> None:
    source_id = await connected_source(env)
    await active_user(env.harness, env.admin, "member@example.com", ["member"])
    await env.harness.sql(
        "INSERT INTO roles (id, key, name, description, is_system) "
        "VALUES (gen_random_uuid(), 'disk_reader', 'R', 'Disk reader', false)"
    )
    await env.harness.sql(
        "INSERT INTO role_permissions (role_id, permission_id) SELECT r.id, p.id FROM roles r, permissions p "
        "WHERE r.key = 'disk_reader' AND p.key IN ('data_sources.read', 'data_sources.manage')"
    )
    await env.harness.sql(
        "INSERT INTO user_roles (user_id, role_id) SELECT u.id, r.id FROM users u, roles r "
        "WHERE u.email = 'member@example.com' AND r.key = 'disk_reader'"
    )
    async with env.harness.new_client() as member:
        assert (await login(member, "member@example.com")).status_code == 200
        problem(await member.get(f"{URL}/{source_id}"), 404, "not_found")
        problem(await member.get(f"{URL}/{source_id}/browse"), 404, "not_found")
        problem(await member.post(f"{URL}/{source_id}/disconnect"), 404, "not_found")
        problem(await member.get("/api/v1/connectors"), 403, "permission_denied")
    assert env.yandex.refresh_tokens  # the member's attempts revoked nothing


# --- the picker, folder choice and validation -----------------------------------------------------------


async def test_the_picker_walks_the_disk_and_a_folder_is_chosen(env: Env) -> None:
    source_id = await connected_source(env)
    docs = env.yandex.folder("Документы")
    contracts = env.yandex.folder("Contracts", parent=docs)
    note = env.yandex.file("note.txt", b"x", parent=docs)
    browse = f"{URL}/{source_id}/browse"

    top = await env.admin.get(browse)
    assert top.status_code == 200, top.text
    assert top.json()["items"] == [{"id": ROOT, "name": "Yandex Disk", "kind": "drive"}]
    level = (await env.admin.get(browse, params={"parent_id": ROOT})).json()
    assert level["items"] == [{"id": ref(docs), "name": "Документы", "kind": "folder"}]
    level = (await env.admin.get(browse, params={"parent_id": ref(docs)})).json()
    assert level["items"] == [{"id": ref(contracts), "name": "Contracts", "kind": "folder"}]
    response = await env.admin.get(browse, params={"parent_id": ref("disk:/missing")})
    assert problem(response, 422, "invalid_query_parameter")["errors"][0]["code"] == "folder_not_found"
    response = await env.admin.get(browse, params={"parent_id": "path:../etc"})
    assert problem(response, 422, "invalid_query_parameter")["errors"][0]["code"] == "invalid_folder_id"

    patch = f"{URL}/{source_id}"
    chosen = await env.admin.patch(patch, json={"folder_id": ref(contracts)})
    assert chosen.status_code == 200, chosen.text
    assert (chosen.json()["status"], chosen.json()["folder"]) == (
        "active",
        {"id": ref(contracts), "name": "Contracts"},
    )
    [(config,)] = await env.harness.sql("SELECT config FROM data_sources WHERE id = :id", id=source_id)
    assert config == {"folder_id": ref(contracts), "folder_name": "Contracts"}
    whole = await env.admin.patch(patch, json={"folder_id": ROOT})
    assert whole.json()["folder"] == {"id": ROOT, "name": "Yandex Disk"}

    for bad, code in [
        (ref(note), "not_a_folder"),
        (f"res:{env.yandex.resource_id(note)}", "folder_not_found"),
        (ref("disk:/missing"), "folder_not_found"),
        (ref("trash:/x"), "folder_not_found"),
        ("path:a/b", "invalid_folder_id"),
    ]:
        response = await env.admin.patch(patch, json={"folder_id": bad})
        assert response.status_code == 422, (bad, response.text)
        assert response.json()["errors"][0]["code"] == code, bad


async def test_validate_reports_the_account_and_the_folder(env: Env) -> None:
    folder = env.yandex.folder("Contracts")
    source_id = await connected_source(env, ref(folder))
    validate = f"{URL}/{source_id}/validate"
    report = (await env.admin.post(validate)).json()
    assert (report["status"], report["account_label"], report["folder_accessible"]) == (
        "ok",
        "Disk Bot <disk-bot>",
        True,
    )
    env.yandex.delete(folder)
    report = (await env.admin.post(validate)).json()
    assert (report["status"], report["error_code"], report["folder_accessible"]) == (
        "failed",
        "folder_not_found",
        False,
    )


async def test_a_dead_grant_marks_the_source_revoked(env: Env) -> None:
    source_id = await connected_source(env)
    env.yandex.revoke_all()  # "sign out everywhere" or a new password in Yandex ID
    problem(await env.admin.get(f"{URL}/{source_id}/browse"), 409, "connector_auth_revoked")
    shown = (await env.admin.get(f"{URL}/{source_id}")).json()
    assert (shown["status"], shown["credentials"]["status"]) == ("error", "revoked")


# --- synchronization ------------------------------------------------------------------------------------


@dataclass
class Tree:
    folder: str
    sub: str
    alpha: str
    beta: str
    outside: str


def build_tree(yandex: FakeYandex) -> Tree:
    folder = yandex.folder("Contracts")
    sub = yandex.folder("2026", parent=folder)
    alpha = yandex.file("alpha.txt", ALPHA, parent=folder)
    beta = yandex.file("beta.md", BETA, parent=sub, mime_type="text/markdown")
    outside = yandex.file("outside.txt", b"Not in the folder.\n")
    return Tree(folder, sub, alpha, beta, outside)


def rid(yandex: FakeYandex, path: str) -> str:
    return f"res:{yandex.resource_id(path)}"


async def sync_now(env: Env, source_id: str, mode: str = "incremental") -> SyncRunResult:
    response = await env.admin.post(f"{URL}/{source_id}/sync", json={"mode": mode})
    assert response.status_code == 202, response.text
    return await run_sync(env, str(response.json()["id"]))


async def initial(env: Env, tree: Tree) -> str:
    source_id = await connected_source(env, ref(tree.folder))
    result = await run_sync(env, await active_job(env, source_id))
    assert result.outcome is SyncRunOutcome.SUCCEEDED
    return source_id


def listings(env: Env) -> int:
    return len([r for r in env.server.requests if r.target.startswith("/v1/disk/resources?")])


async def test_initial_sync_takes_in_the_folder_tree(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    yandex = env.yandex
    tree = build_tree(yandex)
    source_id = await initial(env, tree)

    docs = await documents(env, source_id)
    alpha, beta = rid(yandex, tree.alpha), rid(yandex, tree.beta)
    assert set(docs) == {alpha, beta}  # not the file outside the folder
    assert docs[alpha][0] == "alpha.txt"
    assert docs[alpha][1].startswith("md5:")
    assert docs[beta][2] == f"/{ref(tree.folder)}/{ref(tree.sub)}/"
    [job] = await jobs_of(env, source_id)
    assert (job[2], job[3], stats(job)) == ("initial", "succeeded", {"added": 2})
    status, cursor, last_status, last_error, next_sync_at, reconciled, _ = await source_row(env, source_id)
    assert (status, cursor, last_status, last_error) == (
        "active",
        f"rev:{yandex.revision}",
        "succeeded",
        None,
    )
    assert reconciled is not None
    assert next_sync_at is not None

    secrets = [*yandex.access_tokens, *yandex.refresh_tokens, *yandex.links]
    stored = json.dumps(await env.harness.sql("SELECT * FROM sync_jobs"), default=str)
    stored += json.dumps(await env.harness.sql("SELECT action, details::text FROM audit_logs"), default=str)
    # httpx and httpcore log at WARNING in the app (core/logging.py): only our own records matter here.
    logged = "\n".join(
        r.getMessage() + str(r.__dict__) for r in caplog.records if r.name.startswith("plummy")
    )
    assert not [value for value in secrets if value in stored + logged]
    assert "alpha.txt" not in logged
    assert "Contracts" not in logged
    assert "Alpha policy" not in logged
    assert "/download/" not in logged  # download links carry their own grant


async def test_an_unchanged_disk_is_not_listed_again(env: Env) -> None:
    tree = build_tree(env.yandex)
    source_id = await initial(env, tree)
    before = listings(env)
    assert (await sync_now(env, source_id)).outcome is SyncRunOutcome.SUCCEEDED
    assert listings(env) == before  # one look at the fingerprint
    assert stats((await jobs_of(env, source_id))[0]) == {}


async def test_a_changed_disk_is_listed_and_each_kind_of_change_applied(env: Env) -> None:
    yandex = env.yandex
    tree = build_tree(yandex)
    source_id = await initial(env, tree)
    alpha, beta = rid(yandex, tree.alpha), rid(yandex, tree.beta)
    yandex.set_content(tree.alpha, b"Alpha policy: leave is 30 days.\n")
    yandex.move(tree.beta, f"{tree.sub}/beta-renamed.md")  # a rename keeps the resource ID
    fresh = yandex.file("gamma.txt", b"Gamma.\n", parent=tree.sub)
    yandex.move(tree.outside, "disk:/outside-renamed.txt")  # outside the folder: ignored
    yandex.page_size = 1  # several pages, each one a checkpoint

    assert (await sync_now(env, source_id)).outcome is SyncRunOutcome.SUCCEEDED
    docs = await documents(env, source_id)
    assert set(docs) == {alpha, beta, rid(yandex, fresh)}
    assert docs[alpha][3] == 2  # a new version for the new content
    assert (docs[beta][0], docs[beta][3]) == ("beta-renamed.md", 1)  # metadata only
    job = (await jobs_of(env, source_id))[0]
    assert (job[2], stats(job)) == ("incremental", {"added": 1, "updated": 1, "renamed": 1})
    assert (await source_row(env, source_id))[1] == f"rev:{yandex.revision}"

    yandex.delete(tree.alpha)
    yandex.move(tree.sub, "disk:/2026-archive")  # a folder that leaves the scope with its documents
    assert (await sync_now(env, source_id)).outcome is SyncRunOutcome.SUCCEEDED
    assert set(await deleted(env, source_id)) == {alpha, beta, rid(yandex, "disk:/2026-archive/gamma.txt")}


async def test_a_repeated_sync_does_not_duplicate_documents_or_chunks(env: Env) -> None:
    yandex = env.yandex
    tree = build_tree(yandex)
    source_id = await initial(env, tree)
    await _process(env)
    counted = (
        "SELECT count(*) FROM document_chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE d.data_source_id = CAST(:id AS uuid)"
    )
    [(chunks,)] = await env.harness.sql(counted, id=source_id)
    assert chunks > 0
    yandex.folder("Empty", parent=tree.folder)  # the Disk changed, the files did not
    for mode in ("incremental", "reconciliation"):
        assert (await sync_now(env, source_id, mode)).outcome is SyncRunOutcome.SUCCEEDED
        await _process(env)
    assert await env.harness.sql(counted, id=source_id) == [(chunks,)]
    versions = await env.harness.sql(
        "SELECT count(*) FROM document_versions v JOIN documents d ON d.id = v.document_id "
        "WHERE d.data_source_id = CAST(:id AS uuid)",
        id=source_id,
    )
    assert versions == [(2,)]
    downloads = [r for r in env.server.requests if r.target.startswith("/download/")]
    assert len(downloads) == 2  # only the initial sync downloaded the files


async def test_without_a_revision_every_sync_lists_the_folder(env: Env) -> None:
    env.yandex.report_revision = False
    tree = build_tree(env.yandex)
    source_id = await initial(env, tree)
    assert (await source_row(env, source_id))[1] == "none"
    before = listings(env)
    alpha = rid(env.yandex, tree.alpha)
    env.yandex.delete(tree.alpha)
    assert (await sync_now(env, source_id)).outcome is SyncRunOutcome.SUCCEEDED
    assert listings(env) > before
    assert await deleted(env, source_id) == {alpha: "out_of_scope"}  # no change feed tells "deleted"


async def test_a_deleted_synced_folder_fails_the_job_and_keeps_the_documents(env: Env) -> None:
    yandex = env.yandex
    tree = build_tree(yandex)
    source_id = await initial(env, tree)
    yandex.delete(tree.folder)
    result = await sync_now(env, source_id)
    assert result.outcome is SyncRunOutcome.FAILED
    job = (await jobs_of(env, source_id))[0]
    assert (job[3], job[4]) == ("failed", "connector_not_found")
    assert await deleted(env, source_id) == {}  # nothing is mass-deleted because the folder is gone


async def test_a_synced_file_is_searchable_until_it_is_deleted(env: Env) -> None:
    yandex = env.yandex
    folder = yandex.folder("Policies")
    alpha = yandex.file("alpha.txt", ALPHA, parent=folder)
    source_id = await connected_source(env, ref(folder))
    await run_sync(env, await active_job(env, source_id))
    await _process(env)
    assert await _keyword_hits(env, source_id, "leave days") == 1

    yandex.delete(alpha)
    await sync_now(env, source_id)
    assert await _keyword_hits(env, source_id, "leave days") == 0


async def test_throttling_retries_the_job_with_retry_after(env: Env) -> None:
    tree = build_tree(env.yandex)
    source_id = await connected_source(env, ref(tree.folder))
    job_id = await active_job(env, source_id)
    env.yandex.api_failures.append(
        Reply.json({"error": "TooManyRequestsError"}, status=429, **{"Retry-After": "42"})
    )
    result = await run_sync(env, job_id)
    assert result == SyncRunResult(SyncRunOutcome.RETRY, 42.0)
    job = (await jobs_of(env, source_id))[0]
    assert (job[3], job[4]) == ("queued", "connector_rate_limited")
    assert (await run_sync(env, job_id)).outcome is SyncRunOutcome.SUCCEEDED


async def test_a_dead_grant_fails_the_job_and_stops_the_schedule(env: Env) -> None:
    tree = build_tree(env.yandex)
    source_id = await connected_source(env, ref(tree.folder))
    env.yandex.revoke_all()
    result = await run_sync(env, await active_job(env, source_id))
    assert result.outcome is SyncRunOutcome.FAILED
    job = (await jobs_of(env, source_id))[0]
    assert (job[3], job[4]) == ("failed", "connector_auth_revoked")
    status, _, _, last_error, next_sync_at, _, _ = await source_row(env, source_id)
    assert (status, last_error, next_sync_at) == ("error", "connector_auth_revoked", None)
