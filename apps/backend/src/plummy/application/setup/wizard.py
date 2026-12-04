"""The step-by-step setup wizard (ADR-028 §3).

Every step carries the bootstrap token of ADR-006: a fresh instance can only be set up by whoever can read the
token on the server. The progress lives in ``instance_state``, so a reload continues where it stopped.

Steps: organization → mail (saved and proven by a test message) → administrator (kept as email, name and
password **hash**; an email code goes out through ``worker-mail``) → the code. Only a correct code creates the
administrator, marks the instance initialized and spends the token, in one transaction under the lock of the
``instance_state`` row (the guarantees of ADR-006 §3 hold for the wizard as for ``/setup/initialize``).

The code is issued by the worker, never by the API: like a reset token it never passes through the broker.
In the database it exists only as a hash, for 15 minutes and 5 attempts.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import unicodedata
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, TypeVar

from plummy.application.auth.sessions import IssuedSession, SessionIssuer
from plummy.application.auth.throttle import AttemptThrottle
from plummy.application.errors import (
    ApplicationError,
    InvalidInputError,
    MailManagedByServerError,
    MailTestFailedError,
    RateLimitedError,
    ServiceUnavailableError,
    SetupAdministratorMissingError,
    SetupAlreadyCompletedError,
    SetupCodeInvalidError,
    SetupMailNotVerifiedError,
    SetupTokenInvalidError,
    WebSetupDisabledError,
)
from plummy.application.mail.dispatch import param
from plummy.application.mail.settings import (
    MailConfiguration,
    MailSettingsInput,
    MailSettingsView,
    mail_audit_details,
    store_mail_settings,
    validate_mail_input,
)
from plummy.application.mail.templates import setup_code_message
from plummy.application.ports import (
    Clock,
    JobQueueUnavailableError,
    MailDeliveryError,
    MailQueue,
    MailSender,
    PasswordHasher,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.secret_storage.vault import SecretVault
from plummy.application.security import ClientInfo
from plummy.application.setup.validation import (
    AdministratorInput,
    validate_administrator,
    validate_email,
    validate_locale,
)
from plummy.core.ids import new_id
from plummy.core.security import hash_token, is_well_formed_token
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.identity import (
    InstanceState,
    SetupCodeCheck,
    SetupCodeDelivery,
    SystemRole,
    User,
    UserStatus,
)
from plummy.domain.identity.models import SETUP_CODE_RESEND_COOLDOWN, SETUP_CODE_TTL
from plummy.domain.mail import MailTemplate

logger = logging.getLogger(__name__)

T = TypeVar("T")

CODE_LENGTH: Final = 6
MAX_ORGANIZATION_NAME_LENGTH: Final = 200
_NO_TOKEN: Final = b"\x00" * 32


class WizardStep(StrEnum):
    ORGANIZATION = "organization"
    MAIL = "mail"
    ADMINISTRATOR = "administrator"
    VERIFICATION = "verification"


@dataclass(frozen=True, slots=True)
class WizardState:
    step: WizardStep
    organization_name: str | None
    public_url: str | None
    secrets_configured: bool
    mail: MailSettingsView
    mail_verified: bool
    administrator_email: str | None
    administrator_display_name: str | None
    administrator_locale: str | None
    code_delivery: SetupCodeDelivery | None
    code_expires_at: datetime | None
    code_attempts_left: int
    resend_available_at: datetime | None


def hash_code(email: str, code: str) -> bytes:
    """Bound to the address: a code sent to one address never confirms another."""
    return hashlib.sha256(f"plummy-setup-code\0{email}\0{code}".encode()).digest()


def normalize_organization_name(value: str) -> str:
    name = " ".join(unicodedata.normalize("NFC", value).split())
    if not name or len(name) > MAX_ORGANIZATION_NAME_LENGTH or not name.isprintable():
        raise InvalidInputError(
            "organization_name",
            "invalid_organization_name",
            f"The organization name must be 1 to {MAX_ORGANIZATION_NAME_LENGTH} printable characters.",
        )
    return name


@dataclass(frozen=True, slots=True)
class SetupRequest:
    bootstrap_token: str
    client: ClientInfo


class SetupWizard:
    """All steps share the guard: web setup on, the step limit, an uninitialized instance, a valid token."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        hasher: PasswordHasher,
        throttle: AttemptThrottle,
        issuer: SessionIssuer,
        vault: SecretVault,
        mail: MailConfiguration,
        queue: MailQueue,
        *,
        web_setup_enabled: bool,
    ) -> None:
        self._uow, self._clock, self._hasher = uow, clock, hasher
        self._throttle, self._issuer, self._vault = throttle, issuer, vault
        self._mail, self._queue = mail, queue
        self._web_setup_enabled = web_setup_enabled

    # --- the guard ---

    async def _authorize(self, request: SetupRequest) -> bytes:
        """Unlocked pre-check (cheap): a wrong token is rejected before any work. Returns the token hash."""
        if not self._web_setup_enabled:
            raise WebSetupDisabledError()
        await self._throttle.before_setup_step(ip_address=request.client.ip_address)
        token = request.bootstrap_token
        token_hash = hash_token(token) if is_well_formed_token(token) else _NO_TOKEN
        async with self._uow() as uow:
            state = await uow.instance.get()
        await self._check(state, token_hash, request.client)
        return token_hash

    async def _locked(
        self,
        request: SetupRequest,
        token_hash: bytes,
        work: Callable[[UnitOfWork, InstanceState], Awaitable[T]],
    ) -> T:
        """``work`` runs under the row lock after the state is checked again; the caller's transaction commits
        only when ``work`` returns."""
        async with self._uow() as uow:
            state = await uow.instance.get_for_update()
            rejection = self._rejection(state, token_hash)
            if rejection is None:
                result = await work(uow, state)
                await uow.commit()
                return result
        await self._reject(rejection, request.client)
        raise rejection

    def _rejection(self, state: InstanceState, token_hash: bytes) -> ApplicationError | None:
        if state.is_initialized:
            return SetupAlreadyCompletedError()
        if not state.accepts_bootstrap_token(token_hash, now=self._clock.now()):
            return SetupTokenInvalidError()
        return None

    async def _check(self, state: InstanceState, token_hash: bytes, client: ClientInfo) -> None:
        rejection = self._rejection(state, token_hash)
        if rejection is not None:
            await self._reject(rejection, client)
            raise rejection

    async def _reject(self, rejection: ApplicationError, client: ClientInfo) -> None:
        token_invalid = isinstance(rejection, SetupTokenInvalidError)
        reason = "token_invalid" if token_invalid else "already_completed"
        logger.warning("setup step rejected", extra={"reason": reason})
        if token_invalid:
            await self._throttle.setup_failed(ip_address=client.ip_address)
        await self._audit(AuditAction.SETUP_STEP_REJECTED, client, AuditOutcome.DENIED, {"reason": reason})

    async def _audit(
        self,
        action: AuditAction,
        client: ClientInfo,
        outcome: AuditOutcome = AuditOutcome.SUCCESS,
        details: dict[str, str | int | bool] | None = None,
        uow: UnitOfWork | None = None,
    ) -> None:
        entry = AuditEntry(
            action=action,
            outcome=outcome,
            actor_type=ActorType.ANONYMOUS,
            ip_address=client.ip_address,
            user_agent=client.user_agent,
            details=details or {},
        )
        if uow is not None:
            await uow.audit.record(entry)
            return
        async with self._uow() as own:
            await own.audit.record(entry)
            await own.commit()

    # --- the state ---

    async def state(self, request: SetupRequest) -> WizardState:
        await self._authorize(request)
        return await self._state()

    async def _state(self) -> WizardState:
        async with self._uow() as uow:
            state = await uow.instance.get()
            organization = await uow.application_settings.organization_name()
        mail = await self._mail.view()
        verified = state.setup_mail_verified_at is not None and mail.source is not None
        if organization is None:
            step = WizardStep.ORGANIZATION
        elif not verified:
            step = WizardStep.MAIL
        elif state.setup_admin_email is None:
            step = WizardStep.ADMINISTRATOR
        else:
            step = WizardStep.VERIFICATION
        resend_at = (
            state.setup_code_requested_at + SETUP_CODE_RESEND_COOLDOWN
            if state.setup_code_requested_at is not None
            else None
        )
        return WizardState(
            step=step,
            organization_name=organization,
            public_url=self._mail.public_url,
            secrets_configured=self._vault.configured,
            mail=mail,
            mail_verified=verified,
            administrator_email=state.setup_admin_email,
            administrator_display_name=state.setup_admin_display_name,
            administrator_locale=state.setup_admin_locale,
            code_delivery=state.setup_code_delivery,
            code_expires_at=state.setup_code_expires_at,
            code_attempts_left=state.code_attempts_left,
            resend_available_at=resend_at,
        )

    # --- organization ---

    async def set_organization(self, request: SetupRequest, *, name: str) -> WizardState:
        token_hash = await self._authorize(request)
        organization = normalize_organization_name(name)

        async def work(uow: UnitOfWork, state: InstanceState) -> None:
            await uow.application_settings.set_organization_name(organization, at=self._clock.now(), by=None)
            await self._audit(AuditAction.SETUP_ORGANIZATION_SET, request.client, uow=uow)

        await self._locked(request, token_hash, work)
        return await self._state()

    # --- mail ---

    async def save_mail(self, request: SetupRequest, settings: MailSettingsInput) -> WizardState:
        token_hash = await self._authorize(request)
        if self._mail.managed_by_server:
            raise MailManagedByServerError()
        validate_mail_input(settings)

        async def work(uow: UnitOfWork, state: InstanceState) -> None:
            saved = await store_mail_settings(uow, self._vault, settings, now=self._clock.now(), by=None)
            state.setup_mail_verified_at = None
            await uow.instance.save(state)
            await self._audit(
                AuditAction.SETUP_MAIL_SAVED, request.client, details=mail_audit_details(saved), uow=uow
            )

        await self._locked(request, token_hash, work)
        return await self._state()

    async def test_mail(
        self, request: SetupRequest, *, send_to: str, locale: str | None = None
    ) -> WizardState:
        token_hash = await self._authorize(request)
        to = validate_email(send_to, field="send_to")
        locale = validate_locale(locale, field="locale")
        await self._throttle.before_mail_test(ip_address=request.client.ip_address)
        async with self._uow() as uow:
            before = await uow.mail_settings.get()
            organization = await uow.application_settings.organization_name()
        try:
            await self._mail.send_test(to=to, organization=organization, locale=locale)
        except MailTestFailedError as exc:
            await self._audit(
                AuditAction.SETUP_MAIL_TESTED, request.client, AuditOutcome.FAILURE, {"reason": exc.reason}
            )
            raise

        async def work(uow: UnitOfWork, state: InstanceState) -> None:
            now = self._clock.now()
            if self._mail.managed_by_server or (
                before is not None
                and await uow.mail_settings.mark_verified(at=now, updated_at=before.updated_at)
            ):
                state.setup_mail_verified_at = now
            # Otherwise the settings changed while the message was on its way: the test proves nothing.
            await uow.instance.save(state)
            await self._audit(AuditAction.SETUP_MAIL_TESTED, request.client, uow=uow)

        await self._locked(request, token_hash, work)
        return await self._state()

    # --- administrator and code ---

    async def set_administrator(self, request: SetupRequest, raw: AdministratorInput) -> WizardState:
        token_hash = await self._authorize(request)
        admin = validate_administrator(raw)
        password_hash = await self._hasher.hash(admin.password)

        async def work(uow: UnitOfWork, state: InstanceState) -> datetime:
            if state.setup_mail_verified_at is None:
                raise SetupMailNotVerifiedError()
            now = self._clock.now()
            state.set_pending_administrator(
                email=admin.email,
                display_name=admin.display_name,
                password_hash=password_hash,
                now=now,
                locale=admin.locale,
            )
            await uow.instance.save(state)
            await self._audit(AuditAction.SETUP_ADMINISTRATOR_SET, request.client, uow=uow)
            return now

        requested_at = await self._locked(request, token_hash, work)
        await self._send_code(requested_at)
        return await self._state()

    async def resend_code(self, request: SetupRequest) -> WizardState:
        token_hash = await self._authorize(request)

        async def work(uow: UnitOfWork, state: InstanceState) -> datetime:
            if state.setup_mail_verified_at is None:
                raise SetupMailNotVerifiedError()
            if state.setup_admin_email is None:
                raise SetupAdministratorMissingError()
            now = self._clock.now()
            wait = state.code_cooldown_left(now=now)
            if wait.total_seconds() > 0:
                raise RateLimitedError(int(wait.total_seconds()) + 1)
            state.request_code(now=now)
            await uow.instance.save(state)
            return now

        requested_at = await self._locked(request, token_hash, work)
        await self._send_code(requested_at)
        return await self._state()

    async def _send_code(self, requested_at: datetime) -> None:
        try:
            await self._queue.enqueue_mail(
                MailTemplate.SETUP_CODE, {"requested_at": requested_at.isoformat()}
            )
        except JobQueueUnavailableError:
            async with self._uow() as uow:
                state = await uow.instance.get_for_update()
                if state.setup_code_requested_at == requested_at:
                    # Nothing will be sent: allow a new request at once instead of after the cooldown.
                    state.code_failed()
                    state.setup_code_requested_at = None
                    await uow.instance.save(state)
                    await uow.commit()
            raise ServiceUnavailableError() from None

    async def complete(
        self, request: SetupRequest, *, code: str, previous_token: str | None = None
    ) -> IssuedSession:
        token_hash = await self._authorize(request)
        code = code.strip()
        now = self._clock.now()
        async with self._uow() as uow:
            state = await uow.instance.get_for_update()
            rejection = self._rejection(state, token_hash)
            if rejection is None:
                email = state.setup_admin_email
                if email is None or state.setup_admin_password_hash is None:
                    raise SetupAdministratorMissingError()
                well_formed = len(code) == CODE_LENGTH and code.isascii() and code.isdigit()
                check = (
                    state.check_code(hash_code(email, code), now=now)
                    if well_formed
                    else state.reject_malformed_code()
                )
                if check is not SetupCodeCheck.ACCEPTED:
                    await uow.instance.save(state)
                    await self._audit(
                        AuditAction.SETUP_CODE_REJECTED,
                        request.client,
                        AuditOutcome.DENIED,
                        {"reason": check.value},
                        uow=uow,
                    )
                    await uow.commit()
                    await self._throttle.setup_failed(ip_address=request.client.ip_address)
                    raise SetupCodeInvalidError(state.code_attempts_left)
                user = User(
                    id=new_id(),
                    email=email,
                    display_name=state.setup_admin_display_name or email,
                    password_hash=state.setup_admin_password_hash,
                    status=UserStatus.ACTIVE,
                    created_at=now,
                    password_changed_at=now,
                    locale=state.setup_admin_locale,
                )
                if await uow.users.get_by_email(email) is not None:
                    raise SetupAdministratorMissingError("A user with this email already exists.")
                await uow.users.add(user)
                await uow.roles.assign(user.id, SystemRole.ADMIN.value, granted_by=None)
                state.mark_initialized(by_user_id=user.id, now=now)
                await uow.instance.save(state)
                issued = await self._issuer.issue(
                    uow, user, now=now, client=request.client, previous_token=previous_token
                )
                await uow.audit.record(
                    AuditEntry(
                        action=AuditAction.SETUP_COMPLETED,
                        outcome=AuditOutcome.SUCCESS,
                        actor_type=ActorType.USER,
                        actor_user_id=user.id,
                        target_type="user",
                        target_id=user.id,
                        ip_address=request.client.ip_address,
                        user_agent=request.client.user_agent,
                        details={"via": "wizard"},
                    )
                )
                await uow.commit()
                logger.info("instance initialized", extra={"via": "wizard"})
                return issued
        await self._reject(rejection, request.client)
        raise rejection


