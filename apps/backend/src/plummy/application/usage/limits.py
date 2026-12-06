"""Spending limits (ADR-031 §9): CRUD, the guard before provider calls and the threshold check.

The month's spending is the estimated cost in real time (billing comes up to a day late): the daily rollups
since the first of the month (UTC) plus today's events, along the limit's dimension, read through
:class:`~plummy.application.usage.stats.UsageStats`. Models without a price spend nothing.

A hard limit at 100 % refuses new provider calls (``429 usage_limit_reached``): chat, knowledge base search
and indexing check it **before** calling the provider. An answer already streaming is not cut, so the month
can end slightly over the amount. Connection and profile tests of administrators are never blocked.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Final, Protocol
from uuid import UUID

from plummy.application.assistants.access import ASSISTANT_NOT_FOUND, require_assistant
from plummy.application.assistants.models import ModelCatalog, resolve_chat_model
from plummy.application.audit import by_user
from plummy.application.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    UsageLimitReachedError,
)
from plummy.application.notifications import Notifier
from plummy.application.ports import Clock, UniqueViolationError, UnitOfWork, UnitOfWorkFactory
from plummy.application.security import ClientInfo, SecurityContext
from plummy.application.usage.stats import UsageFilter, UsageStats
from plummy.core.ids import new_id
from plummy.domain.audit import AuditAction
from plummy.domain.identity import Permission
from plummy.domain.usage_limits import (
    DEFAULT_THRESHOLDS,
    MAX_LIMIT_AMOUNT,
    MAX_THRESHOLDS,
    NOTIFICATION_RETENTION,
    LimitScope,
    NotificationKind,
    UsageLimit,
    month_of,
    month_start,
    next_month_start,
    used_percent,
)

logger = logging.getLogger(__name__)

LIMIT_NOT_FOUND: Final = "The spending limit does not exist."
MONEY_PLACES: Final = Decimal("0.000001")


class UsageLimitExistsError(ConflictError):
    """A limit for this scope and target already exists: change it instead."""

    code = "usage_limit_exists"


class UsageLimitRepository(Protocol):
    async def all_limits(self) -> list[UsageLimit]: ...

    async def get(self, limit_id: UUID, *, for_update: bool = False) -> UsageLimit | None: ...

    async def find(self, scope: LimitScope, scope_id: UUID | None) -> UsageLimit | None: ...

    async def add(self, limit: UsageLimit) -> None:
        """Raises :class:`~plummy.application.ports.UniqueViolationError` for a taken (scope, target)."""
        ...

    async def save(self, limit: UsageLimit) -> None: ...

    async def delete(self, limit_id: UUID) -> None: ...

    async def applicable(
        self,
        *,
        provider_ids: Sequence[UUID],
        assistant_id: UUID | None,
        user_id: UUID | None,
        hard_only: bool,
    ) -> list[UsageLimit]:
        """The installation's limit and those of the given provider(s), assistant and user."""
        ...

    async def fire(self, limit_id: UUID, month: date, thresholds: Sequence[int], at: datetime) -> list[int]:
        """Records the thresholds for the month; returns those not recorded before (each fires once)."""
        ...

    async def clear_alerts(self, limit_id: UUID, month: date) -> None: ...


@dataclass(frozen=True, slots=True)
class LimitView:
    limit: UsageLimit
    spent: Decimal  # this calendar month, estimated

    @property
    def used_percent(self) -> int:
        return used_percent(self.spent, self.limit.amount)


@dataclass(frozen=True, slots=True)
class NewLimit:
    scope: LimitScope
    scope_id: UUID | None
    amount: Decimal
    hard: bool = False
    thresholds: tuple[int, ...] = DEFAULT_THRESHOLDS
    notify_email: bool = True


@dataclass(frozen=True, slots=True)
class LimitChanges:
    amount: Decimal | None = None
    hard: bool | None = None
    thresholds: tuple[int, ...] | None = None
    notify_email: bool | None = None


def _amount(value: Decimal) -> Decimal:
    try:
        ok = (
            value.is_finite()
            and Decimal(0) < value <= MAX_LIMIT_AMOUNT
            and value == value.quantize(MONEY_PLACES)
        )
    except InvalidOperation:
        ok = False
    if not ok:
        raise InvalidInputError(
            "amount", "invalid_amount", "amount must be above 0, at most 1e12, with at most 6 decimal places."
        )
    return value


