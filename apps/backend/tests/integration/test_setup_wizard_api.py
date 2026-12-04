"""The step-by-step setup wizard on real PostgreSQL and Redis (ADR-028 §3, SECURITY_MODEL.md §4.5).

The relay is an in-memory fake behind the instance's ``MailSenderFactory``; the email code is issued by the
worker's use case (``SendSetupCode``) from the queued message, as ``worker-mail`` would.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

from plummy.application.mail.dispatch import MAIL_MAX_ATTEMPTS
from plummy.application.ports import MailDeliveryError, OutgoingMail, RelayConfig
from plummy.application.setup.wizard import SendSetupCode
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.integration.harness import Harness, running_auth_app

pytestmark = pytest.mark.integration

V1 = "/api/v1"
ADMIN = {"email": "Owner@Example.com", "display_name": "Owner", "password": "a long admin password 1"}
RELAY_PASSWORD = "relay-password-for-tests"
MAIL = {
    "host": "smtp.example.com",
    "security": "starttls",
    "sender": "KB <kb@example.com>",
    "username": "kb@example.com",
    "password": RELAY_PASSWORD,
    "provider": "gmail",
}
CODE = re.compile(r"^ {4}(\d{6})$", re.MULTILINE)


@dataclass
class Relay:
    """The instance's ``MailSenderFactory`` and the sender it creates, in memory."""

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

    def last_code(self) -> str:
        match = CODE.search(self.sent[-1].text)
        assert match is not None, self.sent[-1].text
        return match.group(1)


@dataclass
class Wizard:
    harness: Harness
    relay: Relay
    token: str
    client: httpx.AsyncClient

    async def call(self, method: str, path: str, token: str | None = None, **body: Any) -> httpx.Response:
        body["bootstrap_token"] = self.token if token is None else token
        return await self.client.request(method, f"{V1}/setup/{path}", json=body)

    async def ok(self, method: str, path: str, **body: Any) -> dict[str, Any]:
        response = await self.call(method, path, **body)
        assert response.status_code in (200, 201), response.text
        assert response.headers["cache-control"] == "no-store"
        result: dict[str, Any] = response.json()
        return result

    async def up_to_mail(self) -> None:
        await self.ok("PUT", "organization", name="Acme")
        await self.ok("PUT", "mail", **MAIL)
        await self.ok("POST", "mail/test", send_to="owner@example.com")

    async def up_to_code(self) -> str:
        await self.up_to_mail()
        await self.ok("PUT", "administrator", **ADMIN)
        assert await self.deliver() == ["sent"]
        return self.relay.last_code()

    def queued(self) -> list[tuple[str, dict[str, str]]]:
        messages = []
        for message in reversed(self.harness.queued_messages("mail")):  # the oldest is the last
            (template, params), _, _ = json.loads(base64.b64decode(message["body"]))
            messages.append((template, params))
        return messages

    async def deliver(self) -> list[str]:
        """What ``worker-mail`` does with every queued code message (then the queue is empty)."""
        worker = SendSetupCode(
            SqlAlchemyUnitOfWorkFactory(self.harness.resources.session_factory),
            SystemClock(),
            self.relay,
            max_attempts=MAIL_MAX_ATTEMPTS,
        )
        outcomes = []
        for template, params in self.queued():
            assert template == "setup_code"
            assert set(params) == {"requested_at"}  # no code, no address in the broker
            outcomes.append(await worker.execute(params, 1))
        await self._clear_queue()
        return outcomes

    async def _clear_queue(self) -> None:
        from redis.asyncio import Redis

        redis = Redis.from_url(self.harness.settings.redis_url.get_secret_value())
        try:
            await redis.delete(f"{self.harness.job_namespace}mail")
        finally:
            await redis.aclose()

    async def audit(self, action: str) -> list[tuple[str, dict[str, Any]]]:
        rows = await self.harness.sql(
            "SELECT outcome, details FROM audit_logs WHERE action = :action ORDER BY created_at",
            action=action,
        )
        return [(row[0], row[1]) for row in rows]


def _patch_relay(harness: Harness) -> Relay:
    relay = Relay()
    harness.resources.auth.wizard._mail._factory = relay  # type: ignore[attr-defined]
    return relay


@pytest.fixture
async def wizard(harness: Harness) -> AsyncIterator[Wizard]:
    relay = _patch_relay(harness)
    token = await harness.issue_bootstrap_token()
    async with harness.new_client() as client:
        yield Wizard(harness, relay, token, client)


