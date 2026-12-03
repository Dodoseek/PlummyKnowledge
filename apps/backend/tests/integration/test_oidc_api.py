"""``/api/v1/auth/oidc/*``, ``PASSWORD_LOGIN_ENABLED`` and ``password_not_set`` over HTTP (ADR-026,
API_CONTRACTS §2.2) on real PostgreSQL and Redis, with the real ``OidcClient`` against a fake provider."""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from plummy.cli.app import main
from plummy.core.logging import JsonFormatter
from tests.fake_http import serve
from tests.fake_oidc import CLIENT_ID, CLIENT_SECRET, FakeOidc, identity_config
from tests.integration.harness import ADMIN_EMAIL, ADMIN_PASSWORD, Harness, running_auth_app
from tests.integration.rbac import CSRF_HEADER, invite, login, setup_admin_client

pytestmark = pytest.mark.integration

V1 = "/api/v1"
SESSION_COOKIE = "__Host-pk_session"
BINDING_COOKIE = "__Host-pk_oidc"
EMAIL = "ada@example.com"


@dataclass
class Env:
    harness: Harness
    fake: FakeOidc

    @property
    def admin(self) -> httpx.AsyncClient:
        return self.harness.client


AppFactory = Callable[..., AbstractAsyncContextManager[Env]]