def _thresholds(values: Sequence[int]) -> tuple[int, ...]:
    unique = sorted(set(values))
    if (
        not 1 <= len(unique) <= MAX_THRESHOLDS
        or len(unique) != len(values)
        or not all(1 <= v <= 100 for v in unique)
    ):
        raise InvalidInputError(
            "thresholds",
            "invalid_thresholds",
            f"thresholds must be 1-{MAX_THRESHOLDS} distinct whole percents from 1 to 100.",
        )
    return tuple(unique)


def _filter(scope: LimitScope, scope_id: UUID | None) -> UsageFilter:
    if scope is LimitScope.PROVIDER and scope_id is not None:
        return UsageFilter(provider_ids=(scope_id,))
    if scope is LimitScope.ASSISTANT and scope_id is not None:
        return UsageFilter(assistant_ids=(scope_id,))
    if scope is LimitScope.USER and scope_id is not None:
        return UsageFilter(user_ids=(scope_id,))
    return UsageFilter()


async def month_spending(stats: UsageStats, limit: UsageLimit, now: datetime) -> Decimal:
    rows = await stats.facts(
        month_start(now),
        now,
        _filter(limit.scope, limit.scope_id),
        hourly=False,
        group_by=None,
        by_provider=False,
    )
    return sum((row.totals.cost_estimate for row in rows), Decimal(0))


async def _check_target(uow: UnitOfWork, scope: LimitScope, scope_id: UUID | None) -> None:
    if scope is LimitScope.INSTANCE:
        if scope_id is not None:
            raise InvalidInputError("scope_id", "not_allowed", "scope_id must be empty for the installation.")
        return
    if scope_id is None:
        raise InvalidInputError("scope_id", "required", "scope_id is required for this scope.")
    target: object | None
    if scope is LimitScope.PROVIDER:
        target = await uow.providers.get(scope_id)
    elif scope is LimitScope.ASSISTANT:
        target = await uow.assistants.get(scope_id)
    else:
        target = await uow.users.get(scope_id)
    if target is None or getattr(target, "deleted_at", None) is not None:
        raise InvalidInputError("scope_id", "not_found", "The target of the limit does not exist.")


class UsageLimitGuard:
    """Refuses a provider call when a hard limit that applies is used up for this month."""

    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock) -> None:
        self._uow, self._stats, self._clock = uow, stats, clock

    async def check(
        self,
        *,
        provider_ids: Iterable[UUID],
        assistant_id: UUID | None = None,
        user_id: UUID | None = None,
    ) -> None:
        async with self._uow() as uow:
            limits = await uow.usage_limits.applicable(
                provider_ids=list(dict.fromkeys(provider_ids)),
                assistant_id=assistant_id,
                user_id=user_id,
                hard_only=True,
            )
        if not limits:
            return
        now = self._clock.now()
        for limit in limits:
            if await month_spending(self._stats, limit, now) >= limit.amount:
                logger.info(
                    "usage limit reached", extra={"limit_id": str(limit.id), "scope": limit.scope.value}
                )
                raise UsageLimitReachedError(limit.scope.value)


async def guard(
    limits: UsageLimitGuard | None,
    *,
    provider_ids: Iterable[UUID],
    assistant_id: UUID | None = None,
    user_id: UUID | None = None,
) -> None:
    if limits is not None:
        await limits.check(provider_ids=provider_ids, assistant_id=assistant_id, user_id=user_id)


class ListUsageLimits:
    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock) -> None:
        self._uow, self._stats, self._clock = uow, stats, clock

    async def execute(self, context: SecurityContext) -> list[LimitView]:
        context.require(Permission.USAGE_READ)
        async with self._uow() as uow:
            limits = await uow.usage_limits.all_limits()
        now = self._clock.now()
        return [LimitView(limit, await month_spending(self._stats, limit, now)) for limit in limits]


