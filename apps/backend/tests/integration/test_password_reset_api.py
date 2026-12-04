"""``POST /auth/password/reset-request`` and ``POST /auth/password/reset`` (ADR-027 §3) on real PostgreSQL and
Redis: the same answer for every address, the whole flow through the queued message and the worker's use case,
the switches, limits, ``password_reset_enabled``, ``system/settings`` and log canaries."""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from plummy.application.auth.password_reset import ResetMailOutcome, SendPasswordResetMail
from plummy.application.ports import OutgoingMail
from plummy.core.logging import JsonFormatter
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.integration.harness import Harness, running_auth_app
from tests.integration.rbac import CSRF_HEADER, login, setup_admin_client

pytestmark = pytest.mark.integration

V1 = "/api/v1"
EMAIL = "ada@example.com"
OLD_PASSWORD = "old password for ada 1"
NEW_PASSWORD = "brand new password for ada"
RELAY_PASSWORD = "canary-relay-password-Zr42"
LINK = re.compile(r"/reset-password#token=([A-Za-z0-9_-]{43})")
MAIL = {"smtp_host": "smtp.example.com", "smtp_from": "kb@example.com"}

AppFactory = Callable[..., AbstractAsyncContextManager[Harness]]


@pytest.fixture
def reset_app(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AppFactory:
    @asynccontextmanager
    async def start(**overrides: Any) -> AsyncIterator[Harness]:
        settings = {**MAIL, "smtp_username": "relay", "smtp_password": RELAY_PASSWORD, **overrides}
        async with running_auth_app(
            migrated_database_url, redis_url, tmp_path / "bootstrap", **settings
        ) as harness:
            await setup_admin_client(harness)
            yield harness

    return start


@pytest.fixture
async def harness(reset_app: AppFactory) -> AsyncIterator[Harness]:
    async with reset_app() as running:
        yield running


class Outbox:
    def __init__(self) -> None:
        self.sent: list[OutgoingMail] = []

    async def send(self, mail: OutgoingMail) -> None:
        self.sent.append(mail)


def _queued_emails(harness: Harness) -> list[str]:
    """The addresses in the ``mail`` queue in the order they were queued: what the worker would receive."""
    emails = []
    # kombu pushes to the head of the Redis list: the oldest message is the last.
    for message in reversed(harness.queued_messages("mail")):
        (template, params), _, _ = json.loads(base64.b64decode(message["body"]))
        assert template == "password_reset"
        emails.append(params["email"])
    return emails


async def _run_worker(harness: Harness, outbox: Outbox) -> list[ResetMailOutcome]:
    """The worker's use case for every queued message, with an in-memory relay."""
    mailer = SendPasswordResetMail(
        SqlAlchemyUnitOfWorkFactory(harness.resources.session_factory),
        SystemClock(),
        outbox,
        public_url=harness.settings.public_url,
        password_login_enabled=True,
    )
    return [await mailer.execute(email) for email in _queued_emails(harness)]


async def _request(harness: Harness, email: str, **kwargs: Any) -> Any:
    async with harness.new_client(**kwargs) as anonymous:
        return await anonymous.post(f"{V1}/auth/password/reset-request", json={"email": email})


async def _reset(harness: Harness, token: str, password: str = NEW_PASSWORD) -> Any:
    async with harness.new_client() as anonymous:
        return await anonymous.post(f"{V1}/auth/password/reset", json={"token": token, "password": password})


# --- the whole flow -------------------------------------------------------------------------------------


async def test_forgotten_password_is_reset_through_the_link(harness: Harness) -> None:
    await harness.create_user(EMAIL, OLD_PASSWORD, "member")
    browser = harness.new_client()
    assert (await login(browser, EMAIL, OLD_PASSWORD)).status_code == 200

    requested = await _request(harness, EMAIL)
    assert requested.status_code == 202
    assert requested.content == b""
    assert requested.headers["cache-control"] == "no-store"
    assert _queued_emails(harness) == [EMAIL]

    outbox = Outbox()
    assert await _run_worker(harness, outbox) == [ResetMailOutcome.SENT]
    match = LINK.search(outbox.sent[0].text)
    assert match is not None
    assert outbox.sent[0].text.count("https://testserver/reset-password#token=") == 1

    reset = await _reset(harness, match.group(1))
    assert reset.status_code == 204, reset.text
    assert "set-cookie" not in reset.headers  # no session: the user signs in
    assert (await browser.get(f"{V1}/auth/me")).status_code == 401
    await browser.aclose()
    async with harness.new_client() as fresh:
        assert (await login(fresh, EMAIL, OLD_PASSWORD)).status_code == 401
        assert (await login(fresh, EMAIL, NEW_PASSWORD)).status_code == 200

    again = await _reset(harness, match.group(1), "another new password 7")
    assert again.status_code == 400
    assert again.json()["code"] == "password_reset_token_invalid"


async def test_every_address_gets_the_same_answer(harness: Harness) -> None:
    await harness.create_user(EMAIL, OLD_PASSWORD, "member")
    await harness.create_user("off@example.com", OLD_PASSWORD, "member")
    await harness.sql("UPDATE users SET status = 'disabled' WHERE email = 'off@example.com'")
    answers = [
        await _request(harness, address)
        for address in (EMAIL, "nobody@example.com", "off@example.com", "admin@example.com")
    ]
    assert {(r.status_code, r.content) for r in answers} == {(202, b"")}
    assert len({tuple(sorted(r.headers.keys())) for r in answers}) == 1
    outbox = Outbox()
    outcomes = await _run_worker(harness, outbox)
    assert outcomes == [
        ResetMailOutcome.SENT,
        ResetMailOutcome.UNKNOWN_EMAIL,
        ResetMailOutcome.NOT_ELIGIBLE,
        ResetMailOutcome.SENT,  # administrators may reset by mail too (ADR-027, Security considerations)
    ]
    assert [mail.to for mail in outbox.sent] == [EMAIL, "admin@example.com"]


# --- errors ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("reset-request", {"email": "a@example.com", "extra": 1}),
        ("reset-request", {}),
        ("reset-request", {"email": "x" * 400}),
        ("reset", {"token": "t", "password": "p", "extra": 1}),
        ("reset", {"token": "x" * 200, "password": "p"}),
    ],
)
async def test_malformed_bodies_are_rejected(harness: Harness, path: str, body: dict[str, Any]) -> None:
    async with harness.new_client() as anonymous:
        response = await anonymous.post(f"{V1}/auth/password/{path}", json=body)
    assert response.status_code == 422


