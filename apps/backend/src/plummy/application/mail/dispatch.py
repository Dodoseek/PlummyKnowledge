"""One entry point for every message of ``worker-mail`` (ADR-028 §4).

The task hands over a template name and its parameters; the dispatcher picks the use case that decides whether
the message goes out and builds it. A message that cannot be understood (an unknown template, a missing or
non-string parameter: a bug or a message from another version) is dropped, never retried.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Final

from plummy.domain.mail import MailTemplate

INVALID: Final = "invalid"
# Every message gets three attempts in all; the use cases mark the last one as final (ADR-027 §4).
MAIL_MAX_ATTEMPTS: Final = 3

MailHandler = Callable[[Mapping[str, str], int], Awaitable[str]]


class InvalidMailParamsError(Exception):
    """A parameter is missing or malformed."""


def param(params: Mapping[str, str], name: str) -> str:
    value = params.get(name)
    if not isinstance(value, str) or not value:
        raise InvalidMailParamsError(name)
    return value


class DispatchMail:
    def __init__(self, handlers: Mapping[MailTemplate, MailHandler]) -> None:
        self._handlers = dict(handlers)

    async def execute(self, template: str, params: object, *, attempt: int) -> str:
        """The outcome (``sent`` or why not); raises ``MailDeliveryError`` when delivery failed."""
        try:
            name = MailTemplate(template)
        except ValueError:
            return INVALID
        handler = self._handlers.get(name)
        if handler is None or not isinstance(params, Mapping):
            return INVALID
        if not all(isinstance(key, str) and isinstance(value, str) for key, value in params.items()):
            return INVALID
        try:
            return await handler(params, attempt)
        except InvalidMailParamsError:
            return INVALID
