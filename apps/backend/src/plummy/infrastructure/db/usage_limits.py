"""Spending limits, fired thresholds and notifications on PostgreSQL (ADR-031 §9)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, or_, select, union, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import UniqueViolationError
from plummy.domain.identity import Permission, UserStatus
from plummy.domain.usage_limits import LimitScope, Notification, NotificationKind, UsageLimit
from plummy.infrastructure.db.models import (
    GroupModel,
    GroupRoleModel,
    NotificationModel,
    PermissionModel,
    RolePermissionModel,
    UsageLimitAlertModel,
    UsageLimitModel,
    UserGroupModel,
    UserModel,
    UserRoleModel,
)
from plummy.infrastructure.db.paging import paginate

TARGET_UNIQUE = "uq_usage_limits_target"


def _limit(row: UsageLimitModel) -> UsageLimit:
    return UsageLimit(
        id=row.id,
        scope=LimitScope(row.scope),
        scope_id=row.scope_id,
        amount=Decimal(row.amount),
        hard=row.hard,
        thresholds=tuple(sorted(row.thresholds)),
        notify_email=row.notify_email,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        updated_by=row.updated_by,
        currency=row.currency,
    )


def _notification(row: NotificationModel) -> Notification:
    return Notification(
        id=row.id,
        user_id=row.user_id,
        kind=NotificationKind(row.kind),
        created_at=row.created_at,
        params=dict(row.params),
        read_at=row.read_at,
    )


class SqlUsageLimitRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def all_limits(self) -> list[UsageLimit]:
        rows = await self._db.scalars(
            select(UsageLimitModel).order_by(
                UsageLimitModel.scope, UsageLimitModel.created_at, UsageLimitModel.id
            )
        )
        return [_limit(row) for row in rows]

    async def get(self, limit_id: UUID, *, for_update: bool = False) -> UsageLimit | None:
        statement = select(UsageLimitModel).where(UsageLimitModel.id == limit_id)
        if for_update:
            statement = statement.with_for_update()
        row = await self._db.scalar(statement)
        return None if row is None else _limit(row)

    async def find(self, scope: LimitScope, scope_id: UUID | None) -> UsageLimit | None:
        target = (
            UsageLimitModel.scope_id.is_(None) if scope_id is None else UsageLimitModel.scope_id == scope_id
        )
        row = await self._db.scalar(
            select(UsageLimitModel).where(UsageLimitModel.scope == scope.value, target)
        )
        return None if row is None else _limit(row)

    async def add(self, limit: UsageLimit) -> None:
        self._db.add(
            UsageLimitModel(
                id=limit.id,
                scope=limit.scope.value,
                scope_id=limit.scope_id,
                amount=limit.amount,
                currency=limit.currency,
                hard=limit.hard,
                thresholds=list(limit.thresholds),
                notify_email=limit.notify_email,
                created_by=limit.created_by,
                updated_by=limit.updated_by,
                created_at=limit.created_at,
                updated_at=limit.updated_at,
            )
        )
        try:
            await self._db.flush()
        except IntegrityError as exc:
            if TARGET_UNIQUE in str(exc.orig):
                raise UniqueViolationError(TARGET_UNIQUE) from None
            raise

    async def save(self, limit: UsageLimit) -> None:
        await self._db.execute(
            update(UsageLimitModel)
            .where(UsageLimitModel.id == limit.id)
            .values(
                amount=limit.amount,
                hard=limit.hard,
                thresholds=list(limit.thresholds),
                notify_email=limit.notify_email,
                updated_by=limit.updated_by,
                updated_at=limit.updated_at,
            )
        )

    async def delete(self, limit_id: UUID) -> None:
        await self._db.execute(delete(UsageLimitModel).where(UsageLimitModel.id == limit_id))

    async def applicable(
        self,
        *,
        provider_ids: Sequence[UUID],
        assistant_id: UUID | None,
        user_id: UUID | None,
        hard_only: bool,
    ) -> list[UsageLimit]:
        model = UsageLimitModel
        targets: list[Any] = [model.scope == LimitScope.INSTANCE.value]
        if provider_ids:
            targets.append(
                (model.scope == LimitScope.PROVIDER.value) & model.scope_id.in_(list(provider_ids))
            )
        if assistant_id is not None:
            targets.append((model.scope == LimitScope.ASSISTANT.value) & (model.scope_id == assistant_id))
        if user_id is not None:
            targets.append((model.scope == LimitScope.USER.value) & (model.scope_id == user_id))
        statement = select(model).where(or_(*targets))
        if hard_only:
            statement = statement.where(model.hard.is_(True))
        return [_limit(row) for row in await self._db.scalars(statement)]

    async def fire(self, limit_id: UUID, month: date, thresholds: Sequence[int], at: datetime) -> list[int]:
        if not thresholds:
            return []
        statement = (
            insert(UsageLimitAlertModel)
            .values(
                [{"limit_id": limit_id, "month": month, "threshold": t, "fired_at": at} for t in thresholds]
            )
            .on_conflict_do_nothing()
            .returning(UsageLimitAlertModel.threshold)
        )
        return sorted(int(value) for value in (await self._db.scalars(statement)).all())

    async def clear_alerts(self, limit_id: UUID, month: date) -> None:
        await self._db.execute(
            delete(UsageLimitAlertModel).where(
                UsageLimitAlertModel.limit_id == limit_id, UsageLimitAlertModel.month == month
            )
        )


class SqlNotificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def add(self, notification: Notification) -> None:
        self._db.add(
            NotificationModel(
                id=notification.id,
                user_id=notification.user_id,
                kind=notification.kind.value,
                params=dict(notification.params),
                created_at=notification.created_at,
                read_at=notification.read_at,
            )
        )
        await self._db.flush()

    async def get(self, notification_id: UUID) -> Notification | None:
        row = await self._db.get(NotificationModel, notification_id)
        return None if row is None else _notification(row)

    async def page(self, user_id: UUID, page: PageRequest, *, unread_only: bool) -> Page[Notification]:
        statement = select(NotificationModel).where(NotificationModel.user_id == user_id)
        if unread_only:
            statement = statement.where(NotificationModel.read_at.is_(None))
        return await paginate(self._db, statement, NotificationModel, page, _notification)

    async def unread_count(self, user_id: UUID) -> int:
        statement = select(func.count()).where(
            NotificationModel.user_id == user_id, NotificationModel.read_at.is_(None)
        )
        return int(await self._db.scalar(statement) or 0)

    async def mark_read(self, user_id: UUID, notification_id: UUID, at: datetime) -> bool:
        found = await self._db.scalar(
            select(NotificationModel.id).where(
                NotificationModel.id == notification_id, NotificationModel.user_id == user_id
            )
        )
        if found is None:
            return False
        await self._db.execute(
            update(NotificationModel)
            .where(NotificationModel.id == notification_id, NotificationModel.read_at.is_(None))
            .values(read_at=at)
        )
        return True

    async def mark_all_read(self, user_id: UUID, at: datetime) -> int:
        result = await self._db.execute(
            update(NotificationModel)
            .where(NotificationModel.user_id == user_id, NotificationModel.read_at.is_(None))
            .values(read_at=at)
            .returning(NotificationModel.id)
        )
        return len(result.all())

    async def holders(self, permission: Permission) -> list[UUID]:
        granting = (
            select(RolePermissionModel.role_id)
            .join(PermissionModel, PermissionModel.id == RolePermissionModel.permission_id)
            .where(PermissionModel.key == permission.value)
        )
        direct = select(UserRoleModel.user_id.label("user_id")).where(UserRoleModel.role_id.in_(granting))
        via_groups = (
            select(UserGroupModel.user_id.label("user_id"))
            .join(GroupRoleModel, GroupRoleModel.group_id == UserGroupModel.group_id)
            .join(GroupModel, GroupModel.id == UserGroupModel.group_id)
            .where(GroupRoleModel.role_id.in_(granting), GroupModel.deleted_at.is_(None))
        )
        members = union(direct, via_groups).subquery()
        statement = (
            select(UserModel.id)
            .join(members, members.c.user_id == UserModel.id)
            .where(UserModel.status == UserStatus.ACTIVE.value, UserModel.deleted_at.is_(None))
            .order_by(UserModel.id)
        )
        return list((await self._db.scalars(statement)).all())

    async def prune(self, before: datetime) -> int:
        result = await self._db.execute(
            delete(NotificationModel)
            .where(NotificationModel.created_at < before)
            .returning(NotificationModel.id)
        )
        return len(result.all())