class GetMyUsageLimit:
    """The user's own limit (scope ``user``) for ``/me/usage/summary``, if one is set."""

    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock) -> None:
        self._uow, self._stats, self._clock = uow, stats, clock

    async def execute(self, context: SecurityContext) -> LimitView | None:
        async with self._uow() as uow:
            limit = await uow.usage_limits.find(LimitScope.USER, context.user_id)
        if limit is None:
            return None
        return LimitView(limit, await month_spending(self._stats, limit, self._clock.now()))


@dataclass(frozen=True, slots=True)
class ChatLimitView:
    """A limit that applies to the caller's next chat message (ADR-038 §3). ``show_amounts`` is true for the
    caller's own limit or with ``usage.read``; otherwise only the percentage may be shown."""

    view: LimitView
    resets_at: datetime
    show_amounts: bool


class GetChatLimits:
    """The limits a message to the assistant with the chosen model would be checked against: the
    installation's, the model's provider's, the assistant's and the caller's own, hard or not."""

    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock) -> None:
        self._uow, self._stats, self._clock = uow, stats, clock

    async def execute(
        self, context: SecurityContext, assistant_id: UUID, model_config_id: UUID | None
    ) -> list[ChatLimitView]:
        context.require(Permission.CHAT_USE)
        async with self._uow() as uow:
            # ADR-005 as for a new conversation: an assistant the caller cannot chat with is not found.
            assistant, state = await require_assistant(uow, context, assistant_id)
            if not state.available:
                raise NotFoundError(ASSISTANT_NOT_FOUND)
            resolved = await resolve_chat_model(
                ModelCatalog(uow), assistant, requested=model_config_id, query=True
            )
            limits = await uow.usage_limits.applicable(
                provider_ids=[] if resolved is None else [resolved.provider.id],
                assistant_id=assistant.id,
                user_id=context.user_id,
                hard_only=False,
            )
        now = self._clock.now()
        everything = context.has_permission(Permission.USAGE_READ)
        order = {scope: index for index, scope in enumerate(LimitScope)}
        views = [
            ChatLimitView(
                LimitView(limit, await month_spending(self._stats, limit, now)),
                next_month_start(now),
                everything or limit.scope is LimitScope.USER,
            )
            for limit in sorted(limits, key=lambda limit: order[limit.scope])
        ]
        return views


class CreateUsageLimit:
    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock) -> None:
        self._uow, self._stats, self._clock = uow, stats, clock

    async def execute(self, context: SecurityContext, client: ClientInfo, command: NewLimit) -> LimitView:
        context.require(Permission.PROVIDERS_MANAGE)
        now = self._clock.now()
        limit = UsageLimit(
            id=new_id(),
            scope=command.scope,
            scope_id=command.scope_id,
            amount=_amount(command.amount),
            hard=command.hard,
            thresholds=_thresholds(command.thresholds),
            notify_email=command.notify_email,
            created_at=now,
            updated_at=now,
            created_by=context.user_id,
            updated_by=context.user_id,
        )
        try:
            async with self._uow() as uow:
                await _check_target(uow, limit.scope, limit.scope_id)
                if await uow.usage_limits.find(limit.scope, limit.scope_id) is not None:
                    raise UsageLimitExistsError()
                await uow.usage_limits.add(limit)
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.USAGE_LIMIT_CREATED,
                        target_type="usage_limit",
                        target_id=limit.id,
                        details=_details(limit),
                    )
                )
                await uow.commit()
        except UniqueViolationError:
            raise UsageLimitExistsError() from None  # created concurrently
        return LimitView(limit, await month_spending(self._stats, limit, now))


def _details(limit: UsageLimit) -> dict[str, str | int | bool]:
    details: dict[str, str | int | bool] = {"scope": limit.scope.value, "hard": limit.hard}
    if limit.scope_id is not None:
        details["scope_id"] = str(limit.scope_id)
    return details


