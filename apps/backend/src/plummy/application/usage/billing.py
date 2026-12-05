"""Billed amounts from the providers' billing APIs (ADR-031 §6).

- The admin key is a secret (ADR-016): encrypted before it is written, write-only in the API, decrypted only
  by the sync task and the key test; the task message carries only the provider ID.
- Requests go to the provider's fixed official host with the ``billing`` purpose, never to ``base_url``.
- A sync rewrites the days of its window (the provider revises recent days); the provider's answer is never
  stored or returned, only normalized lines and a typed error code.
- Network calls never run inside a database transaction.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Final, Protocol
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.auth.throttle import Limit
from plummy.application.errors import (
    ConflictError,
    InvalidInputError,
    RateLimitedError,
    ServiceUnavailableError,
)
from plummy.application.notifications import Notifier
from plummy.application.ports import (
    Clock,
    JobQueue,
    RateLimiter,
    RateLimiterUnavailableError,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.providers.use_cases import enforce_test_limit, load_provider
from plummy.application.secret_storage.vault import SecretUnavailableError, SecretVault, validate_secret
from plummy.application.security import ClientInfo, SecurityContext
from plummy.domain.ai import AIProvider, ProviderType
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.billing import (
    BILLING_SUPPORTED,
    FAILURES_TO_NOTIFY,
    MAX_SCOPE_FILTER_LENGTH,
    SYNC_WINDOW_DAYS,
    BillingCost,
    BillingErrorCode,
    BillingSettings,
    BillingStatus,
)
from plummy.domain.identity import Permission
from plummy.domain.secrets import SecretKind, SecretValue
from plummy.domain.usage_limits import NotificationKind

SYNC_PER_PROVIDER: Final = 5 * 60
SYNC_INTERVAL: Final = timedelta(minutes=55)
"""The hourly schedule skips a provider synced less than this long ago (a manual sync, say)."""
TEST_TIMEOUT_SECONDS: Final = 30


# --- ports --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BillingReport:
    costs: tuple[BillingCost, ...]
    data_complete_until: datetime | None
    """Days before this moment are final at the provider (OpenAI: the start of today, UTC)."""


class BillingError(Exception):
    """A typed failure of the billing API; the message never holds the provider's answer."""

    def __init__(self, code: BillingErrorCode, retry_after_seconds: float | None = None) -> None:
        super().__init__(code.value)
        self.code = code
        self.retry_after_seconds = retry_after_seconds


class BillingClient(Protocol):
    async def fetch_costs(
        self, key: SecretValue, day_from: date, day_to: date, scope_filter: str | None
    ) -> BillingReport:
        """Costs of the days ``[day_from, day_to)`` (UTC). Raises :class:`BillingError`."""
        ...


class BillingGateway(Protocol):
    def client(self, provider_type: ProviderType) -> BillingClient | None:
        """``None`` for a provider type without a billing API."""
        ...


# --- errors -------------------------------------------------------------------------------------------


class BillingNotSupportedError(ConflictError):
    """This provider type has no billing API."""

    code = "billing_not_supported"


class BillingNotConfiguredError(ConflictError):
    """The provider has no billing admin key, or billing is turned off."""

    code = "billing_not_configured"


# --- views and inputs ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BillingView:
    provider: AIProvider
    supported: bool
    settings: BillingSettings | None


@dataclass(frozen=True, slots=True)
class BillingInput:
    """``admin_key`` ``None`` keeps the stored key; ``scope_filter_set`` tells "not sent" from ``null``."""

    admin_key: str | None = field(default=None, repr=False)
    scope_filter: str | None = None
    scope_filter_set: bool = False
    enabled: bool | None = None


@dataclass(frozen=True, slots=True)
class BillingTestReport:
    status: BillingStatus
    latency_ms: int
    tested_at: datetime
    error_code: str | None = None


def _supported(provider: AIProvider) -> None:
    if provider.provider_type not in BILLING_SUPPORTED:
        raise BillingNotSupportedError("This provider type has no billing API.")