# --- positive -------------------------------------------------------------------------------------------


async def test_the_whole_wizard_creates_a_confirmed_administrator(wizard: Wizard) -> None:
    state = await wizard.ok("POST", "wizard")
    assert state["step"] == "organization"
    assert state["mail"]["source"] is None
    assert state["public_url"] == "https://testserver"
    assert state["secrets_configured"] is True

    state = await wizard.ok("PUT", "organization", name="  Acme   Corp ")
    assert (state["step"], state["organization_name"]) == ("mail", "Acme Corp")

    state = await wizard.ok("PUT", "mail", **MAIL)
    assert state["step"] == "mail"
    assert state["mail"]["password_configured"] is True
    assert state["mail_verified"] is False
    assert RELAY_PASSWORD not in json.dumps(state)

    state = await wizard.ok("POST", "mail/test", send_to="owner@example.com")
    assert (state["step"], state["mail_verified"]) == ("administrator", True)
    assert state["mail"]["verified_at"] is not None
    (test_mail,) = wizard.relay.sent
    assert test_mail.to == "owner@example.com"
    assert wizard.relay.configs[0].password is not None
    assert wizard.relay.configs[0].password.reveal() == RELAY_PASSWORD

    state = await wizard.ok("PUT", "administrator", **ADMIN)
    assert state["step"] == "verification"
    assert state["administrator"] == {"email": "owner@example.com", "display_name": "Owner", "locale": None}
    assert state["code"]["delivery"] == "pending"
    assert ADMIN["password"] not in json.dumps(state)
    # Not an account yet: nobody can sign in before the code.
    assert await wizard.harness.sql("SELECT count(*) FROM users") == [(0,)]

    assert await wizard.deliver() == ["sent"]
    code_mail = wizard.relay.sent[-1]
    assert code_mail.to == "owner@example.com"
    assert "Acme Corp" in code_mail.text
    code = wizard.relay.last_code()
    state = await wizard.ok("POST", "wizard")
    assert state["code"]["delivery"] == "sent"
    assert state["code"]["attempts_left"] == 5
    # Only hashes in the database.
    [(code_hash, password_hash)] = await wizard.harness.sql(
        "SELECT setup_code_hash, setup_admin_password_hash FROM instance_state"
    )
    assert code.encode() not in bytes(code_hash)
    assert password_hash.startswith("$argon2id$")

    response = await wizard.call("POST", "complete", code=f" {code} ")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user"]["email"] == "owner@example.com"
    assert body["roles"] == ["admin"]
    assert "system.mail.manage" in body["permissions"]
    assert response.headers["set-cookie"].startswith("__Host-pk_session=")
    me = await wizard.client.get(f"{V1}/auth/me")
    assert me.json()["user"]["display_name"] == "Owner"

    status = await wizard.client.get(f"{V1}/setup/status")
    assert status.json()["status"] == "initialized"
    [row] = await wizard.harness.sql(
        "SELECT bootstrap_token_hash, setup_admin_email, setup_admin_password_hash, setup_code_hash, "
        "setup_code_delivery, setup_mail_verified_at, setup_admin_locale FROM instance_state"
    )
    assert tuple(row) == (None,) * 7
    # Mail stays configured for password reset and invitations.
    config = await wizard.client.get(f"{V1}/auth/oidc/config")
    assert config.json()["password_reset_enabled"] is True

    actions = {row[0] for row in await wizard.harness.sql("SELECT action FROM audit_logs")}
    assert {
        "setup.organization_set",
        "setup.mail_saved",
        "setup.mail_tested",
        "setup.administrator_set",
        "setup.code_sent",
        "setup.completed",
    } <= actions
    log = json.dumps([list(map(str, row)) for row in await wizard.harness.sql("SELECT * FROM audit_logs")])
    for secret in (code, RELAY_PASSWORD, ADMIN["password"], wizard.token):
        assert secret not in log


