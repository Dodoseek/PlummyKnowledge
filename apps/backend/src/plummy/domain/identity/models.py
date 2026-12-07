"""Identity entities and their rules. Plain dataclasses: persistence lives in infrastructure."""

from __future__ import annotations

import hmac
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

MAX_DISPLAY_NAME_LENGTH = 200
MAX_USER_AGENT_LENGTH = 512
# An interface language tag (ADR-029 §4): `ll` or `ll-RR`. Format only: the catalogs belong to the frontend.
LOCALE_PATTERN = re.compile(r"[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?")


class UserStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    INVITED = "invited"


class SessionRevokeReason(StrEnum):
    LOGOUT = "logout"
    SUPERSEDED = "superseded"
    ADMIN = "admin"
    PASSWORD_CHANGE = "password_change"  # noqa: S105 - a revoke reason, not a secret
    USER_DISABLED = "user_disabled"
    IDENTITY_UNLINKED = "identity_unlinked"
    PASSWORD_RESET = "password_reset"  # noqa: S105 - a revoke reason, not a secret


class AuthMethod(StrEnum):
    """How a session was established (ADR-026 §5)."""

    PASSWORD = "password"  # noqa: S105 - a sign-in method, not a secret
    OIDC = "oidc"


class SessionState(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"
    EXPIRED = "expired"  # also: the user can no longer sign in, or the password changed after login


class InvalidDisplayNameError(ValueError):
    pass


def normalize_display_name(value: str) -> str:
    """Trimmed display name: 1-200 characters, no control characters."""
    name = value.strip()
    if not name or len(name) > MAX_DISPLAY_NAME_LENGTH:
        raise InvalidDisplayNameError(f"Display name must be 1-{MAX_DISPLAY_NAME_LENGTH} characters long.")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"} for char in name):
        raise InvalidDisplayNameError("Display name must not contain control characters.")
    return name


class InvalidLocaleError(ValueError):
    pass


def normalize_locale(value: str) -> str:
    """A language tag such as ``en``, ``pt-BR`` or ``zh-Hant`` (language, script, region) (ADR-029 §4)."""
    if LOCALE_PATTERN.fullmatch(value) is None:
        raise InvalidLocaleError("The language must be a tag such as en, pt-BR or zh-Hant.")
    return value


@dataclass(slots=True)
class User:
    id: UUID
    email: str
    display_name: str
    password_hash: str | None
    status: UserStatus
    created_at: datetime
    password_changed_at: datetime | None = None
    last_login_at: datetime | None = None
    deleted_at: datetime | None = None
    locale: str | None = None  # the chosen interface language; None: not chosen (ADR-029)

    @property
    def can_sign_in(self) -> bool:
        return self.status is UserStatus.ACTIVE and self.deleted_at is None and self.password_hash is not None


@dataclass(slots=True)
class UserSession:
    id: UUID
    user_id: UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None
    revoke_reason: SessionRevokeReason | None = None
    user_agent: str | None = None
    ip_address: str | None = None
    auth_method: AuthMethod = AuthMethod.PASSWORD

    def idle_expires_at(self, idle_ttl: timedelta) -> datetime:
        return min(self.last_seen_at + idle_ttl, self.expires_at)

    def state(self, user: User, *, now: datetime, idle_ttl: timedelta) -> SessionState:
        """ADR-013 §1: revoked, absolutely or idly expired, inactive user, password changed after login."""
        if self.revoked_at is not None:
            return SessionState.REVOKED
        if now >= self.expires_at or now >= self.last_seen_at + idle_ttl:
            return SessionState.EXPIRED
        if user.status is not UserStatus.ACTIVE or user.deleted_at is not None:
            return SessionState.EXPIRED
        if user.password_changed_at is not None and self.created_at < user.password_changed_at:
            return SessionState.EXPIRED
        return SessionState.ACTIVE


MAX_SUBJECT_LENGTH = 255


@dataclass(slots=True)
class UserIdentity:
    """The pair (``issuer``, ``subject``) of the OpenID Connect provider linked to a user (ADR-026 §4).

    ``email`` is what the provider said at the last sign-in, for display only: sign-in never matches on it."""

    id: UUID
    user_id: UUID
    issuer: str
    subject: str
    email: str | None
    created_at: datetime
    last_login_at: datetime | None = None


# The email code of the setup wizard (ADR-028 §3).
SETUP_CODE_TTL = timedelta(minutes=15)
SETUP_CODE_MAX_ATTEMPTS = 5
SETUP_CODE_RESEND_COOLDOWN = timedelta(seconds=60)


class SetupCodeDelivery(StrEnum):
    PENDING = "pending"  # queued: the worker issues and sends the code
    SENT = "sent"
    FAILED = "failed"  # the relay refused it for good: ask for a new code after fixing the mail settings


class SetupCodeCheck(StrEnum):
    ACCEPTED = "accepted"
    NO_CODE = "no_code"  # none issued, used up or replaced
    EXPIRED = "expired"
    MISMATCH = "mismatch"


@dataclass(slots=True)
class InstanceState:
    """The singleton row with the instance's setup state (ADR-006, DATABASE_SCHEMA.md §3.0).

    The ``setup_*`` fields are the progress of the setup wizard (ADR-028 §3): the administrator waiting for
    the email code (the password only as its hash) and the code itself (only as its hash). They are cleared
    when the instance is initialized.
    """

    initialized_at: datetime | None
    initialized_by_user_id: UUID | None
    bootstrap_token_hash: bytes | None
    bootstrap_token_expires_at: datetime | None
    bootstrap_token_used_at: datetime | None
    setup_admin_email: str | None = None
    setup_admin_display_name: str | None = None
    setup_admin_password_hash: str | None = None
    setup_admin_locale: str | None = None  # the language picked in the wizard (ADR-029 §3)
    setup_code_hash: bytes | None = None
    setup_code_expires_at: datetime | None = None
    setup_code_attempts: int = 0
    setup_code_requested_at: datetime | None = None
    setup_code_delivery: SetupCodeDelivery | None = None
    setup_mail_verified_at: datetime | None = None  # a test message went out with the current settings

    @property
    def is_initialized(self) -> bool:
        return self.initialized_at is not None

    def has_usable_bootstrap_token(self, *, now: datetime) -> bool:
        return (
            not self.is_initialized
            and self.bootstrap_token_hash is not None
            and self.bootstrap_token_used_at is None
            and self.bootstrap_token_expires_at is not None
            and now < self.bootstrap_token_expires_at
        )

    def accepts_bootstrap_token(self, token_hash: bytes, *, now: datetime) -> bool:
        """Constant-time comparison; an expired, used or absent token never matches."""
        stored = self.bootstrap_token_hash or b"\x00" * 32
        matches = hmac.compare_digest(stored, token_hash)
        return matches and self.has_usable_bootstrap_token(now=now)

    def issue_bootstrap_token(self, token_hash: bytes, *, expires_at: datetime) -> None:
        if self.is_initialized:
            raise ValueError("instance is already initialized")
        self.bootstrap_token_hash = token_hash
        self.bootstrap_token_expires_at = expires_at
        self.bootstrap_token_used_at = None

    def mark_initialized(self, *, by_user_id: UUID, now: datetime) -> None:
        if self.is_initialized:
            raise ValueError("instance is already initialized")
        self.initialized_at = now
        self.initialized_by_user_id = by_user_id
        # The token is spent: its hash is erased so it can never be checked again.
        if self.bootstrap_token_hash is not None:
            self.bootstrap_token_used_at = now
        self.bootstrap_token_hash = None
        self.bootstrap_token_expires_at = None
        self.setup_admin_email = None
        self.setup_admin_display_name = None
        self.setup_admin_password_hash = None
        self.setup_admin_locale = None
        self._forget_code()
        self.setup_code_requested_at = None
        self.setup_code_delivery = None
        self.setup_mail_verified_at = None

    # --- the setup wizard (ADR-028 §3) ---

    def set_pending_administrator(
        self,
        *,
        email: str,
        display_name: str,
        password_hash: str,
        now: datetime,
        locale: str | None = None,
    ) -> None:
        """Every change asks for a new code: a code sent to another address must never confirm this one."""
        if self.is_initialized:
            raise ValueError("instance is already initialized")
        self.setup_admin_email = email
        self.setup_admin_display_name = display_name
        self.setup_admin_password_hash = password_hash
        self.setup_admin_locale = locale
        self.request_code(now=now)

    def code_cooldown_left(self, *, now: datetime) -> timedelta:
        if self.setup_code_requested_at is None:
            return timedelta(0)
        return max(timedelta(0), self.setup_code_requested_at + SETUP_CODE_RESEND_COOLDOWN - now)

    def request_code(self, *, now: datetime) -> None:
        self._forget_code()
        self.setup_code_requested_at = now
        self.setup_code_delivery = SetupCodeDelivery.PENDING

    def issue_code(self, code_hash: bytes, *, now: datetime) -> None:
        self.setup_code_hash = code_hash
        self.setup_code_expires_at = now + SETUP_CODE_TTL
        self.setup_code_attempts = 0

    def code_sent(self) -> None:
        self.setup_code_delivery = SetupCodeDelivery.SENT

    def code_failed(self) -> None:
        self._forget_code()
        self.setup_code_delivery = SetupCodeDelivery.FAILED

    def check_code(self, code_hash: bytes, *, now: datetime) -> SetupCodeCheck:
        """Constant-time comparison; the fifth wrong code (or an expired one) is forgotten for good."""
        if self.setup_code_hash is None or self.setup_code_expires_at is None:
            return SetupCodeCheck.NO_CODE
        if now >= self.setup_code_expires_at:
            self._forget_code()
            return SetupCodeCheck.EXPIRED
        if hmac.compare_digest(self.setup_code_hash, code_hash):
            return SetupCodeCheck.ACCEPTED
        return self._wrong_code()

    def reject_malformed_code(self) -> SetupCodeCheck:
        """Something that is not a code at all costs an attempt like a wrong code."""
        if self.setup_code_hash is None:
            return SetupCodeCheck.NO_CODE
        return self._wrong_code()

    def _wrong_code(self) -> SetupCodeCheck:
        self.setup_code_attempts += 1
        if self.setup_code_attempts >= SETUP_CODE_MAX_ATTEMPTS:
            self._forget_code()
        return SetupCodeCheck.MISMATCH

    @property
    def code_attempts_left(self) -> int:
        if self.setup_code_hash is None:
            return 0
        return max(0, SETUP_CODE_MAX_ATTEMPTS - self.setup_code_attempts)

    def _forget_code(self) -> None:
        self.setup_code_hash = None
        self.setup_code_expires_at = None
        self.setup_code_attempts = 0
