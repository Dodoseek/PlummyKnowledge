"""Password reset use cases on real PostgreSQL and Redis (ADR-027): the worker's token and message, the
one-time link, refusals that all look alike, revoked sessions, limits, and no token or address in the database
or audit log. The HTTP routes are covered by ``test_password_reset_api.py``."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field

import pytest

from plummy.application.auth.password_reset import (
    CompletePasswordReset,
    CompletePasswordResetCommand,
    PasswordResetAvailability,
    RequestPasswordReset,
    ResetMailOutcome,
    SendPasswordResetMail,
)
from plummy.application.auth.throttle import AttemptThrottle
from plummy.application.errors import (
    InvalidInputError,
    NotFoundError,
    PasswordLoginDisabledError,
    PasswordResetTokenInvalidError,
    RateLimitedError,
)
from plummy.application.ports import MailDeliveryError, OutgoingMail
from plummy.application.security import ClientInfo
from plummy.core.security import hash_token
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.redis.rate_limiter import RedisRateLimiter
from tests.integration.harness import Harness, fast_hasher

pytestmark = pytest.mark.integration

EMAIL = "ada@example.com"
OLD_PASSWORD = "old password for ada 1"
NEW_PASSWORD = "brand new password for ada"
PUBLIC_URL = "https://testserver"
CLIENT = ClientInfo(ip_address="203.0.113.7", user_agent="pytest")
LINK = re.compile(r"https://testserver/reset-password#token=([A-Za-z0-9_-]{43})")
# Issued 31 minutes ago: expired a minute ago.
EXPIRE = (
    "UPDATE password_reset_tokens "
    "SET created_at = now() - interval '31 minutes', expires_at = now() - interval '1 minute'"
)
ON = PasswordResetAvailability(mail_configured=True, password_login_enabled=True)


@dataclass
class Outbox:
    sent: list[OutgoingMail] = field(default_factory=list)
    fail_with: MailDeliveryError | None = None

    async def send(self, mail: OutgoingMail) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append(mail)

    def token(self, index: int = -1) -> str:
        match = LINK.search(self.sent[index].text)
        assert match is not None, self.sent[index].text
        return match.group(1)


@dataclass
class Env:
    harness: Harness
    outbox: Outbox
    mailer: SendPasswordResetMail
    complete: CompletePasswordReset

    async def reset(self, token: str, password: str = NEW_PASSWORD) -> int:
        return await self.complete.execute(CompletePasswordResetCommand(token, password, CLIENT))

    async def audit(self, action: str) -> list[tuple[str, dict[str, object], object]]:
        rows = await self.harness.sql(
            "SELECT outcome, details, target_id FROM audit_logs WHERE action = :action ORDER BY created_at",
            action=action,
        )
        return [(row[0], row[1], row[2]) for row in rows]


@pytest.fixture
async def env(harness: Harness) -> Env:
    resources = harness.resources
    uow = SqlAlchemyUnitOfWorkFactory(resources.session_factory)
    throttle = AttemptThrottle(RedisRateLimiter(resources.redis))
    outbox = Outbox()
    mailer = SendPasswordResetMail(
        uow, SystemClock(), outbox, public_url=PUBLIC_URL, password_login_enabled=True
    )
    complete = CompletePasswordReset(uow, SystemClock(), fast_hasher(), throttle, ON)
    return Env(harness, outbox, mailer, complete)


async def _user(env: Env, email: str = EMAIL) -> str:
    return await env.harness.create_user(email, OLD_PASSWORD, "member")


async def _login(env: Env, password: str) -> int:
    client = env.harness.new_client()
    try:
        response = await client.post("/api/v1/auth/login", json={"email": EMAIL, "password": password})
        return response.status_code
    finally:
        await client.aclose()


# --- positive -------------------------------------------------------------------------------------------


async def test_reset_sets_the_password_and_revokes_every_session(env: Env) -> None:
    user_id = await _user(env)
    browser = env.harness.new_client()
    assert (
        await browser.post("/api/v1/auth/login", json={"email": EMAIL, "password": OLD_PASSWORD})
    ).status_code == 200

    assert await env.mailer.execute(EMAIL) is ResetMailOutcome.SENT
    (mail,) = env.outbox.sent
    assert mail.to == EMAIL
    assert "expires in 30 minutes" in mail.text
    token = env.outbox.token()
    # Only the hash is stored.
    rows = await env.harness.sql("SELECT token_hash, expires_at - created_at FROM password_reset_tokens")
    assert [(bytes(rows[0][0]), rows[0][1].total_seconds())] == [(hash_token(token), 1800.0)]

    assert await env.reset(token) == 1
    assert (await browser.get("/api/v1/auth/me")).status_code == 401  # the old session is gone
    await browser.aclose()
    assert await _login(env, OLD_PASSWORD) == 401
    assert await _login(env, NEW_PASSWORD) == 200
    assert await env.harness.sql("SELECT count(*) FROM password_reset_tokens") == [(0,)]
    reasons = await env.harness.sql(
        "SELECT revoke_reason FROM sessions WHERE user_id = CAST(:id AS uuid) AND revoked_at IS NOT NULL",
        id=user_id,
    )
    assert reasons == [("password_reset",)]
    ((outcome, details, target),) = await env.audit("auth.password.reset")
    assert (outcome, details, str(target)) == ("success", {"sessions_revoked": 1}, user_id)
    ((outcome, details, _),) = await env.audit("auth.password.reset_requested")
    assert (outcome, details) == ("success", {"attempt": 1})


async def test_the_message_is_in_the_users_language(env: Env) -> None:
    user_id = await _user(env)
    await env.harness.sql("UPDATE users SET locale = 'ru' WHERE id = CAST(:id AS uuid)", id=user_id)
    assert await env.mailer.execute(EMAIL) is ResetMailOutcome.SENT
    (mail,) = env.outbox.sent
    assert mail.subject == "Сброс пароля PlummyKnowledge"  # noqa: RUF001 - Russian text
    assert "действует 30 минут:" in mail.text
    assert await env.reset(env.outbox.token()) == 0  # the link works; no session to revoke


# --- negative: the link ---------------------------------------------------------------------------------


async def test_a_link_works_once(env: Env) -> None:
    await _user(env)
    await env.mailer.execute(EMAIL)
    token = env.outbox.token()
    await env.reset(token)
    with pytest.raises(PasswordResetTokenInvalidError):
        await env.reset(token, "yet another password 42")
    assert await _login(env, NEW_PASSWORD) == 200


async def test_concurrent_use_of_one_link_succeeds_once(env: Env) -> None:
    await _user(env)
    await env.mailer.execute(EMAIL)
    token = env.outbox.token()
    passwords = [f"concurrent new password {n}" for n in range(4)]
    results = await asyncio.gather(
        *(env.reset(token, password) for password in passwords), return_exceptions=True
    )
    winners = [password for password, result in zip(passwords, results, strict=True) if result == 0]
    assert len(winners) == 1, results
    assert all(isinstance(result, PasswordResetTokenInvalidError) for result in results if result != 0), (
        results
    )
    assert await _login(env, winners[0]) == 200
    outcomes = [outcome for outcome, _, _ in await env.audit("auth.password.reset")]
    assert sorted(outcomes) == ["denied", "denied", "denied", "success"]


@pytest.mark.parametrize("token", ["", "short", "x" * 43, "A" * 42 + "!", "a" * 500])
async def test_unknown_or_malformed_tokens_are_refused(env: Env, token: str) -> None:
    await _user(env)
    with pytest.raises(PasswordResetTokenInvalidError) as caught:
        await env.reset(token)
    assert str(caught.value) == "The password reset link is invalid or has expired."


async def test_an_expired_link_is_refused(env: Env) -> None:
    user_id = await _user(env)
    await env.mailer.execute(EMAIL)
    await env.harness.sql(EXPIRE)
    with pytest.raises(PasswordResetTokenInvalidError):
        await env.reset(env.outbox.token())
    ((outcome, details, target),) = await env.audit("auth.password.reset")
    assert (outcome, details, str(target)) == ("denied", {"reason": "expired"}, user_id)
    assert await _login(env, OLD_PASSWORD) == 200


async def test_a_new_link_replaces_the_previous_one(env: Env) -> None:
    await _user(env)
    await env.mailer.execute(EMAIL)
    await env.mailer.execute(EMAIL, attempt=2)  # a retry skips the cooldown
    first, second = env.outbox.token(0), env.outbox.token(1)
    assert first != second
    with pytest.raises(PasswordResetTokenInvalidError):
        await env.reset(first)
    await env.reset(second)


async def test_a_password_change_after_the_link_voids_it(env: Env) -> None:
    await _user(env)
    await env.mailer.execute(EMAIL)
    await env.harness.sql("UPDATE users SET password_changed_at = now() WHERE email = :email", email=EMAIL)
    with pytest.raises(PasswordResetTokenInvalidError):
        await env.reset(env.outbox.token())
    assert (await env.audit("auth.password.reset"))[0][1] == {"reason": "password_changed"}


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET status = 'disabled' WHERE email = :email",
        "UPDATE users SET deleted_at = now() WHERE email = :email",
    ],
)
async def test_a_disabled_or_deleted_user_cannot_use_the_link(env: Env, change: str) -> None:
    await _user(env)
    await env.mailer.execute(EMAIL)
    await env.harness.sql(change, email=EMAIL)
    with pytest.raises(PasswordResetTokenInvalidError):
        await env.reset(env.outbox.token())
    assert (await env.audit("auth.password.reset"))[0][1] == {"reason": "not_eligible"}


async def test_a_weak_password_keeps_the_link_usable(env: Env) -> None:
    await _user(env)
    await env.mailer.execute(EMAIL)
    with pytest.raises(InvalidInputError):
        await env.reset(env.outbox.token(), "short")
    with pytest.raises(InvalidInputError):
        await env.reset(env.outbox.token(), EMAIL)
    assert await env.reset(env.outbox.token()) == 0
    assert await _login(env, NEW_PASSWORD) == 200


# --- negative: who gets a message -----------------------------------------------------------------------


async def test_unknown_address_gets_nothing_and_is_not_recorded_in_clear(env: Env) -> None:
    assert await env.mailer.execute("nobody@example.com") is ResetMailOutcome.UNKNOWN_EMAIL
    assert env.outbox.sent == []
    ((outcome, details, target),) = await env.audit("auth.password.reset_requested")
    assert (outcome, details, target) == ("denied", {"reason": "unknown_email"}, None)
    assert "nobody@example.com" not in json.dumps(
        [row[0] for row in await env.harness.sql("SELECT details FROM audit_logs")]
    )


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET status = 'invited', password_hash = NULL WHERE email = :email",
        "UPDATE users SET status = 'disabled' WHERE email = :email",
        # Signs in through the identity provider only (ADR-026): no password to reset.
        "UPDATE users SET password_hash = NULL WHERE email = :email",
    ],
)
async def test_users_who_may_not_reset_get_nothing(env: Env, change: str) -> None:
    await _user(env)
    await env.harness.sql(change, email=EMAIL)
    assert await env.mailer.execute(EMAIL) is ResetMailOutcome.NOT_ELIGIBLE
    assert env.outbox.sent == []
    assert await env.harness.sql("SELECT count(*) FROM password_reset_tokens") == [(0,)]


async def test_a_second_request_within_a_minute_sends_nothing(env: Env) -> None:
    await _user(env)
    assert await env.mailer.execute(EMAIL) is ResetMailOutcome.SENT
    assert await env.mailer.execute(EMAIL) is ResetMailOutcome.COOLDOWN
    assert len(env.outbox.sent) == 1
    await env.harness.sql("UPDATE password_reset_tokens SET created_at = now() - interval '61 seconds'")
    assert await env.mailer.execute(EMAIL) is ResetMailOutcome.SENT


async def test_expired_tokens_of_other_users_are_cleaned_up(env: Env) -> None:
    await _user(env)
    await _user(env, "bob@example.com")
    await env.mailer.execute("bob@example.com")
    await env.harness.sql(EXPIRE)
    await env.mailer.execute(EMAIL)
    assert await env.harness.sql("SELECT count(*) FROM password_reset_tokens") == [(1,)]


async def test_nothing_is_sent_when_turned_off_after_the_request(env: Env) -> None:
    await _user(env)
    uow = SqlAlchemyUnitOfWorkFactory(env.harness.resources.session_factory)
    off = SendPasswordResetMail(
        uow, SystemClock(), env.outbox, public_url=PUBLIC_URL, password_login_enabled=False
    )
    assert await off.execute(EMAIL) is ResetMailOutcome.DISABLED
    no_mail = SendPasswordResetMail(
        uow, SystemClock(), None, public_url=PUBLIC_URL, password_login_enabled=True
    )
    assert await no_mail.execute(EMAIL) is ResetMailOutcome.DISABLED
    assert env.outbox.sent == []


# --- delivery failures ----------------------------------------------------------------------------------


async def test_a_transient_failure_keeps_the_link_for_the_retry(env: Env) -> None:
    await _user(env)
    env.outbox.fail_with = MailDeliveryError("connection_failed", transient=True)
    with pytest.raises(MailDeliveryError):
        await env.mailer.execute(EMAIL)
    assert await env.harness.sql("SELECT count(*) FROM password_reset_tokens") == [(1,)]
    env.outbox.fail_with = None
    assert await env.mailer.execute(EMAIL, attempt=2) is ResetMailOutcome.SENT
    outcomes = [(row[0], row[1]) for row in await env.audit("auth.password.reset_requested")]
    assert outcomes == [
        ("failure", {"reason": "connection_failed", "attempt": 1}),
        ("success", {"attempt": 2}),
    ]


async def test_a_permanent_failure_leaves_no_usable_link(env: Env) -> None:
    await _user(env)
    env.outbox.fail_with = MailDeliveryError("rejected", transient=False, smtp_code=550)
    with pytest.raises(MailDeliveryError):
        await env.mailer.execute(EMAIL)
    assert await env.harness.sql("SELECT count(*) FROM password_reset_tokens") == [(0,)]
    ((outcome, details, _),) = await env.audit("auth.password.reset_requested")
    assert (outcome, details) == ("failure", {"reason": "rejected", "attempt": 1, "smtp_code": 550})


# --- the request (API side) -----------------------------------------------------------------------------


def _request(env: Env, availability: PasswordResetAvailability = ON) -> RequestPasswordReset:
    resources = env.harness.resources
    return RequestPasswordReset(
        availability, AttemptThrottle(RedisRateLimiter(resources.redis)), resources.jobs
    )


async def test_request_queues_the_address_masked(env: Env) -> None:
    await _request(env).execute(email=" Ada@Example.com ", client=CLIENT)
    (message,) = env.harness.queued_messages("mail")
    assert message["headers"]["task"] == "plummy.mail.send"
    assert message["headers"]["argsrepr"] == "['password_reset', '***']"
    assert EMAIL not in json.dumps(message["headers"])


async def test_request_limits_mail_to_one_address(env: Env) -> None:
    request = _request(env)
    for index in range(3):
        client = ClientInfo(ip_address=f"203.0.113.{index + 10}")
        await request.execute(email=EMAIL, client=client)
    with pytest.raises(RateLimitedError):
        await request.execute(email=EMAIL, client=ClientInfo(ip_address="203.0.113.99"))
    await request.execute(email="bob@example.com", client=ClientInfo(ip_address="203.0.113.99"))


async def test_request_validates_the_address(env: Env) -> None:
    with pytest.raises(InvalidInputError):
        await _request(env).execute(email="not an address", client=CLIENT)
    assert env.harness.queued_messages("mail") == []


async def test_turned_off_reset(env: Env) -> None:
    no_mail = PasswordResetAvailability(mail_configured=False, password_login_enabled=True)
    with pytest.raises(NotFoundError):
        await _request(env, no_mail).execute(email=EMAIL, client=CLIENT)
    no_password = PasswordResetAvailability(mail_configured=True, password_login_enabled=False)
    with pytest.raises(PasswordLoginDisabledError):
        await _request(env, no_password).execute(email=EMAIL, client=CLIENT)
    uow = SqlAlchemyUnitOfWorkFactory(env.harness.resources.session_factory)
    throttle = AttemptThrottle(RedisRateLimiter(env.harness.resources.redis))
    for availability, error in ((no_mail, NotFoundError), (no_password, PasswordLoginDisabledError)):
        complete = CompletePasswordReset(uow, SystemClock(), fast_hasher(), throttle, availability)
        with pytest.raises(error):
            await complete.execute(CompletePasswordResetCommand("x" * 43, NEW_PASSWORD, CLIENT))