def _scope_filter(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if len(value) > MAX_SCOPE_FILTER_LENGTH or not all(c.isalnum() or c in "_-" for c in value):
        raise InvalidInputError(
            "scope_filter", "invalid_scope_filter", "The scope must be a project or workspace ID."
        )
    return value


def sync_window(provider_type: ProviderType, today: date) -> tuple[date, date]:
    """The days ``[from, to)`` one sync rewrites: the last N days including today."""
    days = SYNC_WINDOW_DAYS.get(provider_type, 3)
    return today - timedelta(days=days - 1), today + timedelta(days=1)


# --- use cases ----------------------------------------------------------------------------------------


class GetBilling:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, provider_id: UUID) -> BillingView:
        context.require(Permission.PROVIDERS_READ)
        async with self._uow() as uow:
            provider = await load_provider(uow, provider_id)
            settings = await uow.usage.get_billing(provider_id)
        return BillingView(provider, provider.provider_type in BILLING_SUPPORTED, settings)


class SetBilling:
    """``PUT``: the first call needs the key; later calls may change the scope or turn billing off."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock, vault: SecretVault) -> None:
        self._uow, self._clock, self._vault = uow, clock, vault

    async def execute(
        self, context: SecurityContext, client: ClientInfo, provider_id: UUID, data: BillingInput
    ) -> BillingView:
        context.require(Permission.PROVIDERS_MANAGE)
        secret = validate_secret("admin_key", data.admin_key) if data.admin_key is not None else None
        scope = _scope_filter(data.scope_filter) if data.scope_filter_set else None
        now = self._clock.now()
        async with self._uow() as uow:
            provider = await load_provider(uow, provider_id, for_update=True)
            _supported(provider)
            settings = await uow.usage.get_billing(provider_id, for_update=True)
            if settings is None:
                if secret is None:
                    raise InvalidInputError(
                        "admin_key", "secret_required", "An admin key is required to read billing data."
                    )
                settings = BillingSettings(
                    provider_id=provider_id,
                    secret_id=None,
                    secret_hint=None,
                    scope_filter=None,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                )
            changed: list[str] = []
            if data.scope_filter_set and scope != settings.scope_filter:
                settings.scope_filter = scope
                changed.append("scope_filter")
                await uow.usage.delete_billing_costs(provider_id)  # lines of the old scope
            if data.enabled is not None and data.enabled != settings.enabled:
                settings.enabled = data.enabled
                changed.append("enabled")
            key_change = await self._apply_key(uow, settings, secret)
            if key_change or "scope_filter" in changed:
                settings.last_sync_at = settings.last_sync_status = settings.last_error_code = None
                settings.consecutive_failures = 0
                settings.data_complete_until = None
            settings.updated_at = now
            await uow.usage.save_billing(settings)
            if key_change:
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.PROVIDER_BILLING_KEY_SET,
                        target_type="ai_provider",
                        target_id=provider_id,
                        details={"change": key_change},
                    )
                )
            if changed:
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.PROVIDER_BILLING_UPDATED,
                        target_type="ai_provider",
                        target_id=provider_id,
                        details={"fields": ",".join(changed)},
                    )
                )
            await uow.commit()
        return BillingView(provider, True, settings)

    async def _apply_key(self, uow: UnitOfWork, settings: BillingSettings, secret: SecretValue | None) -> str:
        if secret is None:
            return ""
        if settings.secret_id is not None:
            record = await self._vault.replace(uow, settings.secret_id, secret)
            settings.secret_hint = record.hint
            return "replaced"
        record = await self._vault.store(uow, SecretKind.BILLING_ADMIN_KEY, secret)
        settings.secret_id, settings.secret_hint = record.id, record.hint
        return "added"


class DeleteBilling:
    """Removes the key and the settings; the billed amounts already read stay (until retention)."""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, client: ClientInfo, provider_id: UUID) -> None:
        context.require(Permission.PROVIDERS_MANAGE)
        async with self._uow() as uow:
            await load_provider(uow, provider_id, for_update=True)
            settings = await uow.usage.get_billing(provider_id, for_update=True)
            if settings is None:
                await uow.commit()
                return
            await uow.usage.delete_billing(provider_id)
            if settings.secret_id is not None:
                await uow.secrets.delete(settings.secret_id)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.PROVIDER_BILLING_REMOVED,
                    target_type="ai_provider",
                    target_id=provider_id,
                )
            )
            await uow.commit()


async def _configured(uow: UnitOfWork, provider_id: UUID) -> tuple[AIProvider, BillingSettings]:
    provider = await load_provider(uow, provider_id)
    _supported(provider)
    settings = await uow.usage.get_billing(provider_id)
    if settings is None or settings.secret_id is None:
        raise BillingNotConfiguredError("Billing is not configured for this provider.")
    return provider, settings


class TestBilling:
    """Reads one day with the stored key; returns only a status and a typed error code."""

    __test__ = False  # not a pytest class

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        vault: SecretVault,
        gateway: BillingGateway,
        limiter: RateLimiter,
    ) -> None:
        self._uow, self._clock, self._vault = uow, clock, vault
        self._gateway, self._limiter = gateway, limiter

    async def execute(self, context: SecurityContext, provider_id: UUID) -> BillingTestReport:
        context.require(Permission.PROVIDERS_MANAGE)
        async with self._uow() as uow:
            provider, settings = await _configured(uow, provider_id)
        await enforce_test_limit(self._limiter)
        client = self._gateway.client(provider.provider_type)
        if client is None:
            raise BillingNotSupportedError("This provider type has no billing API.")
        async with self._uow() as uow:
            key = await self._vault.reveal(uow, settings.secret_id)  # type: ignore[arg-type]
        today = self._clock.now().astimezone(UTC).date()
        started = time.monotonic()
        error: str | None = None
        try:
            await client.fetch_costs(key, today, today + timedelta(days=1), settings.scope_filter)
        except BillingError as exc:
            error = exc.code.value
        latency = int((time.monotonic() - started) * 1000)
        return BillingTestReport(
            status=BillingStatus.OK if error is None else BillingStatus.FAILED,
            latency_ms=latency,
            tested_at=self._clock.now(),
            error_code=error,
        )


class RequestBillingSync:
    """``POST …/billing/sync``: at most once per 5 minutes per provider (``429``)."""

    def __init__(self, uow: UnitOfWorkFactory, jobs: JobQueue, limiter: RateLimiter) -> None:
        self._uow, self._jobs, self._limiter = uow, jobs, limiter

    async def execute(self, context: SecurityContext, provider_id: UUID) -> None:
        context.require(Permission.PROVIDERS_MANAGE)
        async with self._uow() as uow:
            _, settings = await _configured(uow, provider_id)
        if not settings.enabled:
            raise BillingNotConfiguredError("Billing is turned off for this provider.")
        limit = Limit(f"billing_sync:{provider_id}:5m", 1, SYNC_PER_PROVIDER)
        try:
            status = await self._limiter.hit(
                limit.name, limit=limit.limit, window_seconds=limit.window_seconds
            )
        except RateLimiterUnavailableError:
            raise ServiceUnavailableError() from None
        if not status.allowed:
            raise RateLimitedError(status.retry_after_seconds)
        await self._jobs.enqueue_billing_sync(provider_id, requested_by=context.user_id)


class ScheduleBillingSyncs:
    """The hourly beat: one sync task per provider with billing on and not synced in the last 55 minutes."""

    def __init__(self, uow: UnitOfWorkFactory, jobs: JobQueue, clock: Clock) -> None:
        self._uow, self._jobs, self._clock = uow, jobs, clock

    async def execute(self) -> int:
        due_before = self._clock.now() - SYNC_INTERVAL
        async with self._uow() as uow:
            due = await uow.usage.billing_due(due_before)
        for provider_id in due:
            await self._jobs.enqueue_billing_sync(provider_id, requested_by=None)
        return len(due)


@dataclass(frozen=True, slots=True)
class BillingSyncResult:
    status: BillingStatus | None
    """``None`` when nothing was done (billing removed or turned off meanwhile)."""
    error_code: str | None = None
    lines: int = 0
    failures: int = 0


class RunBillingSync:
    """One sync of one provider (the ``connectors`` queue). Never raises for provider failures: they go to
    ``last_error_code``; a manual sync is audited for the user who asked (without amounts)."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        vault: SecretVault,
        gateway: BillingGateway,
        *,
        notifier: Notifier | None = None,
    ) -> None:
        self._uow, self._clock, self._vault, self._gateway = uow, clock, vault, gateway
        self._notifier = notifier

    async def execute(self, provider_id: UUID, *, requested_by: UUID | None) -> BillingSyncResult:
        async with self._uow() as uow:
            provider = await uow.providers.get(provider_id)
            settings = await uow.usage.get_billing(provider_id)
            if provider is None or settings is None or settings.secret_id is None or not settings.enabled:
                return BillingSyncResult(None)
            key: SecretValue | None
            try:
                key = await self._vault.reveal(uow, settings.secret_id)
            except (SecretUnavailableError, ServiceUnavailableError):
                key = None
        client = self._gateway.client(provider.provider_type)
        today = self._clock.now().astimezone(UTC).date()
        day_from, day_to = sync_window(provider.provider_type, today)
        report: BillingReport | None = None
        error: str | None = None
        if client is None:
            error = BillingErrorCode.NOT_SUPPORTED.value
        elif key is None:
            error = BillingErrorCode.SECRET_UNAVAILABLE.value
        else:
            try:
                report = await client.fetch_costs(key, day_from, day_to, settings.scope_filter)
            except BillingError as exc:
                error = exc.code.value
        now = self._clock.now()
        async with self._uow() as uow:
            current = await uow.usage.get_billing(provider_id, for_update=True)
            if current is None or current.secret_id != settings.secret_id or not current.enabled:
                return BillingSyncResult(None)  # the key was replaced or removed meanwhile
            if report is not None:
                lines = [cost for cost in report.costs if day_from <= cost.day < day_to]
                await uow.usage.replace_billing_costs(provider_id, day_from, day_to, lines, fetched_at=now)
                current.last_sync_status = BillingStatus.OK
                current.last_error_code = None
                current.consecutive_failures = 0
                current.data_complete_until = report.data_complete_until
            else:
                lines = []
                current.last_sync_status = BillingStatus.FAILED
                current.last_error_code = error
                current.consecutive_failures += 1
            notified: list[UUID] = []
            if (
                self._notifier is not None
                and report is None
                and current.consecutive_failures == FAILURES_TO_NOTIFY
            ):
                # ADR-031 §9: once per run of failures, to the holders of providers.manage.
                notified = await self._notifier.add(
                    uow,
                    await uow.notifications.holders(Permission.PROVIDERS_MANAGE),
                    NotificationKind.BILLING_SYNC_FAILED,
                    {
                        "provider_id": str(provider_id),
                        "failures": current.consecutive_failures,
                        "error_code": error,
                    },
                )
            current.last_sync_at = now
            current.updated_at = now
            await uow.usage.save_billing(current)
            if requested_by is not None:
                details: dict[str, str | int | bool] = {
                    "status": str(current.last_sync_status),
                    "days": (day_to - day_from).days,
                    "lines": len(lines),
                }
                if error is not None:
                    details["error_code"] = error
                await uow.audit.record(
                    AuditEntry(
                        action=AuditAction.PROVIDER_BILLING_SYNCED,
                        outcome=AuditOutcome.SUCCESS if error is None else AuditOutcome.FAILURE,
                        actor_type=ActorType.WORKER,
                        actor_user_id=requested_by,
                        target_type="ai_provider",
                        target_id=provider_id,
                        details=details,
                    )
                )
            await uow.commit()
        if notified and self._notifier is not None:
            await self._notifier.mail(notified)
        return BillingSyncResult(current.last_sync_status, error, len(lines), current.consecutive_failures)
