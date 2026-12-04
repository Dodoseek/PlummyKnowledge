"""Password reset by email (ADR-027).

Three steps, three places:

1. :class:`RequestPasswordReset` (API, public): checks the limits and hands the canonical email to the
   ``mail`` queue. Whatever the address, the caller gets the same answer at the same cost: whether an account
   exists is decided only in the worker.
2. :class:`SendPasswordResetMail` (worker): finds an eligible user (active, with a password), issues a token
   (its SHA-256 replaces the user's earlier one), and mails the link. The token exists nowhere else.
3. :class:`CompletePasswordReset` (API, public): checks the token under a row lock, sets the password, deletes
   the token and revokes every session of the user, in one transaction. Every refusal looks the same to the
   client (``password_reset_token_invalid``); the reason is only in the audit log.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from plummy.application.auth.throttle import AttemptThrottle
from plummy.application.errors import (
    NotFoundError,
    PasswordLoginDisabledError,
    PasswordResetTokenInvalidError,
    ServiceUnavailableError,
)
from plummy.application.ports import (
    Clock,
    JobQueueUnavailableError,
    MailAvailability,
    MailDeliveryError,
    MailQueue,
    MailSender,
    OutgoingMail,
    PasswordHasher,
    PasswordResetRecord,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.security import ClientInfo
from plummy.application.setup.validation import validate_email, validate_password
from plummy.core.security import generate_token, hash_token, is_well_formed_token
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.identity import SessionRevokeReason, User, UserStatus
from plummy.domain.mail import MailTemplate

RESET_TOKEN_TTL: Final = timedelta(minutes=30)
# A second request for the same account within this window sends nothing (double clicks, mail bombing).
RESEND_COOLDOWN: Final = timedelta(seconds=60)
INVALID_LINK: Final = "The password reset link is invalid or has expired."
RESET_PATH: Final = "/reset-password#token="


@dataclass(frozen=True, slots=True)
class PasswordResetAvailability:
    """``mail_configured``: a relay and PUBLIC_URL (ADR-027 §2); with settings in the database (ADR-028 §1) it
    is checked on every request. ``password_login_enabled``: ADR-026 §6."""

    mail_configured: bool | MailAvailability
    password_login_enabled: bool

    async def _mail(self) -> bool:
        if isinstance(self.mail_configured, bool):
            return self.mail_configured
        return await self.mail_configured.configured()

    async def enabled(self) -> bool:
        return self.password_login_enabled and await self._mail()

    async def require(self) -> None:
        if not await self._mail():
            raise NotFoundError()
        if not self.password_login_enabled:
            # A password would be of no use: users sign in through the identity provider.
            raise PasswordLoginDisabledError()


def _eligible(user: User | None) -> bool:
    return (
        user is not None
        and user.deleted_at is None
        and user.status is UserStatus.ACTIVE
        and user.password_hash is not None
    )


# --- 1. request (API) -----------------------------------------------------------------------------------


class RequestPasswordReset:
    def __init__(
        self,
        availability: PasswordResetAvailability,
        throttle: AttemptThrottle,
        queue: MailQueue,
    ) -> None:
        self._availability, self._throttle, self._queue = availability, throttle, queue

    async def execute(self, *, email: str, client: ClientInfo) -> None:
        await self._availability.require()
        canonical = validate_email(email, field="email")
        await self._throttle.before_password_reset_request(ip_address=client.ip_address, email=canonical)
        try:
            await self._queue.enqueue_mail(MailTemplate.PASSWORD_RESET, {"email": canonical})
        except JobQueueUnavailableError:
            raise ServiceUnavailableError() from None


# --- 2. issue the token and send the message (worker) ---------------------------------------------------


class ResetMailOutcome(StrEnum):
    SENT = "sent"
    UNKNOWN_EMAIL = "unknown_email"
    NOT_ELIGIBLE = "not_eligible"  # invited, disabled or without a password (sign-in through the IdP)
    COOLDOWN = "cooldown"
    DISABLED = "disabled"  # mail or password sign-in turned off since the request was queued


def reset_message(*, to: str, public_url: str, token: str) -> OutgoingMail:
    """Plain text, fixed wording: nothing in it comes from user input except the recipient address."""
    link = public_url.rstrip("/") + RESET_PATH + token
    minutes = int(RESET_TOKEN_TTL.total_seconds() // 60)
    text = (
        f"Someone asked to reset the password of your PlummyKnowledge account at {public_url.rstrip('/')}.\n"
        "\n"
        f"Open this link to choose a new password. It works once and expires in {minutes} minutes:\n"
        "\n"
        f"{link}\n"
        "\n"
        "If you did not ask for this, ignore this message: your password stays the same.\n"
    )
    return OutgoingMail(to=to, subject="Reset your PlummyKnowledge password", text=text)


class SendPasswordResetMail:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        sender: MailSender | None,
        *,
        public_url: str | None,
        password_login_enabled: bool,
    ) -> None:
        self._uow, self._clock, self._sender = uow, clock, sender
        self._public_url, self._password_login_enabled = public_url, password_login_enabled

    async def execute(self, email: str, *, attempt: int = 1) -> ResetMailOutcome:
        """Raises :class:`MailDeliveryError` when delivery failed; a ``transient`` one is worth a retry
        (``attempt`` > 1 skips the cooldown: the earlier attempt's link was never delivered)."""
        if self._sender is None or self._public_url is None or not self._password_login_enabled:
            return ResetMailOutcome.DISABLED
        now = self._clock.now()
        token = generate_token()
        async with self._uow() as uow:
            await uow.password_resets.delete_expired(now=now)
            user = await uow.users.get_by_email(email)
            outcome: ResetMailOutcome | None = None
            if user is None:
                outcome = ResetMailOutcome.UNKNOWN_EMAIL
            elif not _eligible(user):
                outcome = ResetMailOutcome.NOT_ELIGIBLE
            elif attempt == 1 and await self._recently_sent(uow, user.id, now):
                outcome = ResetMailOutcome.COOLDOWN
            if outcome is not None:
                await self._record(
                    uow,
                    outcome=AuditOutcome.DENIED,
                    user_id=user.id if user else None,
                    details={"reason": outcome.value},
                )
                await uow.commit()
                return outcome
            assert user is not None  # noqa: S101 - narrowed above
            await uow.password_resets.put(
                user.id, hash_token(token), created_at=now, expires_at=now + RESET_TOKEN_TTL
            )
            await uow.commit()
        try:
            await self._sender.send(reset_message(to=user.email, public_url=self._public_url, token=token))
        except MailDeliveryError as exc:
            async with self._uow() as uow:
                if not exc.transient:
                    # Never delivered and never retried: nothing may stay usable.
                    await uow.password_resets.delete(user.id)
                details: dict[str, str | int | bool] = {"reason": exc.reason, "attempt": attempt}
                if exc.smtp_code is not None:
                    details["smtp_code"] = exc.smtp_code
                await self._record(uow, outcome=AuditOutcome.FAILURE, user_id=user.id, details=details)
                await uow.commit()
            raise
        async with self._uow() as uow:
            await self._record(
                uow, outcome=AuditOutcome.SUCCESS, user_id=user.id, details={"attempt": attempt}
            )
            await uow.commit()
        return ResetMailOutcome.SENT

    @staticmethod
    async def _recently_sent(uow: UnitOfWork, user_id: UUID, now: datetime) -> bool:
        record: PasswordResetRecord | None = await uow.password_resets.get_for_user(user_id)
        return record is not None and record.expires_at > now and now - record.created_at < RESEND_COOLDOWN

    @staticmethod
    async def _record(
        uow: UnitOfWork,
        *,
        outcome: AuditOutcome,
        user_id: UUID | None,
        details: dict[str, str | int | bool],
    ) -> None:
        await uow.audit.record(
            AuditEntry(
                action=AuditAction.AUTH_PASSWORD_RESET_REQUESTED,
                outcome=outcome,
                actor_type=ActorType.SYSTEM,
                target_type="user" if user_id else None,
                target_id=user_id,
                details=details,
            )
        )


# --- 3. complete (API) ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CompletePasswordResetCommand:
    token: str
    password: str
    client: ClientInfo


class _RejectedError(Exception):
    def __init__(self, reason: str, user_id: UUID | None = None) -> None:
        super().__init__(reason)
        self.reason, self.user_id = reason, user_id


async def _usable_user(uow: UnitOfWork, token_hash: bytes, *, now: datetime, lock: bool) -> User:
    record = await uow.password_resets.find(token_hash)
    if record is None:
        raise _RejectedError("unknown_token")
    if now >= record.expires_at:
        raise _RejectedError("expired", record.user_id)
    user = await (uow.users.get_for_update(record.user_id) if lock else uow.users.get(record.user_id))
    if user is None or not _eligible(user):
        raise _RejectedError("not_eligible", record.user_id)
    if user.password_changed_at is not None and user.password_changed_at >= record.created_at:
        # The password changed after the link was issued (another reset, the account page, the CLI).
        raise _RejectedError("password_changed", record.user_id)
    return user


class CompletePasswordReset:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        hasher: PasswordHasher,
        throttle: AttemptThrottle,
        availability: PasswordResetAvailability,
    ) -> None:
        self._uow, self._clock, self._hasher = uow, clock, hasher
        self._throttle, self._availability = throttle, availability

    async def execute(self, command: CompletePasswordResetCommand) -> int:
        """Returns the number of revoked sessions."""
        await self._availability.require()
        await self._throttle.before_password_reset(ip_address=command.client.ip_address)
        try:
            return await self._reset(command)
        except _RejectedError as rejected:
            await self._record_rejection(command.client, rejected)
            raise PasswordResetTokenInvalidError(INVALID_LINK) from None

    async def _reset(self, command: CompletePasswordResetCommand) -> int:
        if not is_well_formed_token(command.token):
            raise _RejectedError("malformed_token")
        token_hash = hash_token(command.token)
        async with self._uow() as uow:
            user = await _usable_user(uow, token_hash, now=self._clock.now(), lock=False)
        # A policy violation keeps the link usable: the user just picks another password.
        validate_password(command.password, email=user.email, field="password")
        password_hash = await self._hasher.hash(command.password)
        now = self._clock.now()
        async with self._uow() as uow:
            # Checked again under the lock: the link may have been used or replaced while we were hashing.
            user = await _usable_user(uow, token_hash, now=now, lock=True)
            await uow.users.set_password(user.id, password_hash=password_hash, changed_at=now)
            await uow.password_resets.delete(user.id)
            revoked = await uow.sessions.revoke_all_for_user(
                user.id, reason=SessionRevokeReason.PASSWORD_RESET, at=now
            )
            await uow.audit.record(
                AuditEntry(
                    action=AuditAction.AUTH_PASSWORD_RESET,
                    outcome=AuditOutcome.SUCCESS,
                    actor_type=ActorType.ANONYMOUS,
                    target_type="user",
                    target_id=user.id,
                    ip_address=command.client.ip_address,
                    user_agent=command.client.user_agent,
                    details={"sessions_revoked": revoked},
                )
            )
            await uow.commit()
        return revoked

    async def _record_rejection(self, client: ClientInfo, rejected: _RejectedError) -> None:
        async with self._uow() as uow:
            await uow.audit.record(
                AuditEntry(
                    action=AuditAction.AUTH_PASSWORD_RESET,
                    outcome=AuditOutcome.DENIED,
                    actor_type=ActorType.ANONYMOUS,
                    target_type="user" if rejected.user_id else None,
                    target_id=rejected.user_id,
                    ip_address=client.ip_address,
                    user_agent=client.user_agent,
                    details={"reason": rejected.reason},
                )
            )
            await uow.commit()
