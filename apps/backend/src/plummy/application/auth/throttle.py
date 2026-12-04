"""Attempt limits for login, setup, account activation, sign-in through the IdP, password reset and test
messages (ADR-013 §4, ADR-015, ADR-026 §7, ADR-027 §5, ADR-028 §3).

Counters live in Redis; Redis down → fail closed.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from plummy.application.errors import RateLimitedError, ServiceUnavailableError
from plummy.application.ports import RateLimiter, RateLimiterUnavailableError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Limit:
    name: str
    limit: int
    window_seconds: int


LOGIN_IP_EMAIL_PER_MINUTE = Limit("login:ip_email:1m", 5, 60)
LOGIN_IP_EMAIL_PER_HOUR = Limit("login:ip_email:1h", 20, 3600)
LOGIN_IP_PER_MINUTE = Limit("login:ip:1m", 30, 60)
LOGIN_FAILURES_PER_EMAIL = Limit("login:email_failures:15m", 10, 900)
SETUP_IP_PER_MINUTE = Limit("setup:ip:1m", 5, 60)
ACTIVATION_IP_PER_MINUTE = Limit("activation:ip:1m", 10, 60)
OIDC_START_IP_PER_MINUTE = Limit("oidc:start:ip:1m", 30, 60)
OIDC_CALLBACK_IP_PER_MINUTE = Limit("oidc:callback:ip:1m", 30, 60)
# Reset mail to one address: nobody can flood someone else's mailbox (ADR-027 §5).
RESET_REQUESTS_PER_EMAIL = Limit("password_reset:email:1h", 3, 3600)
# The setup wizard (ADR-028 §3): its page polls the state, so steps get room; a wrong bootstrap token or a
# wrong email code counts as a failure, and failures lock the address out of every step for a while.
SETUP_WIZARD_IP_PER_MINUTE = Limit("setup:wizard:ip:1m", 60, 60)
SETUP_FAILURES_PER_IP = Limit("setup:failures:ip:15m", 10, 900)
# Test messages (wizard and administration page): a relay must not become a way to send mail at will.
MAIL_TESTS_PER_IP = Limit("mail:test:ip:1h", 20, 3600)

UNKNOWN_IP = "unknown"


def _email_key(email: str) -> str:
    # Keys never contain the email in clear text.
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


class AttemptThrottle:
    def __init__(self, limiter: RateLimiter) -> None:
        self._limiter = limiter

    async def before_login(self, *, ip_address: str | None, email: str) -> None:
        ip = ip_address or UNKNOWN_IP
        email_key = _email_key(email)
        checks = [
            (LOGIN_IP_EMAIL_PER_MINUTE, f"{ip}|{email_key}", True),
            (LOGIN_IP_EMAIL_PER_HOUR, f"{ip}|{email_key}", True),
            (LOGIN_IP_PER_MINUTE, ip, True),
            (LOGIN_FAILURES_PER_EMAIL, email_key, False),
        ]
        await self._enforce(checks)

    async def login_failed(self, *, email: str) -> None:
        try:
            await self._limiter.hit(
                f"{LOGIN_FAILURES_PER_EMAIL.name}:{_email_key(email)}",
                limit=LOGIN_FAILURES_PER_EMAIL.limit,
                window_seconds=LOGIN_FAILURES_PER_EMAIL.window_seconds,
            )
        except RateLimiterUnavailableError:
            raise ServiceUnavailableError() from None

    async def login_succeeded(self, *, email: str) -> None:
        """Forget earlier failures. Best effort: the user is already authenticated."""
        try:
            await self._limiter.reset(f"{LOGIN_FAILURES_PER_EMAIL.name}:{_email_key(email)}")
        except RateLimiterUnavailableError:
            logger.warning("could not reset the login failure counter: rate limiter unavailable")

    async def before_setup(self, *, ip_address: str | None) -> None:
        await self._enforce([(SETUP_IP_PER_MINUTE, ip_address or UNKNOWN_IP, True)])

    async def before_setup_step(self, *, ip_address: str | None) -> None:
        ip = ip_address or UNKNOWN_IP
        await self._enforce([(SETUP_WIZARD_IP_PER_MINUTE, ip, True), (SETUP_FAILURES_PER_IP, ip, False)])

    async def setup_failed(self, *, ip_address: str | None) -> None:
        """A wrong bootstrap token or email code in the wizard."""
        try:
            await self._limiter.hit(
                f"{SETUP_FAILURES_PER_IP.name}:{ip_address or UNKNOWN_IP}",
                limit=SETUP_FAILURES_PER_IP.limit,
                window_seconds=SETUP_FAILURES_PER_IP.window_seconds,
            )
        except RateLimiterUnavailableError:
            raise ServiceUnavailableError() from None

    async def before_mail_test(self, *, ip_address: str | None) -> None:
        await self._enforce([(MAIL_TESTS_PER_IP, ip_address or UNKNOWN_IP, True)])

    async def before_activation(self, *, ip_address: str | None) -> None:
        await self._enforce([(ACTIVATION_IP_PER_MINUTE, ip_address or UNKNOWN_IP, True)])

    async def before_oidc_start(self, *, ip_address: str | None) -> None:
        await self._enforce([(OIDC_START_IP_PER_MINUTE, ip_address or UNKNOWN_IP, True)])

    async def before_oidc_callback(self, *, ip_address: str | None) -> None:
        await self._enforce([(OIDC_CALLBACK_IP_PER_MINUTE, ip_address or UNKNOWN_IP, True)])

    async def before_password_reset_request(self, *, ip_address: str | None, email: str) -> None:
        """The ``login`` limits on IP and email, plus three reset mails an hour per address."""
        ip = ip_address or UNKNOWN_IP
        email_key = _email_key(email)
        await self._enforce(
            [
                (LOGIN_IP_EMAIL_PER_MINUTE, f"{ip}|{email_key}", True),
                (LOGIN_IP_EMAIL_PER_HOUR, f"{ip}|{email_key}", True),
                (LOGIN_IP_PER_MINUTE, ip, True),
                (RESET_REQUESTS_PER_EMAIL, email_key, True),
            ]
        )

    async def before_password_reset(self, *, ip_address: str | None) -> None:
        """Completing a reset: the ``activation`` limit (the token cannot be guessed; this bounds hashing)."""
        await self._enforce([(ACTIVATION_IP_PER_MINUTE, ip_address or UNKNOWN_IP, True)])

    async def _enforce(self, checks: list[tuple[Limit, str, bool]]) -> None:
        retry_after = 0
        try:
            for limit, subject, count in checks:
                key = f"{limit.name}:{subject}"
                if count:
                    status = await self._limiter.hit(
                        key, limit=limit.limit, window_seconds=limit.window_seconds
                    )
                else:
                    status = await self._limiter.peek(
                        key, limit=limit.limit, window_seconds=limit.window_seconds
                    )
                if not status.allowed:
                    retry_after = max(retry_after, status.retry_after_seconds)
        except RateLimiterUnavailableError:
            raise ServiceUnavailableError() from None
        if retry_after:
            logger.warning("attempt rate limit exceeded", extra={"limits": [c[0].name for c in checks]})
            raise RateLimitedError(retry_after)