async def test_the_language_picked_in_the_wizard_is_the_administrators(wizard: Wizard) -> None:
    """ADR-029 §3, §6: the test message and the code go out in it, and the account keeps it."""
    await wizard.ok("PUT", "organization", name="Acme")
    await wizard.ok("PUT", "mail", **MAIL)
    await wizard.ok("POST", "mail/test", send_to="owner@example.com", locale="ru")
    assert wizard.relay.sent[-1].subject == "Тестовое письмо PlummyKnowledge"

    state = await wizard.ok("PUT", "administrator", **ADMIN, locale="ru")
    assert state["administrator"]["locale"] == "ru"
    assert await wizard.deliver() == ["sent"]
    code_mail = wizard.relay.sent[-1]
    assert code_mail.subject == "Код подтверждения PlummyKnowledge"
    assert "Код действует 15 минут." in code_mail.text

    response = await wizard.call("POST", "complete", code=wizard.relay.last_code())
    assert response.status_code == 201, response.text
    assert response.json()["user"]["locale"] == "ru"
    assert await wizard.harness.sql("SELECT locale FROM users") == [("ru",)]


async def test_without_a_language_the_wizard_mails_in_english(wizard: Wizard) -> None:
    code = await wizard.up_to_code()
    assert wizard.relay.sent[-1].subject == "Your PlummyKnowledge confirmation code"
    response = await wizard.call("POST", "complete", code=code)
    assert response.json()["user"]["locale"] is None


@pytest.mark.parametrize("locale", ["russian", "RU", "ru_RU", "", "x" * 36])
async def test_a_malformed_language_is_refused(wizard: Wizard, locale: str) -> None:
    await wizard.up_to_mail()
    response = await wizard.call("PUT", "administrator", **ADMIN, locale=locale)
    assert response.status_code == 422, response.text
    assert await wizard.harness.sql("SELECT setup_admin_email FROM instance_state") == [(None,)]
    test = await wizard.call("POST", "mail/test", send_to="owner@example.com", locale=locale)
    assert test.status_code == 422, test.text


async def test_the_wizard_resumes_where_it_stopped(wizard: Wizard) -> None:
    await wizard.up_to_mail()
    async with wizard.harness.new_client() as reloaded:
        response = await reloaded.post(f"{V1}/setup/wizard", json={"bootstrap_token": wizard.token})
    assert response.json()["step"] == "administrator"
    assert response.json()["organization_name"] == "Acme"


async def test_resend_after_the_cooldown_replaces_the_code(wizard: Wizard) -> None:
    first = await wizard.up_to_code()
    response = await wizard.call("POST", "administrator/code")
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) > 0

    await wizard.harness.sql(
        "UPDATE instance_state SET setup_code_requested_at = setup_code_requested_at - interval '61 seconds'"
    )
    await wizard.ok("POST", "administrator/code")
    assert await wizard.deliver() == ["sent"]
    second = wizard.relay.last_code()
    if second != first:
        response = await wizard.call("POST", "complete", code=first)
        assert response.status_code == 400
    assert (await wizard.call("POST", "complete", code=second)).status_code == 201


# --- negative: the token and the order of the steps --------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "wizard", {}),
        ("PUT", "organization", {"name": "Evil"}),
        ("PUT", "mail", MAIL),
        ("POST", "mail/test", {"send_to": "x@example.com"}),
        ("PUT", "administrator", ADMIN),
        ("POST", "administrator/code", {}),
        ("POST", "complete", {"code": "123456"}),
    ],
)
async def test_every_step_needs_the_bootstrap_token(
    wizard: Wizard, method: str, path: str, body: dict[str, Any]
) -> None:
    for token in ("x" * 43, "short"):
        response = await wizard.call(method, path, token=token, **body)
        assert (response.status_code, response.json()["code"]) == (403, "setup_token_invalid")
    missing = await wizard.client.request(method, f"{V1}/setup/{path}", json=body)
    assert missing.status_code == 422
    assert wizard.relay.sent == []
    assert await wizard.harness.sql("SELECT count(*) FROM mail_settings") == [(0,)]
    assert await wizard.harness.sql("SELECT data FROM application_settings") == [({},)]
    assert len(await wizard.audit("setup.step.rejected")) == 2


async def test_an_expired_token_is_rejected(wizard: Wizard) -> None:
    await wizard.harness.sql(
        "UPDATE instance_state SET bootstrap_token_expires_at = now() - interval '1 second'"
    )
    response = await wizard.call("POST", "wizard")
    assert (response.status_code, response.json()["code"]) == (403, "setup_token_invalid")


