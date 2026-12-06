"""OAuth clients of the connectors typed on the settings page (ADR-034) on real PostgreSQL and Redis.

``system.connectors.manage`` with the administrator's password; the server configuration wins; the secret is
write-only and encrypted; a client from the page drives the real OAuth flow against the fake Google; a new
client revokes the connections made with the old one.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

from tests.fake_google import CLIENT_ID, CLIENT_SECRET, FakeGoogle, connector_config
from tests.fake_http import serve
from tests.integration.harness import ADMIN_PASSWORD, Harness, running_auth_app
from tests.integration.rbac import active_user, login, setup_admin_client

pytestmark = pytest.mark.integration

V1 = "/api/v1"
TENANT = "contoso.onmicrosoft.com"
GOOGLE = {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "current_password": ADMIN_PASSWORD}
MICROSOFT = {
    "client_id": "11111111-2222-3333-4444-555555555555",
    "tenant_id": TENANT,
    "client_secret": "microsoft-client-secret-for-tests",
    "current_password": ADMIN_PASSWORD,
}


@dataclass
class Env:
    harness: Harness
    admin: httpx.AsyncClient
    google: FakeGoogle
    kb_id: str


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    google = FakeGoogle()
    async with serve(google.handle) as server:
        config = tmp_path / "plummy.toml"
        config.write_text(connector_config(server.port))
        # No GOOGLE_OAUTH_* / MICROSOFT_OAUTH_*: the clients come from the settings page only.
        async with running_auth_app(
            migrated_database_url, redis_url, tmp_path / "bootstrap", config_file=config
        ) as harness:
            admin = await setup_admin_client(harness)
            provider = await admin.post(
                f"{V1}/providers",
                json={
                    "name": "OpenAI",
                    "provider_type": "openai",
                    "base_url": "https://1.1.1.1/v1",
                    "api_key": "sk-test-not-a-real-key",
                },
            )
            assert provider.status_code == 201, provider.text
            profile = await admin.post(
                f"{V1}/embedding-profiles",
                json={
                    "name": "Small",
                    "provider_id": provider.json()["id"],
                    "model_id": "m",
                    "dimensions": 8,
                },
            )
            assert profile.status_code == 201, profile.text
            kb = await admin.post(
                f"{V1}/knowledge-bases",
                json={"name": "Finance", "embedding_profile_id": profile.json()["id"]},
            )
            assert kb.status_code == 201, kb.text
            yield Env(harness, admin, google, str(kb.json()["id"]))


def problem(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    assert body["code"] == code, body
    return body


def invalid(response: httpx.Response, field: str, code: str) -> None:
    """A rule of the use case: ``422 validation_error`` with the field and its code."""
    assert response.status_code == 422, response.text
    assert [(error["field"], error["code"]) for error in response.json()["errors"]] == [
        (f"body.{field}", code)
    ]


def by_type(response: httpx.Response) -> dict[str, dict[str, Any]]:
    assert response.status_code == 200, response.text
    return {item["type"]: item for item in response.json()["items"]}


async def create_source(env: Env) -> httpx.Response:
    return await env.admin.post(
        f"{V1}/data-sources",
        json={"type": "google_drive", "name": "Team Drive", "knowledge_base_id": env.kb_id},
    )


async def connect(env: Env, source_id: str) -> dict[str, str]:
    started = await env.admin.post(f"{V1}/data-sources/{source_id}/oauth/start")
    assert started.status_code == 200, started.text
    code, state = env.google.authorize(started.json()["authorization_url"])
    response = await env.admin.get(
        f"{V1}/data-sources/oauth/callback?{urlencode({'state': state, 'code': code})}"
    )
    assert response.status_code == 303, response.text
    return {key: values[0] for key, values in parse_qs(urlsplit(response.headers["location"]).query).items()}


# --- the happy path -------------------------------------------------------------------------------------


async def test_a_client_typed_on_the_page_connects_google_drive(env: Env) -> None:
    problem(await create_source(env), 409, "connector_not_configured")
    listed = by_type(await env.admin.get(f"{V1}/connectors"))
    assert listed["google_drive"] == {
        "type": "google_drive",
        "source": None,
        "configured": False,
        "client_id": None,
        "tenant_id": None,
        "client_secret_configured": False,
        "redirect_uri": "https://testserver/api/v1/data-sources/oauth/callback",
        "public_url_configured": True,
        "updated_at": None,
    }
    assert listed["microsoft_365"]["configured"] is False

    saved = await env.admin.put(f"{V1}/connectors/google_drive", json=GOOGLE)
    assert saved.status_code == 200, saved.text
    view = saved.json()
    assert (view["source"], view["configured"], view["client_id"], view["client_secret_configured"]) == (
        "database",
        True,
        CLIENT_ID,
        True,
    )
    assert CLIENT_SECRET not in saved.text
    assert saved.headers["cache-control"] == "no-store"

    # The secret is encrypted in the vault, never stored or audited in plain text.
    (row,) = await env.harness.sql(
        "SELECT s.kind, s.ciphertext FROM connector_settings c "
        "JOIN secret_references s ON s.id = c.client_secret_id WHERE c.source_type = 'google_drive'"
    )
    assert row[0] == "oauth_client_secret"
    assert CLIENT_SECRET.encode() not in bytes(row[1])
    audit = await env.harness.sql(
        "SELECT action, outcome, details FROM audit_logs WHERE action LIKE 'connectors.%' ORDER BY created_at"
    )
    assert [(item[0], item[1]) for item in audit] == [("connectors.settings_updated", "success")]
    assert audit[0][2] == {
        "source_type": "google_drive",
        "client_changed": True,
        "secret_changed": True,
        "connections_revoked": 0,
    }
    assert CLIENT_SECRET not in str(await env.harness.sql("SELECT details FROM audit_logs"))

    settings = (await env.admin.get(f"{V1}/system/settings")).json()
    assert settings["connectors"]["google_drive"]["configured"] is True
    assert settings["connectors"]["microsoft_365"]["configured"] is False

    # The real OAuth flow now uses the client from the database (the fake Google checks the secret).
    created = await create_source(env)
    assert created.status_code == 201, created.text
    assert (await connect(env, created.json()["id"]))["oauth"] == "connected"


async def test_microsoft_needs_one_tenant(env: Env) -> None:
    body = {key: value for key, value in MICROSOFT.items() if key != "tenant_id"}
    invalid(await env.admin.put(f"{V1}/connectors/microsoft_365", json=body), "tenant_id", "tenant_required")
    for tenant in ("common", "organizations", "not a tenant"):
        invalid(
            await env.admin.put(f"{V1}/connectors/microsoft_365", json={**MICROSOFT, "tenant_id": tenant}),
            "tenant_id",
            "invalid_tenant",
        )
    invalid(
        await env.admin.put(f"{V1}/connectors/google_drive", json={**GOOGLE, "tenant_id": TENANT}),
        "tenant_id",
        "tenant_not_allowed",
    )
    saved = await env.admin.put(
        f"{V1}/connectors/microsoft_365", json={**MICROSOFT, "tenant_id": "Contoso.OnMicrosoft.com"}
    )
    assert saved.status_code == 200, saved.text
    assert (saved.json()["tenant_id"], saved.json()["configured"]) == (TENANT, True)


# --- the client secret ----------------------------------------------------------------------------------


async def test_the_secret_is_kept_only_for_the_same_client(env: Env) -> None:
    no_secret = {key: value for key, value in GOOGLE.items() if key != "client_secret"}
    invalid(
        await env.admin.put(f"{V1}/connectors/google_drive", json=no_secret),
        "client_secret",
        "client_secret_required",
    )
    assert (await env.admin.put(f"{V1}/connectors/google_drive", json=GOOGLE)).status_code == 200
    # Same client, no secret: kept; an empty secret means the same.
    for body in (no_secret, {**GOOGLE, "client_secret": ""}):
        response = await env.admin.put(f"{V1}/connectors/google_drive", json=body)
        assert response.status_code == 200, response.text
    assert (
        len(await env.harness.sql("SELECT id FROM secret_references WHERE kind = 'oauth_client_secret'")) == 1
    )
    # Another client needs its own secret.
    invalid(
        await env.admin.put(
            f"{V1}/connectors/google_drive", json={**no_secret, "client_id": "other.apps.example"}
        ),
        "client_secret",
        "client_secret_required",
    )


@pytest.mark.parametrize("client_id", ["", "with space", 'quote"d', "x" * 257])
async def test_an_invalid_client_id_is_refused(env: Env, client_id: str) -> None:
    response = await env.admin.put(f"{V1}/connectors/google_drive", json={**GOOGLE, "client_id": client_id})
    assert response.status_code in {400, 422}, response.text
    assert (await env.harness.sql("SELECT 1 FROM connector_settings")) == []


async def test_a_new_client_revokes_the_old_connections_and_rotation_keeps_them(env: Env) -> None:
    assert (await env.admin.put(f"{V1}/connectors/google_drive", json=GOOGLE)).status_code == 200
    source = (await create_source(env)).json()
    assert (await connect(env, source["id"]))["oauth"] == "connected"

    # A new secret for the same client (rotation): the connection stays.
    rotated = await env.admin.put(
        f"{V1}/connectors/google_drive", json={**GOOGLE, "client_secret": "rotated-secret-value"}
    )
    assert rotated.status_code == 200, rotated.text
    view = (await env.admin.get(f"{V1}/data-sources/{source['id']}")).json()
    assert view["credentials"]["status"] == "valid"

    # Another client cannot use the old refresh token: the source must be connected again.
    replaced = await env.admin.put(
        f"{V1}/connectors/google_drive",
        json={**GOOGLE, "client_id": "other-client.apps.googleusercontent.com"},
    )
    assert replaced.status_code == 200, replaced.text
    view = (await env.admin.get(f"{V1}/data-sources/{source['id']}")).json()
    assert (view["status"], view["sync"]["last_error"], view["credentials"]["status"]) == (
        "error",
        "connector_auth_revoked",
        "revoked",
    )
    (details,) = await env.harness.sql(
        "SELECT details FROM audit_logs WHERE action = 'connectors.settings_updated' "
        "ORDER BY created_at DESC LIMIT 1"
    )
    assert details[0]["connections_revoked"] == 1


async def test_delete_removes_the_client_its_secret_and_the_connections(env: Env) -> None:
    problem(
        await env.admin.post(
            f"{V1}/connectors/google_drive/delete", json={"current_password": ADMIN_PASSWORD}
        ),
        404,
        "not_found",
    )
    assert (await env.admin.put(f"{V1}/connectors/google_drive", json=GOOGLE)).status_code == 200
    source = (await create_source(env)).json()
    assert (await connect(env, source["id"]))["oauth"] == "connected"

    invalid(
        await env.admin.post(
            f"{V1}/connectors/google_drive/delete", json={"current_password": "wrong-password"}
        ),
        "current_password",
        "invalid_current_password",
    )
    deleted = await env.admin.post(
        f"{V1}/connectors/google_drive/delete", json={"current_password": ADMIN_PASSWORD}
    )
    assert deleted.status_code == 200, deleted.text
    assert (deleted.json()["source"], deleted.json()["configured"]) == (None, False)
    assert await env.harness.sql("SELECT 1 FROM connector_settings") == []
    assert await env.harness.sql("SELECT 1 FROM secret_references WHERE kind = 'oauth_client_secret'") == []
    view = (await env.admin.get(f"{V1}/data-sources/{source['id']}")).json()
    assert view["credentials"]["status"] == "revoked"
    problem(await create_source(env), 409, "connector_not_configured")


# --- permissions and the administrator's password -------------------------------------------------------


async def test_a_wrong_or_missing_password_changes_nothing(env: Env) -> None:
    invalid(
        await env.admin.put(
            f"{V1}/connectors/google_drive", json={**GOOGLE, "current_password": "wrong-password"}
        ),
        "current_password",
        "invalid_current_password",
    )
    body = {key: value for key, value in GOOGLE.items() if key != "current_password"}
    assert (await env.admin.put(f"{V1}/connectors/google_drive", json=body)).status_code == 422
    assert (
        await env.admin.put(f"{V1}/connectors/google_drive", json={**GOOGLE, "extra": 1})
    ).status_code == 422
    assert await env.harness.sql("SELECT 1 FROM connector_settings") == []
    (denied,) = await env.harness.sql(
        "SELECT outcome, details FROM audit_logs WHERE action = 'connectors.settings_updated'"
    )
    assert (denied[0], denied[1]) == ("denied", {"reason": "invalid_current_password"})


async def test_unknown_connector_types_are_refused(env: Env) -> None:
    for path in ("/connectors/upload", "/connectors/dropbox"):
        assert (await env.admin.put(f"{V1}{path}", json=GOOGLE)).status_code == 422


async def test_only_administrators_see_or_change_connectors(env: Env) -> None:
    await active_user(
        env.harness, env.admin, "manager@example.com", ["member", "knowledge_manager", "auditor"]
    )
    async with env.harness.new_client() as manager:
        assert (await login(manager, "manager@example.com")).status_code == 200
        for method, path, body in [
            ("GET", "/connectors", None),
            ("PUT", "/connectors/google_drive", GOOGLE),
            ("POST", "/connectors/google_drive/delete", {"current_password": ADMIN_PASSWORD}),
        ]:
            response = await manager.request(method, f"{V1}{path}", json=body)
            problem(response, 403, "permission_denied")
    assert await env.harness.sql("SELECT 1 FROM connector_settings") == []


# --- the server configuration wins ----------------------------------------------------------------------


async def test_server_clients_win_and_are_read_only(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> None:
    async with running_auth_app(
        migrated_database_url,
        redis_url,
        tmp_path / "bootstrap",
        google_oauth_client_id=CLIENT_ID,
        google_oauth_client_secret=CLIENT_SECRET,
    ) as harness:
        admin = await setup_admin_client(harness)
        listed = by_type(await admin.get(f"{V1}/connectors"))
        assert (listed["google_drive"]["source"], listed["google_drive"]["configured"]) == ("server", True)
        assert listed["google_drive"]["client_id"] == CLIENT_ID
        assert CLIENT_SECRET not in str(listed)
        problem(
            await admin.put(f"{V1}/connectors/google_drive", json=GOOGLE), 409, "connector_managed_by_server"
        )
        problem(
            await admin.post(
                f"{V1}/connectors/google_drive/delete", json={"current_password": ADMIN_PASSWORD}
            ),
            409,
            "connector_managed_by_server",
        )
        # The other type is still configurable on the page.
        assert (await admin.put(f"{V1}/connectors/microsoft_365", json=MICROSOFT)).status_code == 200
