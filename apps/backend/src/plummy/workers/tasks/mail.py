"""Outgoing mail on the ``mail`` queue, in the ``worker`` (network and the SMTP password, ADR-027 §4).

The message is ``[email]`` (masked in ``argsrepr``); the token is issued here and leaves the process only in
the message. A transient delivery failure (connection, ``4xx``) is retried with a new token; a permanent one
(``5xx``, TLS, authentication, network policy) is recorded and dropped.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Final

from celery import shared_task

from plummy.application.auth.password_reset import ResetMailOutcome
from plummy.application.ports import MailDeliveryError
from plummy.composition import password_reset_mailer
from plummy.core.config import get_settings
from plummy.workers.app import PASSWORD_RESET_MAIL_TASK

logger = logging.getLogger(__name__)

MAX_RETRIES: Final = 2  # three attempts in all
RETRY_DELAYS_SECONDS: Final = (30, 120)


async def send_password_reset(email: str, attempt: int) -> ResetMailOutcome:
    async with password_reset_mailer(get_settings()) as mailer:
        return await mailer.execute(email, attempt=attempt)


def _send(task: Any, email: str) -> str:
    retries = int(task.request.retries)
    try:
        outcome = asyncio.run(send_password_reset(email, retries + 1))
    except MailDeliveryError as exc:
        # The reason and the reply code only: never the address, the server's text or the token.
        logger.warning(
            "password reset mail not delivered",
            extra={"reason": exc.reason, "smtp_code": exc.smtp_code, "transient": exc.transient},
        )
        if exc.transient and retries < MAX_RETRIES:
            raise task.retry(countdown=RETRY_DELAYS_SECONDS[retries]) from None
        return "failed"
    return outcome.value


send_password_reset_mail = shared_task(
    name=PASSWORD_RESET_MAIL_TASK, bind=True, max_retries=MAX_RETRIES, soft_time_limit=120, time_limit=150
)(_send)
