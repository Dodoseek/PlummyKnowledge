"""Outgoing mail on the ``mail`` queue, in ``worker-mail`` (network and the relay password, ADR-028 §4).

The message is ``[template, params]`` (``params`` masked in ``argsrepr``); tokens and codes are issued here
and leave the process only in the message. A transient delivery failure (connection, ``4xx``) is retried (the
use case issues a new token); a permanent one (``5xx``, TLS, authentication, network policy) is recorded and
dropped.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Final

from celery import shared_task

from plummy.application.mail.dispatch import MAIL_MAX_ATTEMPTS
from plummy.application.ports import MailDeliveryError
from plummy.composition import mail_dispatcher
from plummy.core.config import get_settings
from plummy.domain.mail import MailTemplate
from plummy.workers.app import MAIL_TASK, PASSWORD_RESET_MAIL_TASK

logger = logging.getLogger(__name__)

MAX_RETRIES: Final = MAIL_MAX_ATTEMPTS - 1
RETRY_DELAYS_SECONDS: Final = (30, 120)


async def deliver(template: str, params: object, attempt: int) -> str:
    async with mail_dispatcher(get_settings()) as dispatcher:
        return await dispatcher.execute(template, params, attempt=attempt)


def _send(task: Any, template: str, params: object) -> str:
    retries = int(task.request.retries)
    try:
        outcome = asyncio.run(deliver(template, params, retries + 1))
    except MailDeliveryError as exc:
        # The template, the reason and the reply code only: never an address, the server's text or a token.
        logger.warning(
            "mail not delivered",
            extra={
                "template": template if template in set(MailTemplate) else "unknown",
                "reason": exc.reason,
                "smtp_code": exc.smtp_code,
                "transient": exc.transient,
            },
        )
        if exc.transient and retries < MAX_RETRIES:
            raise task.retry(countdown=RETRY_DELAYS_SECONDS[retries]) from None
        return "failed"
    if outcome == "invalid":
        logger.error("mail request dropped", extra={"template": "unknown"})
    return outcome


def _send_password_reset(task: Any, email: str) -> str:
    return _send(task, MailTemplate.PASSWORD_RESET.value, {"email": email})


_OPTIONS: Final[dict[str, Any]] = {
    "bind": True,
    "max_retries": MAX_RETRIES,
    "acks_late": True,
    "reject_on_worker_lost": True,
    "soft_time_limit": 120,
    "time_limit": 150,
}

send_mail = shared_task(name=MAIL_TASK, **_OPTIONS)(_send)
send_password_reset_mail = shared_task(name=PASSWORD_RESET_MAIL_TASK, **_OPTIONS)(_send_password_reset)