@pytest.fixture
def oidc_app(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AppFactory:
    @asynccontextmanager
    async def start(**overrides: Any) -> AsyncIterator[Env]:
        fake = FakeOidc()
        async with serve(fake.handle) as server:
            fake.port = server.port
            config = tmp_path / "plummy.toml"
            config.write_text(identity_config(server.port))
            settings: dict[str, Any] = {
                "config_file": config,
                "oidc_issuer": fake.issuer,
                "oidc_client_id": CLIENT_ID,
                "oidc_client_secret": CLIENT_SECRET,
                "oidc_display_name": "Acme SSO",
                **overrides,
            }
            async with running_auth_app(
                migrated_database_url, redis_url, tmp_path / "bootstrap", **settings
            ) as harness:
                await setup_admin_client(harness)
                yield Env(harness=harness, fake=fake)

    return start


@pytest.fixture
async def env(oidc_app: AppFactory) -> AsyncIterator[Env]:
    async with oidc_app() as running:
        yield running


async def _start(browser: httpx.AsyncClient, return_to: str | None = None) -> httpx.Response:
    params = {"return_to": return_to} if return_to else {}
    return await browser.get(f"{V1}/auth/oidc/start", params=params)


async def _sign_in(
    env: Env, browser: httpx.AsyncClient, return_to: str | None = None, **claims: Any
) -> httpx.Response:
    started = await _start(browser, return_to)
    assert started.status_code == 302, started.text
    location = started.headers["location"]
    code = env.fake.authorize(location, **claims)
    state = parse_qs(urlsplit(location).query)["state"][0]
    return await browser.get(f"{V1}/auth/oidc/callback", params={"code": code, "state": state})


def _set_cookies(response: httpx.Response) -> dict[str, str]:
    """``Set-Cookie`` headers by cookie name."""
    return {header.split("=", 1)[0]: header for header in response.headers.get_list("set-cookie")}


# --- config -------------------------------------------------------------------------------------------


async def test_config_tells_the_login_page_what_to_offer(env: Env) -> None:
    async with env.harness.new_client() as anonymous:
        response = await anonymous.get(f"{V1}/auth/oidc/config")
    assert response.status_code == 200
    assert response.json() == {
        "enabled": True,
        "display_name": "Acme SSO",
        "password_login_enabled": True,
        "password_reset_enabled": False,  # no mail relay in this environment (ADR-027)
    }
    assert response.headers["cache-control"] == "no-store"


async def test_without_a_provider_config_is_disabled_and_the_legs_are_not_found(harness: Harness) -> None:
    async with harness.new_client() as anonymous:
        config = await anonymous.get(f"{V1}/auth/oidc/config")
        start = await anonymous.get(f"{V1}/auth/oidc/start")
        callback = await anonymous.get(f"{V1}/auth/oidc/callback", params={"state": "s" * 43, "code": "c"})
    assert config.json() == {
        "enabled": False,
        "display_name": None,
        "password_login_enabled": True,
        "password_reset_enabled": False,
    }
    assert (start.status_code, start.json()["code"]) == (404, "not_found")
    assert (callback.status_code, callback.json()["code"]) == (404, "not_found")


# --- the browser round trip -----------------------------------------------------------------------------


async def test_start_redirects_to_the_provider_with_a_binding_cookie(env: Env) -> None:
    async with env.harness.new_client() as browser:
        response = await _start(browser)
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == env.fake.issuer + "/auth"
    query = parse_qs(location.query)
    assert query["redirect_uri"] == ["https://testserver/api/v1/auth/oidc/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert {"state", "nonce", "code_challenge"} <= query.keys()
    cookie = _set_cookies(response)[BINDING_COOKIE].lower()
    for attribute in ("httponly", "secure", "samesite=lax", "path=/", "max-age=600"):
        assert attribute in cookie
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"


async def test_a_full_sign_in_sets_the_session_and_clears_the_binding(env: Env) -> None:
    await invite(env.admin, EMAIL, display_name="Ada", roles=["member"])
    async with env.harness.new_client() as browser:
        callback = await _sign_in(env, browser, return_to="/chat", sub="ada-1", email=EMAIL)
        assert callback.status_code == 302, callback.text
        assert callback.headers["location"] == "/chat"
        assert callback.headers["referrer-policy"] == "no-referrer"
        cookies = _set_cookies(callback)
        assert SESSION_COOKIE in cookies
        assert "max-age=0" in cookies[BINDING_COOKIE].lower() or "expires=" in cookies[BINDING_COOKIE].lower()
        assert BINDING_COOKIE not in browser.cookies

        me = await browser.get(f"{V1}/auth/me")
        assert me.status_code == 200
        assert me.json()["user"]["email"] == EMAIL
        browser.headers[CSRF_HEADER] = me.json()["csrf_token"]
        sessions = (await browser.get(f"{V1}/auth/sessions")).json()["items"]
        assert [item["auth_method"] for item in sessions] == ["oidc"]

        # No password: changing it is a conflict, not a sign-out.
        change = await browser.post(
            f"{V1}/auth/password/change",
            json={"current_password": "anything long enough", "new_password": "another long one 42"},
        )
        assert (change.status_code, change.json()["code"]) == (409, "password_not_set")
        assert (await browser.get(f"{V1}/auth/me")).status_code == 200

    sessions = (await env.admin.get(f"{V1}/auth/sessions")).json()["items"]
    assert [item["auth_method"] for item in sessions] == ["password"]


async def test_a_code_brought_into_another_browser_does_not_sign_it_in(env: Env) -> None:
    """Login CSRF: the victim's browser has no binding cookie of the attacker's sign-in."""
    await invite(env.admin, EMAIL, display_name="Ada")
    async with env.harness.new_client() as attacker, env.harness.new_client() as victim:
        started = await _start(attacker)
        location = started.headers["location"]
        code = env.fake.authorize(location, sub="ada-1", email=EMAIL)
        state = parse_qs(urlsplit(location).query)["state"][0]
        response = await victim.get(f"{V1}/auth/oidc/callback", params={"code": code, "state": state})
        assert response.status_code == 302
        assert response.headers["location"] == "/login?error=oidc_failed"
        assert SESSION_COOKIE not in _set_cookies(response)
        assert (await victim.get(f"{V1}/auth/me")).status_code == 401


async def test_provider_errors_are_reduced_to_fixed_codes(env: Env) -> None:
    async with env.harness.new_client() as browser:
        started = await _start(browser)
        state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
        response = await browser.get(
            f"{V1}/auth/oidc/callback",
            params={"state": state, "error": "access_denied", "error_description": "<script>secret</script>"},
        )
    assert response.headers["location"] == "/login?error=oidc_denied"
    assert "secret" not in response.text
    audit = str(await env.harness.sql("SELECT details FROM audit_logs WHERE action = 'auth.login.failed'"))
    assert "secret" not in audit


async def test_a_refused_first_sign_in_goes_back_to_the_login_page(env: Env) -> None:
    async with env.harness.new_client() as browser:
        response = await _sign_in(env, browser, sub="stranger", email="stranger@example.com")
    assert response.headers["location"] == "/login?error=oidc_not_linked"
    assert SESSION_COOKIE not in _set_cookies(response)


async def test_start_and_callback_are_limited_per_address(env: Env) -> None:
    async with env.harness.new_client() as browser:
        for _ in range(30):
            assert (await _start(browser)).status_code == 302
        limited = await _start(browser)
    assert (limited.status_code, limited.json()["code"]) == (429, "rate_limited")
    assert "retry-after" in limited.headers


# --- PASSWORD_LOGIN_ENABLED=false ------------------------------------------------------------------------


async def test_password_sign_in_and_activation_links_can_be_turned_off(oidc_app: AppFactory) -> None:
    async with oidc_app(password_login_enabled=False) as env:
        async with env.harness.new_client() as browser:
            refused = await login(browser, ADMIN_EMAIL, ADMIN_PASSWORD)
            assert (refused.status_code, refused.json()["code"]) == (403, "password_login_disabled")
            # Refused before the password is looked at: a wrong one gives the same answer.
            wrong = await login(browser, ADMIN_EMAIL, "not the password at all")
            assert (wrong.status_code, wrong.json()["code"]) == (403, "password_login_disabled")
            config = await browser.get(f"{V1}/auth/oidc/config")
            assert config.json()["password_login_enabled"] is False
            activate = await browser.post(
                f"{V1}/auth/activate", json={"token": "t" * 43, "password": "a long enough password"}
            )
            assert (activate.status_code, activate.json()["code"]) == (403, "password_login_disabled")

        created = await env.admin.post(f"{V1}/users", json={"email": EMAIL, "display_name": "Ada"})
        assert created.status_code == 201, created.text
        assert created.json()["activation"] is None
        assert await env.harness.sql("SELECT 1 FROM user_activation_tokens") == []
        user_id = created.json()["user"]["id"]
        reissue = await env.admin.post(f"{V1}/users/{user_id}/activation")
        assert (reissue.status_code, reissue.json()["code"]) == (403, "password_login_disabled")

        # The invited user signs in through the provider instead.
        async with env.harness.new_client() as browser:
            signed_in = await _sign_in(env, browser, sub="ada-1", email=EMAIL)
            assert signed_in.headers["location"] == "/"
            assert (await browser.get(f"{V1}/auth/me")).status_code == 200


# --- Instance Settings and CLI ---------------------------------------------------------------------------


async def test_system_settings_report_the_provider_without_its_secret(oidc_app: AppFactory) -> None:
    async with oidc_app(oidc_provisioning="auto", oidc_allowed_email_domains=["example.com"]) as env:
        response = await env.admin.get(f"{V1}/system/settings")
    assert response.status_code == 200
    assert response.json()["auth"] == {
        "password_login_enabled": True,
        "oidc": {
            "enabled": True,
            "issuer": env.fake.issuer,
            "display_name": "Acme SSO",
            "provisioning": "auto",
            "allowed_email_domains": ["example.com"],
            "redirect_uri": "https://testserver/api/v1/auth/oidc/callback",
            "client_secret": {"configured": True},
        },
    }
    assert CLIENT_SECRET not in response.text


async def test_system_settings_without_a_provider(harness: Harness) -> None:
    admin = await setup_admin_client(harness)
    auth = (await admin.get(f"{V1}/system/settings")).json()["auth"]
    assert auth["password_login_enabled"] is True
    assert auth["oidc"]["enabled"] is False
    assert auth["oidc"]["client_secret"] == {"configured": False}
    assert auth["oidc"]["redirect_uri"] == "https://testserver/api/v1/auth/oidc/callback"


def _cli(harness: Harness, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), settings=harness.settings, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


async def test_cli_checks_the_provider(env: Env) -> None:
    code, out, err = await asyncio.to_thread(_cli, env.harness, "oidc", "check")
    assert (code, err) == (0, "")
    assert f"Issuer: {env.fake.issuer}" in out
    assert "Redirect URI to register: https://testserver/api/v1/auth/oidc/callback" in out
    assert CLIENT_SECRET not in out

    env.fake.discovery_overrides["issuer"] = "https://impostor.example/realms/acme"
    code, out, err = await asyncio.to_thread(_cli, env.harness, "oidc", "check")
    assert code == 1
    assert err.startswith("error: identity provider:")


async def test_cli_reports_a_missing_configuration(harness: Harness) -> None:
    code, _, err = await asyncio.to_thread(_cli, harness, "oidc", "check")
    assert code == 1
    assert "OIDC is not configured" in err


# --- identities in the user card (ADR-026 §4) -----------------------------------------------------------


async def _linked_user(env: Env) -> tuple[str, httpx.AsyncClient]:
    """An invited user who signed in through the provider; returns the id and the signed-in browser."""
    created = await invite(env.admin, EMAIL, display_name="Ada")
    browser = env.harness.new_client()
    response = await _sign_in(env, browser, sub="ada-1", email=EMAIL)
    assert response.headers["location"] == "/", response.headers["location"]
    return str(created["user"]["id"]), browser


async def test_the_user_card_shows_identities_without_the_subject(env: Env) -> None:
    user_id, browser = await _linked_user(env)
    await browser.aclose()
    card = (await env.admin.get(f"{V1}/users/{user_id}")).json()
    assert card["has_password"] is False
    assert card["status"] == "active"
    response = await env.admin.get(f"{V1}/users/{user_id}/identities")
    assert response.status_code == 200
    [identity] = response.json()["items"]
    assert set(identity) == {"id", "issuer", "email", "created_at", "last_login_at"}
    assert (identity["issuer"], identity["email"]) == (env.fake.issuer, EMAIL)
    assert "ada-1" not in response.text
    me = (await env.admin.get(f"{V1}/auth/me")).json()["user"]["id"]
    assert (await env.admin.get(f"{V1}/users/{me}")).json()["has_password"] is True
    assert (await env.admin.get(f"{V1}/users/{me}/identities")).json() == {"items": []}


async def test_unlinking_revokes_only_the_provider_sessions(env: Env) -> None:
    user_id, browser = await _linked_user(env)
    # The same user also has a password session (a password set by the server operator, say).
    await env.harness.sql(
        "UPDATE users SET password_hash = (SELECT password_hash FROM users WHERE email = :admin) "
        "WHERE id = CAST(:id AS uuid)",
        admin=ADMIN_EMAIL,
        id=user_id,
    )
    async with env.harness.new_client() as password_browser:
        assert (await login(password_browser, EMAIL, ADMIN_PASSWORD)).status_code == 200
        [identity] = (await env.admin.get(f"{V1}/users/{user_id}/identities")).json()["items"]
        response = await env.admin.delete(f"{V1}/users/{user_id}/identities/{identity['id']}")
        assert response.status_code == 204, response.text

        assert (await browser.get(f"{V1}/auth/me")).json()["code"] == "session_revoked"
        assert (await password_browser.get(f"{V1}/auth/me")).status_code == 200
    await browser.aclose()
    assert (await env.admin.get(f"{V1}/users/{user_id}/identities")).json() == {"items": []}
    rows = await env.harness.sql(
        "SELECT auth_method, revoke_reason FROM sessions "
        "WHERE user_id = CAST(:id AS uuid) ORDER BY created_at",
        id=user_id,
    )
    assert [tuple(row) for row in rows] == [("oidc", "identity_unlinked"), ("password", None)]
    [(details,)] = await env.harness.sql(
        "SELECT details FROM audit_logs WHERE action = 'user.identity.unlinked'"
    )
    assert details["sessions_revoked"] == 1
    assert details["issuer"] == env.fake.issuer
    assert "ada-1" not in str(details)
    # Unlinking corrects a link; the next sign-in through the provider links again by the verified email.
    async with env.harness.new_client() as again:
        assert (await _sign_in(env, again, sub="ada-2", email=EMAIL)).headers["location"] == "/"
    [relinked] = (await env.admin.get(f"{V1}/users/{user_id}/identities")).json()["items"]
    assert relinked["id"] != identity["id"]


async def test_another_users_identity_is_not_found(env: Env) -> None:
    user_id, browser = await _linked_user(env)
    await browser.aclose()
    [identity] = (await env.admin.get(f"{V1}/users/{user_id}/identities")).json()["items"]
    other = await invite(env.admin, "grace@example.com", display_name="Grace")
    other_id = other["user"]["id"]
    for path in (
        f"{V1}/users/{other_id}/identities/{identity['id']}",
        f"{V1}/users/{user_id}/identities/00000000-0000-7000-8000-000000000000",
        f"{V1}/users/00000000-0000-7000-8000-000000000000/identities/{identity['id']}",
    ):
        response = await env.admin.delete(path)
        assert (response.status_code, response.json()["code"]) == (404, "not_found"), path
    assert len((await env.admin.get(f"{V1}/users/{user_id}/identities")).json()["items"]) == 1
    missing = await env.admin.get(f"{V1}/users/00000000-0000-7000-8000-000000000000/identities")
    assert missing.status_code == 404


async def test_identities_need_the_user_permissions(env: Env) -> None:
    user_id, browser = await _linked_user(env)
    try:
        browser.headers[CSRF_HEADER] = (await browser.get(f"{V1}/auth/me")).json()["csrf_token"]
        listed = await browser.get(f"{V1}/users/{user_id}/identities")
        assert (listed.status_code, listed.json()["code"]) == (403, "permission_denied")
        [identity] = (await env.admin.get(f"{V1}/users/{user_id}/identities")).json()["items"]
        unlink = await browser.delete(f"{V1}/users/{user_id}/identities/{identity['id']}")
        assert (unlink.status_code, unlink.json()["code"]) == (403, "permission_denied")
    finally:
        await browser.aclose()


# --- logs (SECURITY_MODEL §14) ------------------------------------------------------------------------


async def test_no_code_token_or_subject_of_the_provider_is_logged(
    env: Env, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every log record of a sign-in, a replayed code and an error from the provider, at DEBUG and rendered by
    the production JSON formatter, is searched for the values of the flow (log canaries of Phase 12.5)."""
    caplog.set_level(logging.DEBUG)
    subject = "canary-subject-Qe71"
    id_tokens: list[str] = []
    sign = env.fake.sign

    def recording_sign(claims: dict[str, Any], **kwargs: Any) -> str:
        token = sign(claims, **kwargs)
        id_tokens.append(token)
        return token

    monkeypatch.setattr(env.fake, "sign", recording_sign)
    await invite(env.admin, EMAIL, display_name="Ada", roles=["member"])
    sensitive = [CLIENT_SECRET, "fake-oidc-access-token", "fake-oidc-refresh-token", subject]

    async with env.harness.new_client() as browser:
        started = await _start(browser)
        location = started.headers["location"]
        query = parse_qs(urlsplit(location).query)
        code = env.fake.authorize(location, sub=subject, email=EMAIL)
        sensitive += [code, query["state"][0], query["nonce"][0], query["code_challenge"][0]]
        sensitive += [cookie.value for cookie in browser.cookies.jar if cookie.value]
        callback = await browser.get(
            f"{V1}/auth/oidc/callback", params={"code": code, "state": query["state"][0]}
        )
        assert callback.headers["location"] == "/"
        sensitive += [cookie.value for cookie in browser.cookies.jar if cookie.value]

    # The same code again, in a new browser: refused.
    async with env.harness.new_client() as other:
        replay_start = await _start(other)
        replay_state = parse_qs(urlsplit(replay_start.headers["location"]).query)["state"][0]
        replayed = await other.get(f"{V1}/auth/oidc/callback", params={"code": code, "state": replay_state})
        assert replayed.headers["location"] == "/login?error=oidc_failed"
        # The provider reports an error with a description of its own.
        error_start = await _start(other)
        error_state = parse_qs(urlsplit(error_start.headers["location"]).query)["state"][0]
        described = await other.get(
            f"{V1}/auth/oidc/callback",
            params={
                "error": "canary-error-Wd58",
                "error_description": "canary-detail-Np33",
                "state": error_state,
            },
        )
        assert described.headers["location"].startswith("/login?error=")
        sensitive += [replay_state, error_state, "canary-error-Wd58", "canary-detail-Np33"]

    assert id_tokens, "the provider issued an ID token"
    sensitive += id_tokens
    # The test's own HTTP client logs the URLs it calls, query included; the server logs the path only
    # (``plummy.access``) and runs without the uvicorn access log, so those records are not the server's.
    server_records = [
        record
        for record in caplog.records
        if not (record.name == "httpx" and "https://testserver/" in record.getMessage())
    ]
    formatter = JsonFormatter()
    text = "\n".join(formatter.format(record) for record in server_records)
    assert any(record.name == "plummy.access" for record in server_records), "positive control"
    assert [value for value in sensitive if value in text] == []