async def test_steps_cannot_be_skipped(wizard: Wizard) -> None:
    response = await wizard.call("PUT", "administrator", **ADMIN)
    assert (response.status_code, response.json()["code"]) == (409, "setup_mail_not_verified")
    response = await wizard.call("POST", "administrator/code")
    assert (response.status_code, response.json()["code"]) == (409, "setup_mail_not_verified")
    response = await wizard.call("POST", "complete", code="123456")
    assert (response.status_code, response.json()["code"]) == (409, "setup_administrator_missing")

    await wizard.ok("PUT", "organization", name="Acme")
    await wizard.ok("PUT", "mail", **MAIL)  # saved, not tested
    response = await wizard.call("PUT", "administrator", **ADMIN)
    assert response.json()["code"] == "setup_mail_not_verified"
    assert await wizard.harness.sql("SELECT count(*) FROM users") == [(0,)]


async def test_changing_mail_after_the_test_needs_a_new_test(wizard: Wizard) -> None:
    await wizard.up_to_mail()
    state = await wizard.ok("PUT", "mail", **{**MAIL, "password": None, "sender": "kb2@example.com"})
    assert (state["step"], state["mail_verified"]) == ("mail", False)
    # Another server without the password again: refused, nothing changed.
    response = await wizard.call("PUT", "mail", **{**MAIL, "host": "evil.example.net", "password": None})
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "password_required"
    state = await wizard.ok("POST", "wizard")
    assert state["mail"]["host"] == "smtp.example.com"


async def test_a_failed_test_message_leaves_mail_unverified(wizard: Wizard) -> None:
    await wizard.ok("PUT", "organization", name="Acme")
    await wizard.ok("PUT", "mail", **MAIL)
    wizard.relay.fail_with = MailDeliveryError("auth_failed", transient=False, smtp_code=535)
    response = await wizard.call("POST", "mail/test", send_to="owner@example.com")
    assert response.status_code == 502
    problem = response.json()
    assert (problem["code"], problem["reason"], problem["smtp_code"]) == (
        "mail_test_failed",
        "auth_failed",
        "535",
    )
    assert RELAY_PASSWORD not in response.text
    assert (await wizard.ok("POST", "wizard"))["mail_verified"] is False
    assert await wizard.audit("setup.mail_tested") == [("failure", {"reason": "auth_failed"})]


@pytest.mark.parametrize(
    ("field", "value"),
    [("host", "smtp://relay:25"), ("sender", "a@b.c, d@e.f"), ("port", 0), ("security", "none")],
)
async def test_invalid_mail_settings_are_refused(wizard: Wizard, field: str, value: Any) -> None:
    await wizard.ok("PUT", "organization", name="Acme")
    response = await wizard.call("PUT", "mail", **{**MAIL, field: value})
    assert response.status_code == 422
    assert await wizard.harness.sql("SELECT count(*) FROM mail_settings") == [(0,)]


async def test_a_weak_administrator_password_is_refused_before_any_code(wizard: Wizard) -> None:
    await wizard.up_to_mail()
    response = await wizard.call("PUT", "administrator", **{**ADMIN, "password": "short"})
    assert response.status_code == 422
    assert wizard.queued() == []


# --- negative: the code ---------------------------------------------------------------------------------


async def test_five_wrong_codes_burn_the_code(wizard: Wizard) -> None:
    code = await wizard.up_to_code()
    wrong = "000000" if code != "000000" else "111111"
    for left in (4, 3, 2, 1, 0):
        response = await wizard.call("POST", "complete", code=wrong)
        assert (response.status_code, response.json()["code"]) == (400, "setup_code_invalid")
        assert response.json()["attempts_left"] == str(left)
    response = await wizard.call("POST", "complete", code=code)
    assert response.status_code == 400  # the right code no longer works
    assert await wizard.harness.sql("SELECT count(*) FROM users") == [(0,)]
    assert len(await wizard.audit("setup.code_rejected")) == 6


async def test_malformed_codes_cost_an_attempt(wizard: Wizard) -> None:
    await wizard.up_to_code()
    for code in ("12345", "1234567", "abcdef", "\uff11\uff12\uff13\uff14\uff15\uff16"):  # full-width digits
        assert (await wizard.call("POST", "complete", code=code)).status_code == 400
    state = await wizard.ok("POST", "wizard")
    assert state["code"]["attempts_left"] == 1


