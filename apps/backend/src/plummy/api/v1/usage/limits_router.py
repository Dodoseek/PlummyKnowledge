"""Spending limits ``/api/v1/usage/limits`` and one's own notifications ``/api/v1/me/notifications``
(ADR-031 §9). Limits are read with ``usage.read`` and changed with ``providers.manage``; notifications are
the caller's own only."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import CurrentContext, client_info, require_permission
from plummy.api.v1.common import allow_query, no_store, page_request
from plummy.api.v1.usage.schemas import Money
from plummy.application.pagination import Page, SortSpec
from plummy.application.security import SecurityContext
from plummy.application.usage.limits import ChatLimitView, LimitChanges, LimitView, NewLimit
from plummy.domain.identity import Permission
from plummy.domain.usage_limits import DEFAULT_THRESHOLDS, MAX_THRESHOLDS, LimitScope, Notification

router = APIRouter(prefix="/usage/limits", tags=["usage"], dependencies=[Depends(no_store)])
notifications_router = APIRouter(
    prefix="/me/notifications", tags=["notifications"], dependencies=[Depends(no_store)]
)

Reader = Annotated[SecurityContext, Depends(require_permission(Permission.USAGE_READ))]
Manager = Annotated[SecurityContext, Depends(require_permission(Permission.PROVIDERS_MANAGE))]

AmountInput = Annotated[Decimal, Field(gt=0, le=1_000_000_000_000, max_digits=19, decimal_places=6)]
Thresholds = Annotated[
    list[Annotated[int, Field(ge=1, le=100)]], Field(min_length=1, max_length=MAX_THRESHOLDS)
]
NOTIFICATION_SORTS: Final = (SortSpec("-created_at", "created_at", True, datetime),)


class UsageLimitResponse(BaseModel):
    id: UUID
    scope: LimitScope
    scope_id: UUID | None
    period: str
    amount: Money
    currency: str
    hard: bool
    thresholds: list[int]
    notify_email: bool
    spent: Money  # this calendar month (UTC), by the estimated cost
    used_percent: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def build(cls, view: LimitView) -> UsageLimitResponse:
        limit = view.limit
        return cls(
            id=limit.id,
            scope=limit.scope,
            scope_id=limit.scope_id,
            period="month",
            amount=limit.amount,
            currency=limit.currency,
            hard=limit.hard,
            thresholds=list(limit.thresholds),
            notify_email=limit.notify_email,
            spent=view.spent,
            used_percent=view.used_percent,
            created_at=limit.created_at,
            updated_at=limit.updated_at,
        )


class ChatLimitResponse(BaseModel):
    """A limit that applies to the caller's next chat message (ADR-038 §3). Amounts only for the caller's
    own limit or with ``usage.read``; never the identifiers of providers or assistants."""

    scope: LimitScope
    period: str
    hard: bool
    used_percent: int
    resets_at: datetime
    amount: Money | None
    spent: Money | None
    currency: str | None

    @classmethod
    def build(cls, item: ChatLimitView) -> ChatLimitResponse:
        limit = item.view.limit
        shown = item.show_amounts
        return cls(
            scope=limit.scope,
            period="month",
            hard=limit.hard,
            used_percent=item.view.used_percent,
            resets_at=item.resets_at,
            amount=limit.amount if shown else None,
            spent=item.view.spent if shown else None,
            currency=limit.currency if shown else None,
        )


class ChatLimitListResponse(BaseModel):
    items: list[ChatLimitResponse]


class UsageLimitListResponse(BaseModel):
    items: list[UsageLimitResponse]


class CreateUsageLimitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: LimitScope
    scope_id: UUID | None = None
    amount: AmountInput
    hard: bool = False
    thresholds: Thresholds = Field(default_factory=lambda: list(DEFAULT_THRESHOLDS))
    notify_email: bool = True


class UpdateUsageLimitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: AmountInput | None = None
    hard: bool | None = None
    thresholds: Thresholds | None = None
    notify_email: bool | None = None


@router.get("", response_model=UsageLimitListResponse)
async def list_limits(context: Reader, resources: ResourcesDep) -> UsageLimitListResponse:
    views = await resources.usage.list_limits.execute(context)
    return UsageLimitListResponse(items=[UsageLimitResponse.build(view) for view in views])


@router.post("", response_model=UsageLimitResponse, status_code=status.HTTP_201_CREATED)
async def create_limit(
    body: CreateUsageLimitRequest, request: Request, context: Manager, resources: ResourcesDep
) -> UsageLimitResponse:
    command = NewLimit(
        scope=body.scope,
        scope_id=body.scope_id,
        amount=body.amount,
        hard=body.hard,
        thresholds=tuple(body.thresholds),
        notify_email=body.notify_email,
    )
    return UsageLimitResponse.build(
        await resources.usage.create_limit.execute(context, client_info(request), command)
    )


@router.patch("/{limit_id}", response_model=UsageLimitResponse)
async def update_limit(
    limit_id: UUID, body: UpdateUsageLimitRequest, request: Request, context: Manager, resources: ResourcesDep
) -> UsageLimitResponse:
    changes = LimitChanges(
        amount=body.amount,
        hard=body.hard,
        thresholds=None if body.thresholds is None else tuple(body.thresholds),
        notify_email=body.notify_email,
    )
    return UsageLimitResponse.build(
        await resources.usage.update_limit.execute(context, client_info(request), limit_id, changes)
    )


@router.delete("/{limit_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_limit(
    limit_id: UUID, request: Request, context: Manager, resources: ResourcesDep
) -> Response:
    await resources.usage.delete_limit.execute(context, client_info(request), limit_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- one's own notifications ------------------------------------------------------------------------------


class NotificationResponse(BaseModel):
    id: UUID
    kind: str
    params: dict[str, Any]
    created_at: datetime
    read_at: datetime | None

    @classmethod
    def build(cls, notification: Notification) -> NotificationResponse:
        return cls(
            id=notification.id,
            kind=notification.kind.value,
            params=dict(notification.params),
            created_at=notification.created_at,
            read_at=notification.read_at,
        )


class NotificationListResponse(BaseModel):
    items: list[NotificationResponse]
    next_cursor: str | None

    @classmethod
    def from_page(cls, page: Page[Notification]) -> NotificationListResponse:
        return cls(
            items=[NotificationResponse.build(item) for item in page.items], next_cursor=page.next_cursor
        )


class UnreadCountResponse(BaseModel):
    unread: int


class ReadAllResponse(BaseModel):
    marked: int


@notifications_router.get(
    "",
    response_model=NotificationListResponse,
    dependencies=[Depends(allow_query("sort", "limit", "cursor", "unread"))],
)
async def my_notifications(
    context: CurrentContext,
    resources: ResourcesDep,
    sort: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    unread: bool = False,
) -> NotificationListResponse:
    page = page_request(sort, limit, cursor, NOTIFICATION_SORTS, NOTIFICATION_SORTS[0])
    return NotificationListResponse.from_page(
        await resources.usage.notifications.list.execute(context, page, unread_only=unread)
    )


@notifications_router.get("/unread-count", response_model=UnreadCountResponse)
async def my_unread_count(context: CurrentContext, resources: ResourcesDep) -> UnreadCountResponse:
    return UnreadCountResponse(unread=await resources.usage.notifications.unread.execute(context))


@notifications_router.post("/read-all", response_model=ReadAllResponse)
async def read_all(context: CurrentContext, resources: ResourcesDep) -> ReadAllResponse:
    return ReadAllResponse(marked=await resources.usage.notifications.read_all.execute(context))


@notifications_router.post("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def read_one(notification_id: UUID, context: CurrentContext, resources: ResourcesDep) -> Response:
    await resources.usage.notifications.read.execute(context, notification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
