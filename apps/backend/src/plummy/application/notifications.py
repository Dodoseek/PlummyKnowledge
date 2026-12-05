"""In-app notifications (ADR-031 §9): one's own only (``/me/notifications``), no permission needed.

:class:`Notifier` writes the rows in the caller's transaction and, once it is committed, queues one letter
per row to ``worker-mail`` (``usage_notice``, the notification ID only). Without mail the letters are
dropped by the worker; a queue failure is logged and never fails the caller.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from plummy.application.errors import NotFoundError
from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import Clock, JobQueueUnavailableError, MailQueue, UnitOfWork, UnitOfWorkFactory
from plummy.application.security import SecurityContext
from plummy.core.ids import new_id
from plummy.domain.identity import Permission
from plummy.domain.mail import MailTemplate
from plummy.domain.usage_limits import Notification, NotificationKind, NotificationParam

logger = logging.getLogger(__name__)

NOTIFICATION_NOT_FOUND = "The notification does not exist."


class NotificationRepository(Protocol):
    async def add(self, notification: Notification) -> None: ...

    async def get(self, notification_id: UUID) -> Notification | None: ...

    async def page(self, user_id: UUID, page: PageRequest, *, unread_only: bool) -> Page[Notification]: ...

    async def unread_count(self, user_id: UUID) -> int: ...

    async def mark_read(self, user_id: UUID, notification_id: UUID, at: datetime) -> bool:
        """``False`` when the notification is not the user's (or does not exist)."""
        ...

    async def mark_all_read(self, user_id: UUID, at: datetime) -> int: ...

    async def holders(self, permission: Permission) -> list[UUID]:
        """Active, not deleted users who have the permission through a role or a group."""
        ...

    async def prune(self, before: datetime) -> int: ...


class Notifier:
    def __init__(self, clock: Clock, mail: MailQueue | None) -> None:
        self._clock, self._mail = clock, mail

    async def add(
        self,
        uow: UnitOfWork,
        recipients: Iterable[UUID],
        kind: NotificationKind,
        params: dict[str, NotificationParam],
    ) -> list[UUID]:
        """Rows for every distinct recipient in ``uow`` (not committed); their IDs go to :meth:`mail`."""
        now = self._clock.now()
        ids: list[UUID] = []
        for user_id in dict.fromkeys(recipients):
            notification = Notification(
                id=new_id(), user_id=user_id, kind=kind, created_at=now, params=params
            )
            await uow.notifications.add(notification)
            ids.append(notification.id)
        return ids

    async def mail(self, notification_ids: Sequence[UUID]) -> None:
        """After the commit: one letter per notification. Best effort."""
        if self._mail is None:
            return
        for notification_id in notification_ids:
            try:
                await self._mail.enqueue_mail(
                    MailTemplate.USAGE_NOTICE, {"notification_id": str(notification_id)}
                )
            except JobQueueUnavailableError:
                logger.warning(
                    "notification letter not queued", extra={"notification_id": str(notification_id)}
                )


class ListMyNotifications:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(
        self, context: SecurityContext, page: PageRequest, *, unread_only: bool = False
    ) -> Page[Notification]:
        async with self._uow() as uow:
            return await uow.notifications.page(context.user_id, page, unread_only=unread_only)


class CountUnreadNotifications:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext) -> int:
        async with self._uow() as uow:
            return await uow.notifications.unread_count(context.user_id)


class MarkNotificationRead:
    """Idempotent; another user's notification is ``404`` like a missing one."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(self, context: SecurityContext, notification_id: UUID) -> None:
        async with self._uow() as uow:
            if not await uow.notifications.mark_read(context.user_id, notification_id, self._clock.now()):
                raise NotFoundError(NOTIFICATION_NOT_FOUND)
            await uow.commit()


class MarkAllNotificationsRead:
    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(self, context: SecurityContext) -> int:
        async with self._uow() as uow:
            count = await uow.notifications.mark_all_read(context.user_id, self._clock.now())
            await uow.commit()
        return count