async def test_an_expired_code_is_refused(wizard: Wizard) -> None:
    code = await wizard.up_to_code()
    await wizard.harness.sql("UPDATE instance_state SET setup_code_expires_at = now() - interval '1 second'")
    response = await wizard.call("POST", "complete", code=code)
    assert response.status_code == 400
    assert response.json()["attempts_left"] == "0"


async def test_a_new_administrator_email_invalidates_the_code(wizard: Wizard) -> None:
    code = await wizard.up_to_code()
    await wizard.ok("PUT", "administrator", **{**ADMIN, "email": "other@example.com"})
    response = await wizard.call("POST", "complete", code=code)
    assert response.status_code == 400
    assert await wizard.deliver() == ["sent"]
    assert wizard.relay.sent[-1].to == "other@example.com"


async def test_a_stale_code_message_sends_nothing(wizard: Wizard) -> None:
    await wizard.up_to_mail()
    await wizard.ok("PUT", "administrator", **ADMIN)
    stale = wizard.queued()
    await wizard._clear_queue()
    await wizard.ok("PUT", "administrator", **{**ADMIN, "email": "other@example.com"})
    worker = SendSetupCode(
        SqlAlchemyUnitOfWorkFactory(wizard.harness.resources.session_factory),
        SystemClock(),
        wizard.relay,
        max_attempts=MAIL_MAX_ATTEMPTS,
    )
    before = len(wizard.relay.sent)
    assert await worker.execute(stale[0][1], 1) == "stale"
    assert len(wizard.relay.sent) == before


async def test_a_failed_code_delivery_is_shown(wizard: Wizard) -> None:
    await wizard.up_to_mail()
    await wizard.ok("PUT", "administrator", **ADMIN)
    wizard.relay.fail_with = MailDeliveryError("rejected", transient=False, smtp_code=550)
    with pytest.raises(MailDeliveryError):
        await wizard.deliver()
    state = await wizard.ok("POST", "wizard")
    assert state["code"]["delivery"] == "failed"
    assert state["code"]["attempts_left"] == 0


async def test_concurrent_completion_creates_one_administrator(wizard: Wizard) -> None:
    code = await wizard.up_to_code()
    async with wizard.harness.new_client() as other:
        body = {"bootstrap_token": wizard.token, "code": code}
        responses = await asyncio.gather(
            wizard.client.post(f"{V1}/setup/complete", json=body),
            other.post(f"{V1}/setup/complete", json=body),
        )
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert await wizard.harness.sql("SELECT count(*) FROM users") == [(1,)]


async def test_after_completion_every_step_is_closed(wizard: Wizard) -> None:
    code = await wizard.up_to_code()
    assert (await wizard.call("POST", "complete", code=code)).status_code == 201
    for method, path, body in [
        ("POST", "wizard", {}),
        ("PUT", "organization", {"name": "Evil"}),
        ("PUT", "mail", MAIL),
        ("PUT", "administrator", ADMIN),
        ("POST", "complete", {"code": code}),
    ]:
        response = await wizard.call(method, path, **body)
        assert response.status_code in (403, 409), (path, response.text)
    old = await wizard.harness.initialize(wizard.token)
    assert old.status_code in (403, 409)
    assert await wizard.harness.sql("SELECT count(*) FROM users") == [(1,)]


# --- other configurations -------------------------------------------------------------------------------


async def test_cli_only_setup_disables_the_wizard(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> None:
    async with running_auth_app(
        migrated_database_url, redis_url, tmp_path / "bootstrap", setup_mode="cli_only"
    ) as harness:
        token = await harness.issue_bootstrap_token()
        response = await harness.client.post(f"{V1}/setup/wizard", json={"bootstrap_token": token})
        assert response.status_code == 404


async def test_mail_managed_by_the_server_is_only_tested(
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
        token = await harness.issue_bootstrap_token()
        wizard = Wizard(harness, relay, token, harness.client)
        state = await wizard.ok("PUT", "organization", name="Acme")
        assert (state["mail"]["source"], state["mail"]["host"]) == ("server", "relay.example.com")
        response = await wizard.call("PUT", "mail", **MAIL)
        assert (response.status_code, response.json()["code"]) == (409, "mail_managed_by_server")
        state = await wizard.ok("POST", "mail/test", send_to="owner@example.com")
        assert (state["step"], state["mail_verified"]) == ("administrator", True)
        assert relay.configs[0].host == "relay.example.com"