class UpdateUsageLimit:
    """A changed amount clears this month's fired thresholds: the new amount notifies afresh."""

    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock) -> None:
        self._uow, self._stats, self._clock = uow, stats, clock

    async def execute(
        self, context: SecurityContext, client: ClientInfo, limit_id: UUID, changes: LimitChanges
    ) -> LimitView:
        context.require(Permission.PROVIDERS_MANAGE)
        now = self._clock.now()
        async with self._uow() as uow:
            limit = await uow.usage_limits.get(limit_id, for_update=True)
            if limit is None:
                raise NotFoundError(LIMIT_NOT_FOUND)
            fields: list[str] = []
            if changes.amount is not None and _amount(changes.amount) != limit.amount:
                limit.amount = changes.amount
                fields.append("amount")
                await uow.usage_limits.clear_alerts(limit.id, month_of(now))
            if changes.hard is not None and changes.hard != limit.hard:
                limit.hard = changes.hard
                fields.append("hard")
            if changes.thresholds is not None and _thresholds(changes.thresholds) != limit.thresholds:
                limit.thresholds = _thresholds(changes.thresholds)
                fields.append("thresholds")
            if changes.notify_email is not None and changes.notify_email != limit.notify_email:
                limit.notify_email = changes.notify_email
                fields.append("notify_email")
            if fields:
                limit.updated_at, limit.updated_by = now, context.user_id
                await uow.usage_limits.save(limit)
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.USAGE_LIMIT_UPDATED,
                        target_type="usage_limit",
                        target_id=limit.id,
                        details={**_details(limit), "fields": ",".join(fields)},
                    )
                )
                await uow.commit()
        return LimitView(limit, await month_spending(self._stats, limit, now))


class DeleteUsageLimit:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, client: ClientInfo, limit_id: UUID) -> None:
        context.require(Permission.PROVIDERS_MANAGE)
        async with self._uow() as uow:
            limit = await uow.usage_limits.get(limit_id, for_update=True)
            if limit is None:
                raise NotFoundError(LIMIT_NOT_FOUND)
            await uow.usage_limits.delete(limit.id)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USAGE_LIMIT_DELETED,
                    target_type="usage_limit",
                    target_id=limit.id,
                    details=_details(limit),
                )
            )
            await uow.commit()


@dataclass(frozen=True, slots=True)
class LimitCheckReport:
    limits: int
    notifications: int
    pruned: int


class CheckUsageLimits:
    """After every rollup (the ``maintenance`` queue): each threshold fires once a month. When several are
    crossed at once only the highest is announced, to the holders of ``providers.manage`` and, for a
    user's limit, to that user. Old notifications are pruned on the way."""

    def __init__(self, uow: UnitOfWorkFactory, stats: UsageStats, clock: Clock, notifier: Notifier) -> None:
        self._uow, self._stats, self._clock, self._notifier = uow, stats, clock, notifier

    async def execute(self) -> LimitCheckReport:
        now = self._clock.now()
        month = month_of(now)
        async with self._uow() as uow:
            limits = await uow.usage_limits.all_limits()
            pruned = await uow.notifications.prune(now - NOTIFICATION_RETENTION)
            await uow.commit()
        sent = 0
        for limit in limits:
            spent = await month_spending(self._stats, limit, now)
            percent = used_percent(spent, limit.amount)
            crossed = [threshold for threshold in limit.thresholds if percent >= threshold]
            if not crossed:
                continue
            async with self._uow() as uow:
                fresh = await uow.usage_limits.fire(limit.id, month, crossed, now)
                if not fresh:
                    continue
                threshold = max(fresh)
                recipients = await uow.notifications.holders(Permission.PROVIDERS_MANAGE)
                if limit.scope is LimitScope.USER and limit.scope_id is not None:
                    recipients.append(limit.scope_id)
                ids = await self._notifier.add(
                    uow,
                    recipients,
                    NotificationKind.USAGE_LIMIT_REACHED
                    if threshold >= 100
                    else NotificationKind.USAGE_LIMIT_THRESHOLD,
                    {
                        "limit_id": str(limit.id),
                        "scope": limit.scope.value,
                        "scope_id": None if limit.scope_id is None else str(limit.scope_id),
                        "threshold": threshold,
                        "used_percent": percent,
                        "spent": format(spent.quantize(MONEY_PLACES), "f"),
                        "amount": format(limit.amount, "f"),
                        "currency": limit.currency,
                        "month": month.isoformat(),
                        "hard": limit.hard,
                    },
                )
                await uow.commit()
            sent += len(ids)
            if limit.notify_email:
                await self._notifier.mail(ids)
        return LimitCheckReport(len(limits), sent, pruned)
