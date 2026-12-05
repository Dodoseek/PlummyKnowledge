"""Letters about spending limits and billing sync (``worker-mail``, ADR-031 §9).

The broker carries the notification ID only; the worker reads the notification and its recipient at sending
time. A recipient who was disabled or deleted meanwhile gets nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from plummy.application.mail.dispatch import InvalidMailParamsError, param
from plummy.application.mail.templates import billing_failed_message, usage_limit_message
from plummy.application.ports import MailDeliveryError, MailSender, OutgoingMail, UnitOfWorkFactory
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.identity import UserStatus
from plummy.domain.mail import MailTemplate
from plummy.domain.usage_limits import NotificationKind, NotificationParam


def _text(params: Mapping[str, NotificationParam], name: str) -> str:
    value = params.get(name)
    return "" if value is None else str(value)


def _number(params: Mapping[str, NotificationParam], name: str) -> int:
    value = params.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


class UsageMailNotices:
    def __init__(self, uow: UnitOfWorkFactory, sender: MailSender | None, *, public_url: str | None) -> None:
        self._uow, self._sender, self._public_url = uow, sender, public_url

    async def send(self, params: Mapping[str, str], attempt: int) -> str:
        try:
            notification_id = UUID(param(params, "notification_id"))
        except ValueError:
            raise InvalidMailParamsError("notification_id") from None
        if self._sender is None or self._public_url is None:
            return "disabled"
        async with self._uow() as uow:
            notification = await uow.notifications.get(notification_id)
            if notification is None:
                return "skipped"  # pruned
            user = await uow.users.get(notification.user_id)
            organization = await uow.application_settings.organization_name()
        if user is None or user.deleted_at is not None or user.status is not UserStatus.ACTIVE:
            return "skipped"
        data = notification.params
        message: OutgoingMail
        if notification.kind is NotificationKind.BILLING_SYNC_FAILED:
            message = billing_failed_message(
                to=user.email,
                failures=_number(data, "failures"),
                error_code=_text(data, "error_code") or "unknown",
                public_url=self._public_url,
                organization=organization,
                locale=user.locale,
            )
        else:
            message = usage_limit_message(
                to=user.email,
                scope=_text(data, "scope"),
                percent=_number(data, "used_percent"),
                spent=_text(data, "spent"),
                amount=_text(data, "amount"),
                currency=_text(data, "currency"),
                month=_text(data, "month"),
                hard=data.get("hard") is True,
                reached=notification.kind is NotificationKind.USAGE_LIMIT_REACHED,
                public_url=self._public_url,
                organization=organization,
                locale=user.locale,
            )
        try:
            await self._sender.send(message)
        except MailDeliveryError as exc:
            await self._audit(user.id, AuditOutcome.FAILURE, {"reason": exc.reason, "attempt": attempt})
            raise
        await self._audit(user.id, AuditOutcome.SUCCESS, {"attempt": attempt})
        return "sent"

    async def _audit(
        self, user_id: UUID, outcome: AuditOutcome, details: dict[str, str | int | bool]
    ) -> None:
        async with self._uow() as uow:
            await uow.audit.record(
                AuditEntry(
                    action=AuditAction.MAIL_SENT
                    if outcome is AuditOutcome.SUCCESS
                    else AuditAction.MAIL_FAILED,
                    outcome=outcome,
                    actor_type=ActorType.SYSTEM,
                    target_type="user",
                    target_id=user_id,
                    details={"template": MailTemplate.USAGE_NOTICE.value, **details},
                )
            )
            await uow.commit()