async def test_invalid_address_is_a_validation_error(harness: Harness) -> None:
    response = await _request(harness, "not an address")
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "invalid_email"
    assert _queued_emails(harness) == []


async def test_requests_need_the_trusted_origin(harness: Harness) -> None:
    for path, body in (
        ("reset-request", {"email": EMAIL}),
        ("reset", {"token": "x" * 43, "password": NEW_PASSWORD}),
    ):
        async with harness.new_client(headers={"Origin": "https://evil.example"}) as foreign:
            response = await foreign.post(f"{V1}/auth/password/{path}", json=body)
        assert (response.status_code, response.json()["code"]) == (403, "csrf_failed")
    assert _queued_emails(harness) == []


async def test_weak_password_is_a_validation_error_and_keeps_the_link(harness: Harness) -> None:
    await harness.create_user(EMAIL, OLD_PASSWORD, "member")
    await _request(harness, EMAIL)
    outbox = Outbox()
    await _run_worker(harness, outbox)
    match = LINK.search(outbox.sent[0].text)
    assert match is not None
    weak = await _reset(harness, match.group(1), "short")
    assert weak.status_code == 422
    assert weak.json()["errors"][0]["field"] == "body.password"
    assert (await _reset(harness, match.group(1))).status_code == 204


async def test_reset_request_is_limited_per_address(harness: Harness) -> None:
    for _ in range(3):
        assert (await _request(harness, EMAIL)).status_code == 202
    limited = await _request(harness, EMAIL)
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) > 0