# --- the worker -----------------------------------------------------------------------------------------


class SendSetupCode:
    """``worker-mail``: issues the code for the request named by ``requested_at`` and mails it. A request that
    was replaced or answered meanwhile is skipped. A transient failure keeps the request pending (the task is
    retried with a new code); a permanent one, or the last attempt, marks it failed."""

    def __init__(
        self, uow: UnitOfWorkFactory, clock: Clock, sender: MailSender | None, *, max_attempts: int
    ) -> None:
        self._uow, self._clock, self._sender = uow, clock, sender
        self._max_attempts = max_attempts

    async def execute(self, params: Mapping[str, str], attempt: int) -> str:
        requested_at = param(params, "requested_at")
        code = f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"
        async with self._uow() as uow:
            state = await uow.instance.get_for_update()
            if not self._current(state, requested_at):
                return "stale"
            email = state.setup_admin_email
            assert email is not None  # noqa: S101 - checked by _current
            if self._sender is None:
                state.code_failed()
                await uow.instance.save(state)
                await uow.commit()
                return "disabled"
            state.issue_code(hash_code(email, code), now=self._clock.now())
            await uow.instance.save(state)
            organization = await uow.application_settings.organization_name()
            locale = state.setup_admin_locale
            await uow.commit()
        try:
            await self._sender.send(
                setup_code_message(
                    to=email, code=code, ttl=SETUP_CODE_TTL, organization=organization, locale=locale
                )
            )
        except MailDeliveryError as exc:
            final = not exc.transient or attempt >= self._max_attempts
            await self._finish(requested_at, delivered=False, final=final, reason=exc.reason)
            raise
        await self._finish(requested_at, delivered=True, final=True, reason=None)
        return "sent"

    @staticmethod
    def _current(state: InstanceState, requested_at: str) -> bool:
        return (
            not state.is_initialized
            and state.setup_admin_email is not None
            and state.setup_code_requested_at is not None
            and state.setup_code_requested_at.isoformat() == requested_at
            and state.setup_code_delivery is SetupCodeDelivery.PENDING
        )

    async def _finish(self, requested_at: str, *, delivered: bool, final: bool, reason: str | None) -> None:
        async with self._uow() as uow:
            state = await uow.instance.get_for_update()
            if self._current(state, requested_at):
                if delivered:
                    state.code_sent()
                elif final:
                    state.code_failed()
                await uow.instance.save(state)
            await uow.audit.record(
                AuditEntry(
                    action=AuditAction.SETUP_CODE_SENT,
                    outcome=AuditOutcome.SUCCESS if delivered else AuditOutcome.FAILURE,
                    actor_type=ActorType.SYSTEM,
                    details={} if reason is None else {"reason": reason},
                )
            )
            await uow.commit()
