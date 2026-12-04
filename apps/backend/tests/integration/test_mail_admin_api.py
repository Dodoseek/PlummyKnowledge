"""Mail settings after setup and the account messages (ADR-028 §2, §5) on real PostgreSQL and Redis:
``system.mail.manage`` with the administrator's password, the server configuration wins, invitations and
email-change notices queued with identifiers only."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

from plummy.application.ports import MailDeliveryError, OutgoingMail, RelayConfig
from tests.integration.harness import ADMIN_PASSWORD, Harness, running_auth_app
from tests.integration.rbac import active_user, login, setup_admin_client

pytestmark = pytest.mark.integration

V1 = "/api/v1"
RELAY_PASSWORD = "relay-password-for-tests"
SETTINGS = {
    "host": "smtp.yandex.ru",
    "security": "tls",
    "sender": "kb@example.com",
    "username": "kb@example.com",
    "password": RELAY_PASSWORD,
    "provider": "yandex",
    "current_password": ADMIN_PASSWORD,
}


@dataclass
class Relay:
    configs: list[RelayConfig] = field(default_factory=list)
    sent: list[OutgoingMail] = field(default_factory=list)
    fail_with: MailDeliveryError | None = None

    def create(self, config: RelayConfig) -> Relay:
        self.configs.append(config)
        return self

    async def send(self, mail: OutgoingMail) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append(mail)


@dataclass
class Env:
    harness: Harness
    admin: httpx.AsyncClient
    relay: Relay

    def queued(self) -> list[tuple[str, dict[str, str]]]:
        return [
            tuple(json.loads(base64.b64decode(message["body"]))[0])  # type: ignore[misc]
            for message in reversed(self.harness.queued_messages("mail"))
        ]

    async def configure(self) -> None:
        response = await self.admin.put(f"{V1}/mail/settings", json=SETTINGS)
        assert response.status_code == 200, response.text


def _patch_relay(harness: Harness) -> Relay:
    relay = Relay()
    harness.resources.auth.wizard._mail._factory = relay  # type: ignore[attr-defined]
    return relay


@pytest.fixture
async def env(harness: Harness) -> Env:
    relay = _patch_relay(harness)
    return Env(harness, await setup_admin_client(harness), relay)


# --- settings -------------------------------------------------------------------------------------------


async def test_settings_change_with_the_administrator_password(env: Env) -> None:
    empty = await env.admin.get(f"{V1}/mail/settings")
    assert empty.status_code == 200
    assert empty.headers["cache-control"] == "no-store"
    assert (empty.json()["source"], empty.json()["configured"]) == (None, False)

    response = await env.admin.put(f"{V1}/mail/settings", json=SETTINGS)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["source"], body["host"], body["port"], body["security"]) == (
        "database",
        "smtp.yandex.ru",
        465,
        "tls",
    )
    assert (body["password_configured"], body["configured"], body["verified_at"]) == (True, True, None)
    assert RELAY_PASSWORD not in response.text
    assert "password" not in {key for key in body if key != "password_configured"}

    tested = await env.admin.post(f"{V1}/mail/test", json={"send_to": "me@example.com"})
    assert tested.status_code == 200, tested.text
    assert tested.json()["verified_at"] is not None
    assert [mail.to for mail in env.relay.sent] == ["me@example.com"]
    assert env.relay.configs[0].password is not None
    assert env.relay.configs[0].password.reveal() == RELAY_PASSWORD

    # Password reset now works without a restart.
    config = await env.admin.get(f"{V1}/auth/oidc/config")
    assert config.json()["password_reset_enabled"] is True

    audit = await env.harness.sql(
        "SELECT action, outcome, details FROM audit_logs WHERE action LIKE 'mail.%' ORDER BY created_at"
    )
    assert [(row[0], row[1]) for row in audit] == [
        ("mail.settings_updated", "success"),
        ("mail.tested", "success"),
    ]
    assert audit[0][2] == {"host": "smtp.yandex.ru", "port": 465, "security": "tls", "authentication": True}
    assert RELAY_PASSWORD not in str(await env.harness.sql("SELECT details FROM audit_logs"))


async def test_a_wrong_current_password_changes_nothing(env: Env) -> None:
    response = await env.admin.put(
        f"{V1}/mail/settings", json={**SETTINGS, "current_password": "wrong one 123"}
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "invalid_current_password"
    assert await env.harness.sql("SELECT count(*) FROM mail_settings") == [(0,)]
    denied = await env.harness.sql("SELECT outcome FROM audit_logs WHERE action = 'mail.settings_updated'")
    assert denied == [("denied",)]
    missing = await env.admin.put(
        f"{V1}/mail/settings", json={k: v for k, v in SETTINGS.items() if k != "current_password"}
    )
    assert missing.status_code == 422


async def test_another_server_needs_the_relay_password_again(env: Env) -> None:
    await env.configure()
    response = await env.admin.put(
        f"{V1}/mail/settings", json={**SETTINGS, "host": "evil.example.net", "password": None}
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "password_required"
    current = await env.admin.get(f"{V1}/mail/settings")
    assert current.json()["host"] == "smtp.yandex.ru"


async def test_a_failed_test_message_is_reported(env: Env) -> None:
    await env.configure()
    env.relay.fail_with = MailDeliveryError("tls_failed", transient=False)
    response = await env.admin.post(f"{V1}/mail/test", json={"send_to": "me@example.com"})
    assert (response.status_code, response.json()["code"], response.json()["reason"]) == (
        502,
        "mail_test_failed",
        "tls_failed",
    )
    assert (await env.admin.get(f"{V1}/mail/settings")).json()["verified_at"] is None
    assert await env.harness.sql("SELECT outcome, details FROM audit_logs WHERE action = 'mail.tested'") == [
        ("failure", {"reason": "tls_failed"})
    ]


async def test_the_test_message_is_in_the_administrators_language(env: Env) -> None:
    await env.configure()
    assert (await env.admin.patch(f"{V1}/auth/me", json={"locale": "ru"})).status_code == 200
    response = await env.admin.post(f"{V1}/mail/test", json={"send_to": "me@example.com"})
    assert response.status_code == 200, response.text
    (mail,) = env.relay.sent
    assert mail.subject == "Тестовое письмо PlummyKnowledge"


async def test_test_without_settings_is_a_conflict(env: Env) -> None:
    response = await env.admin.post(f"{V1}/mail/test", json={"send_to": "me@example.com"})
    assert (response.status_code, response.json()["code"]) == (409, "mail_not_configured")


async def test_members_cannot_see_or_change_mail(env: Env) -> None:
    await active_user(
        env.harness, env.admin, "member@example.com", ["member", "knowledge_manager", "auditor"]
    )
    async with env.harness.new_client() as member:
        assert (await login(member, "member@example.com")).status_code == 200
        for method, path, body in [
            ("GET", "/mail/settings", None),
            ("PUT", "/mail/settings", SETTINGS),
            ("POST", "/mail/test", {"send_to": "me@example.com"}),
        ]:
            response = await member.request(method, f"{V1}{path}", json=body)
            assert (response.status_code, response.json()["code"]) == (403, "permission_denied")
    assert env.relay.sent == []


async def test_server_settings_win_and_are_read_only(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> None:
    async with running_auth_app(
        migrated_database_url,
        redis_url,
        tmp_path / "bootstrap",
        smtp_host="relay.example.com",
        smtp_from="kb@example.com",
    ) as harness:
        relay = _patch_relay(harness)
        admin = await setup_admin_client(harness)
        view = (await admin.get(f"{V1}/mail/settings")).json()
        assert (view["source"], view["host"], view["port"], view["configured"]) == (
            "server",
            "relay.example.com",
            587,
            True,
        )
        response = await admin.put(f"{V1}/mail/settings", json=SETTINGS)
        assert (response.status_code, response.json()["code"]) == (409, "mail_managed_by_server")
        assert (await admin.post(f"{V1}/mail/test", json={"send_to": "me@example.com"})).status_code == 200
        assert relay.configs[0].host == "relay.example.com"


# --- invitations and email changes ------------------------------------------------------------------------


async def _create(env: Env, **extra: Any) -> httpx.Response:
    return await env.admin.post(
        f"{V1}/users", json={"email": "new@example.com", "display_name": "New", "roles": ["member"], **extra}
    )


async def test_an_invitation_needs_mail(env: Env) -> None:
    response = await _create(env, send_invitation=True)
    assert (response.status_code, response.json()["code"]) == (409, "mail_not_configured")
    assert await env.harness.sql("SELECT count(*) FROM users WHERE email = 'new@example.com'") == [(0,)]


async def test_create_with_an_invitation_returns_no_link(env: Env) -> None:
    await env.configure()
    response = await _create(env, send_invitation=True)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["activation"], body["invitation_queued"]) == (None, True)
    user_id = body["user"]["id"]
    admin_id = (await env.admin.get(f"{V1}/auth/me")).json()["user"]["id"]
    assert env.queued() == [("invitation", {"user_id": user_id, "by": admin_id})]
    # The worker issues the token: none exists yet.
    assert await env.harness.sql("SELECT count(*) FROM user_activation_tokens") == [(0,)]

    without = await env.admin.post(
        f"{V1}/users", json={"email": "plain@example.com", "display_name": "Plain"}
    )
    assert without.json()["invitation_queued"] is False
    assert without.json()["activation"]["url"].startswith("https://testserver/activate#token=")


async def test_resend_an_invitation(env: Env) -> None:
    await env.configure()
    created = await _create(env)
    user_id = created.json()["user"]["id"]
    response = await env.admin.post(f"{V1}/users/{user_id}/invitation")
    assert response.status_code == 202, response.text
    assert response.content == b""
    assert [template for template, _ in env.queued()] == ["invitation"]
    actions = await env.harness.sql(
        "SELECT details FROM audit_logs WHERE action = 'user.activation.reissued'"
    )
    assert actions == [({"by_email": True},)]


async def test_an_invitation_only_for_invited_users(env: Env) -> None:
    await env.configure()
    user_id = await active_user(env.harness, env.admin, "active@example.com", ["member"])
    response = await env.admin.post(f"{V1}/users/{user_id}/invitation")
    assert response.status_code in (400, 409)
    missing = await env.admin.post(f"{V1}/users/00000000-0000-7000-8000-000000000000/invitation")
    assert missing.status_code == 404
    assert env.queued() == []


async def test_an_email_change_notifies_the_old_address(env: Env) -> None:
    await env.configure()
    user_id = await active_user(env.harness, env.admin, "old@example.com", ["member"])
    response = await env.admin.patch(f"{V1}/users/{user_id}", json={"email": "new-address@example.com"})
    assert response.status_code == 200, response.text
    assert env.queued() == [("email_changed", {"user_id": user_id, "old_email": "old@example.com"})]


async def test_no_notice_without_mail(env: Env) -> None:
    user_id = await active_user(env.harness, env.admin, "old@example.com", ["member"])
    response = await env.admin.patch(f"{V1}/users/{user_id}", json={"email": "new-address@example.com"})
    assert response.status_code == 200
    assert env.queued() == []