async def test_completing_is_limited_per_address(harness: Harness) -> None:
    statuses = [(await _reset(harness, "x" * 43)).status_code for _ in range(11)]
    assert statuses[:10] == [400] * 10
    assert statuses[10] == 429


# --- switches -------------------------------------------------------------------------------------------


async def test_without_mail_the_routes_do_not_exist(reset_app: AppFactory) -> None:
    async with reset_app(smtp_host=None, smtp_from=None, smtp_username=None, smtp_password=None) as harness:
        assert (await _request(harness, EMAIL)).status_code == 404
        assert (await _reset(harness, "x" * 43)).status_code == 404
        async with harness.new_client() as anonymous:
            config = (await anonymous.get(f"{V1}/auth/oidc/config")).json()
        assert config["password_reset_enabled"] is False
        smtp = (await harness.client.get(f"{V1}/system/settings")).json()["smtp"]
        assert smtp == {
            "configured": False,
            "host": None,
            "port": None,
            "security": None,
            "sender": None,
            "auth": {"configured": False},
        }


async def test_with_password_sign_in_off_the_routes_refuse(reset_app: AppFactory) -> None:
    async with reset_app(password_login_enabled=False) as harness:
        for response in (await _request(harness, EMAIL), await _reset(harness, "x" * 43)):
            assert (response.status_code, response.json()["code"]) == (403, "password_login_disabled")
        async with harness.new_client() as anonymous:
            config = (await anonymous.get(f"{V1}/auth/oidc/config")).json()
        assert config["password_reset_enabled"] is False


async def test_login_page_and_system_settings_show_mail(harness: Harness) -> None:
    async with harness.new_client() as anonymous:
        config = (await anonymous.get(f"{V1}/auth/oidc/config")).json()
    assert config["password_reset_enabled"] is True
    response = await harness.client.get(f"{V1}/system/settings")
    assert response.json()["smtp"] == {
        "configured": True,
        "host": "smtp.example.com",
        "port": 587,
        "security": "starttls",
        "sender": "kb@example.com",
        "auth": {"configured": True},
    }
    assert RELAY_PASSWORD not in response.text
    assert "relay" not in json.dumps(response.json()["smtp"])


async def test_system_settings_need_the_permission(harness: Harness) -> None:
    await harness.create_user(EMAIL, OLD_PASSWORD, "member")
    async with harness.new_client() as member:
        await login(member, EMAIL, OLD_PASSWORD)
        assert CSRF_HEADER in member.headers
        assert (await member.get(f"{V1}/system/settings")).status_code == 403


# --- logs -----------------------------------------------------------------------------------------------


async def test_no_token_password_or_address_is_logged(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    await harness.create_user(EMAIL, OLD_PASSWORD, "member")
    await _request(harness, EMAIL)
    await _request(harness, "nobody-canary@example.com")
    outbox = Outbox()
    await _run_worker(harness, outbox)
    match = LINK.search(outbox.sent[0].text)
    assert match is not None
    token = match.group(1)
    await _reset(harness, token)
    await _reset(harness, token)
    sensitive = [token, NEW_PASSWORD, RELAY_PASSWORD, EMAIL, "nobody-canary@example.com"]
    server_records = [
        record
        for record in caplog.records
        if not (record.name == "httpx" and "https://testserver/" in record.getMessage())
    ]
    text = "\n".join(JsonFormatter().format(record) for record in server_records)
    assert any(record.name == "plummy.access" for record in server_records), "positive control"
    assert [value for value in sensitive if value in text] == []
    audit = json.dumps([row[0] for row in await harness.sql("SELECT details FROM audit_logs")])
    assert [value for value in sensitive if value in audit] == []
