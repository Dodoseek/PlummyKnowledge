"""Messages about accounts (ADR-028 §5): invitations with the activation link, and a notice to the address an
administrator replaced.

API side (:class:`UserMailer`): queues the message with identifiers only. Worker side
(:class:`UserMailNotices`): issues the activation token at sending time (it never passes through the broker;
the previous link of the user stops working, as with a reissue) and builds the message.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from uuid import UUID

from plummy.application.errors import MailNotConfiguredError, ServiceUnavailableError
from plummy.application.mail.dispatch import InvalidMailParamsError, param
from plummy.application.mail.templates import email_changed_message, invitation_message, mail_locale
from plummy.application.ports import (
    Clock,
    JobQueueUnavailableError,
    MailAvailability,
    MailDeliveryError,
    MailQueue,
    MailSender,
    OutgoingMail,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.users.use_cases import ActivationLinks
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.identity import UserStatus
from plummy.domain.mail import MailTemplate

logger = logging.getLogger(__name__)


class UserMailer:
    def __init__(self, mail: MailAvailability, queue: MailQueue) -> None:
        self._mail = mail
        self._queue = queue

    async def configured(self) -> bool:
        return await self._mail.configured()

    async def require_configured(self) -> None:
        if not await self.configured():
            raise MailNotConfiguredError()

    async def invite(self, user_id: UUID, *, by: UUID) -> None:
        try:
            await self._queue.enqueue_mail(MailTemplate.INVITATION, {"user_id": str(user_id), "by": str(by)})
        except JobQueueUnavailableError:
            raise ServiceUnavailableError() from None

    async def email_changed(self, user_id: UUID, *, old_email: str) -> None:
        """Best effort: the change is already committed; a lost notice is logged, never an error."""
        if not await self.configured():
            return
        try:
            await self._queue.enqueue_mail(
                MailTemplate.EMAIL_CHANGED, {"user_id": str(user_id), "old_email": old_email}
            )
        except JobQueueUnavailableError:
            logger.warning("email change notice not queued", extra={"user_id": str(user_id)})


def _uuid(params: Mapping[str, str], name: str) -> UUID:
    try:
        return UUID(param(params, name))
    except ValueError:
        raise InvalidMailParamsError(name) from None


class UserMailNotices:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        sender: MailSender | None,
        links: ActivationLinks,
        *,
        public_url: str | None,
    ) -> None:
        self._uow, self._clock, self._sender, self._links = uow, clock, sender, links
        self._public_url = public_url

    async def invitation(self, params: Mapping[str, str], attempt: int) -> str:
        user_id, by = _uuid(params, "user_id"), _uuid(params, "by")
        if self._sender is None or self._public_url is None or not self._links.enabled:
            return "disabled"
        now = self._clock.now()
        async with self._uow() as uow:
            user = await uow.users.get_for_update(user_id)
            if user is None or user.deleted_at is not None or user.status is not UserStatus.INVITED:
                return "skipped"  # activated, disabled or deleted since the request
            link = await self._links.issue(uow, user.id, now=now, by=by)
            organization = await uow.application_settings.organization_name()
            # A new account has no language yet: the inviting administrator's one, else English.
            inviter = await uow.users.get(by)
            locale = mail_locale(user.locale, inviter.locale if inviter is not None else None)
            email = user.email
            await uow.commit()
        message = invitation_message(
            to=email,
            link=link.url,
            expires_at=link.expires_at,
            public_url=self._public_url,
            organization=organization,
            locale=locale,
        )
        return await self._send(message, MailTemplate.INVITATION, user_id, attempt)

    async def email_changed(self, params: Mapping[str, str], attempt: int) -> str:
        user_id, old_email = _uuid(params, "user_id"), param(params, "old_email")
        if self._sender is None or self._public_url is None:
            return "disabled"
        async with self._uow() as uow:
            user = await uow.users.get(user_id)
            organization = await uow.application_settings.organization_name()
        if user is None or user.deleted_at is not None:
            return "skipped"
        message = email_changed_message(
            to=old_email, public_url=self._public_url, organization=organization, locale=user.locale
        )
        return await self._send(message, MailTemplate.EMAIL_CHANGED, user_id, attempt)

    async def _send(self, message: OutgoingMail, template: MailTemplate, user_id: UUID, attempt: int) -> str:
        assert self._sender is not None  # noqa: S101 - checked by the callers
        try:
            await self._sender.send(message)
        except MailDeliveryError as exc:
            await self._audit(
                template, user_id, AuditOutcome.FAILURE, {"reason": exc.reason, "attempt": attempt}
            )
            raise
        await self._audit(template, user_id, AuditOutcome.SUCCESS, {"attempt": attempt})
        return "sent"

    async def _audit(
        self,
        template: MailTemplate,
        user_id: UUID,
        outcome: AuditOutcome,
        details: dict[str, str | int | bool],
    ) -> None:
        async with self._uow() as uow:
            await _record(uow, template, user_id, outcome, details)
            await uow.commit()


async def _record(
    uow: UnitOfWork,
    template: MailTemplate,
    user_id: UUID,
    outcome: AuditOutcome,
    details: dict[str, str | int | bool],
) -> None:
    await uow.audit.record(
        AuditEntry(
            action=AuditAction.MAIL_SENT if outcome is AuditOutcome.SUCCESS else AuditAction.MAIL_FAILED,
            outcome=outcome,
            actor_type=ActorType.SYSTEM,
            target_type="user",
            target_id=user_id,
            details={"template": template.value, **details},
        )
    )
