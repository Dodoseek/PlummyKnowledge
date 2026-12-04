"""Where the relay settings come from and how they change (ADR-028 §1, §2).

``SMTP_*`` of the server configuration wins; without it the settings typed in the setup wizard or on the
administration page (``mail_settings``, the password in the vault) apply. Every write goes through
:func:`store_mail_settings`, so the wizard and the administration page follow the same rules:

- host and sender follow the rules of ``SMTP_HOST`` and ``SMTP_FROM`` (``plummy.core.mail``);
- a changed host, port, encryption or account needs the password again: otherwise an administrator session
  alone could point the stored password at another server;
- every change clears ``verified_at``: a test message proves the new settings.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.auth.throttle import AttemptThrottle
from plummy.application.errors import (
    AuthenticationRequiredError,
    InvalidInputError,
    MailManagedByServerError,
    MailNotConfiguredError,
    MailTestFailedError,
    PasswordNotSetError,
)
from plummy.application.mail.templates import relay_check_message
from plummy.application.ports import (
    Clock,
    MailDeliveryError,
    MailSender,
    MailSenderFactory,
    PasswordHasher,
    RelayConfig,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.secret_storage.vault import SecretVault, validate_secret
from plummy.application.security import ClientInfo, SecurityContext
from plummy.application.setup.validation import validate_email
from plummy.core.mail import HOST_RULE, SENDER_RULE, normalize_relay_host, normalize_sender
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.identity import Permission, UserStatus
from plummy.domain.mail import MailSecurity, MailSettings, MailSettingsSource
from plummy.domain.secrets import SecretKind

logger = logging.getLogger(__name__)

DEFAULT_PORTS: Final = {MailSecurity.STARTTLS: 587, MailSecurity.TLS: 465}
MAX_USERNAME_LENGTH: Final = 256
_PROVIDER: Final = re.compile(r"[a-z0-9_-]{1,32}")


def default_port(security: MailSecurity) -> int:
    return DEFAULT_PORTS[security]


@dataclass(frozen=True, slots=True)
class MailSettingsInput:
    """What the form sends. ``password`` ``None``: keep the stored one (allowed only while nothing it is used
    with changes). ``username`` ``None``: no authentication."""

    host: str
    security: MailSecurity
    sender: str
    port: int | None = None
    username: str | None = None
    password: str | None = None
    provider: str | None = None


@dataclass(frozen=True, slots=True)
class MailSettingsView:
    """No password, ever: only whether one is stored."""

    source: MailSettingsSource | None  # ``None``: not configured
    host: str | None
    port: int | None
    security: MailSecurity | None
    sender: str | None
    username: str | None
    password_configured: bool
    provider: str | None
    verified_at: datetime | None
    public_url_configured: bool

    @property
    def configured(self) -> bool:
        return self.source is not None and self.public_url_configured


def _view(row: MailSettings | None, *, public_url_configured: bool) -> MailSettingsView:
    if row is None:
        return MailSettingsView(None, None, None, None, None, None, False, None, None, public_url_configured)
    return MailSettingsView(
        source=MailSettingsSource.DATABASE,
        host=row.host,
        port=row.port,
        security=row.security,
        sender=row.sender,
        username=row.username,
        password_configured=row.password_secret_id is not None,
        provider=row.provider,
        verified_at=row.verified_at,
        public_url_configured=public_url_configured,
    )


class MailConfiguration:
    """The relay of this instance (ADR-028 §1): the server configuration or the database."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        vault: SecretVault,
        factory: MailSenderFactory,
        *,
        server: RelayConfig | None,
        public_url: str | None,
    ) -> None:
        self._uow, self._vault, self._factory = uow, vault, factory
        self.server = server
        self.public_url = public_url

    @property
    def factory(self) -> MailSenderFactory:
        return self._factory

    @property
    def managed_by_server(self) -> bool:
        return self.server is not None

    async def configured(self) -> bool:
        """Mail can go out: a relay and ``PUBLIC_URL`` (the links in the messages). Reads, never decrypts."""
        if self.public_url is None:
            return False
        if self.server is not None:
            return True
        async with self._uow() as uow:
            return await uow.mail_settings.get() is not None

    async def view(self) -> MailSettingsView:
        public = self.public_url is not None
        if self.server is not None:
            server = self.server
            return MailSettingsView(
                source=MailSettingsSource.SERVER,
                host=server.host,
                port=server.port,
                security=server.security,
                sender=server.sender,
                username=server.username,
                password_configured=server.password is not None,
                provider=None,
                verified_at=None,
                public_url_configured=public,
            )
        async with self._uow() as uow:
            return _view(await uow.mail_settings.get(), public_url_configured=public)

    async def relay(self) -> RelayConfig | None:
        if self.server is not None:
            return self.server
        async with self._uow() as uow:
            row = await uow.mail_settings.get()
            if row is None:
                return None
            password = (
                await self._vault.reveal(uow, row.password_secret_id)
                if row.password_secret_id is not None
                else None
            )
        return RelayConfig(
            source=MailSettingsSource.DATABASE,
            host=row.host,
            port=row.port,
            security=row.security,
            sender=row.sender,
            username=row.username,
            password=password,
        )

    async def sender(self) -> MailSender | None:
        """The adapter for the current settings, or ``None`` when mail cannot go out."""
        if self.public_url is None:
            return None
        relay = await self.relay()
        return self._factory.create(relay) if relay is not None else None

    async def send_test(self, *, to: str, organization: str | None, locale: str | None = None) -> None:
        """Synchronous, like a provider connection test: the caller waits for the relay's verdict."""
        relay = await self.relay()
        if relay is None:
            raise MailNotConfiguredError()
        try:
            await self._factory.create(relay).send(
                relay_check_message(to=to, organization=organization, locale=locale)
            )
        except MailDeliveryError as exc:
            logger.warning(
                "test message not delivered",
                extra={"reason": exc.reason, "smtp_code": exc.smtp_code, "source": relay.source.value},
            )
            raise MailTestFailedError(exc.reason, exc.smtp_code) from None


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def validate_mail_input(raw: MailSettingsInput) -> MailSettingsInput:
    try:
        host = normalize_relay_host(raw.host)
    except ValueError:
        raise InvalidInputError("host", "invalid_host", f"The host {HOST_RULE}.") from None
    try:
        sender = normalize_sender(raw.sender)
    except ValueError:
        raise InvalidInputError("sender", "invalid_sender", f"The sender {SENDER_RULE}.") from None
    port = raw.port if raw.port is not None else default_port(raw.security)
    if not 1 <= port <= 65535:
        raise InvalidInputError("port", "invalid_port", "The port must be between 1 and 65535.")
    username = _clean_optional(raw.username)
    if username is not None and (
        len(username) > MAX_USERNAME_LENGTH or not username.isprintable() or not username.isascii()
    ):
        raise InvalidInputError(
            "username",
            "invalid_username",
            "The account name must be printable ASCII, at most 256 characters.",
        )
    password = raw.password if raw.password else None
    if password is not None:
        if username is None:
            raise InvalidInputError(
                "password", "password_without_username", "A password needs an account name."
            )
        validate_secret("password", password)
    provider = _clean_optional(raw.provider)
    if provider is not None and not _PROVIDER.fullmatch(provider):
        raise InvalidInputError("provider", "invalid_provider", "Unknown provider preset.")
    return MailSettingsInput(
        host=host,
        security=raw.security,
        sender=sender,
        port=port,
        username=username,
        password=password,
        provider=provider,
    )


async def store_mail_settings(
    uow: UnitOfWork, vault: SecretVault, raw: MailSettingsInput, *, now: datetime, by: UUID | None
) -> MailSettings:
    """In the caller's transaction. Never logs or audits the password."""
    data = validate_mail_input(raw)
    assert data.port is not None  # noqa: S101 - set by validate_mail_input
    current = await uow.mail_settings.get_for_update()
    secret_id = current.password_secret_id if current is not None else None
    obsolete_secret: UUID | None = None
    if data.username is None:
        obsolete_secret, secret_id = secret_id, None
    elif data.password is not None:
        value = validate_secret("password", data.password)
        if secret_id is None:
            secret_id = (await vault.store(uow, SecretKind.SMTP_PASSWORD, value)).id
        else:
            await vault.replace(uow, secret_id, value)
    else:
        reused = current is not None and secret_id is not None
        unchanged = current is not None and (
            current.host,
            current.port,
            current.security,
            current.username,
        ) == (data.host, data.port, data.security, data.username)
        if not reused or not unchanged:
            raise InvalidInputError(
                "password",
                "password_required",
                "Enter the password: it is needed for a new server or account.",
            )
    settings = MailSettings(
        host=data.host,
        port=data.port,
        security=data.security,
        sender=data.sender,
        username=data.username,
        password_secret_id=secret_id,
        provider=data.provider,
        verified_at=None,
        updated_at=now,
        updated_by=by,
    )
    await uow.mail_settings.save(settings)
    if obsolete_secret is not None:
        await uow.secrets.delete(obsolete_secret)
    return settings


def mail_audit_details(settings: MailSettings) -> dict[str, str | int | bool]:
    """What may be logged about a relay: never the password, the account name or the sender address."""
    return {
        "host": settings.host,
        "port": settings.port,
        "security": settings.security.value,
        "authentication": settings.username is not None,
    }


# --- the administration page (ADR-028 §2) ---------------------------------------------------------------


class GetMailSettings:
    def __init__(self, mail: MailConfiguration) -> None:
        self._mail = mail

    async def execute(self, context: SecurityContext) -> MailSettingsView:
        context.require(Permission.SYSTEM_MAIL_MANAGE)
        return await self._mail.view()


@dataclass(frozen=True, slots=True)
class UpdateMailSettingsCommand:
    settings: MailSettingsInput
    current_password: str
    client: ClientInfo


class UpdateMailSettings:
    """Needs ``system.mail.manage`` and the administrator's current password (login throttling applies)."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        vault: SecretVault,
        hasher: PasswordHasher,
        throttle: AttemptThrottle,
        mail: MailConfiguration,
    ) -> None:
        self._uow, self._clock, self._vault = uow, clock, vault
        self._hasher, self._throttle, self._mail = hasher, throttle, mail

    async def execute(self, context: SecurityContext, command: UpdateMailSettingsCommand) -> MailSettingsView:
        context.require(Permission.SYSTEM_MAIL_MANAGE)
        if self._mail.managed_by_server:
            raise MailManagedByServerError()
        validate_mail_input(command.settings)
        await self._reauthenticate(context, command)
        async with self._uow() as uow:
            settings = await store_mail_settings(
                uow, self._vault, command.settings, now=self._clock.now(), by=context.user_id
            )
            await uow.audit.record(
                AuditEntry(
                    action=AuditAction.MAIL_SETTINGS_UPDATED,
                    outcome=AuditOutcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=context.user_id,
                    target_type="mail_settings",
                    ip_address=command.client.ip_address,
                    user_agent=command.client.user_agent,
                    details=mail_audit_details(settings),
                )
            )
            await uow.commit()
        return await self._mail.view()

    async def _reauthenticate(self, context: SecurityContext, command: UpdateMailSettingsCommand) -> None:
        await self._throttle.before_login(ip_address=command.client.ip_address, email=context.email)
        async with self._uow() as uow:
            user = await uow.users.get(context.user_id)
        if user is None or user.deleted_at is not None or user.status is not UserStatus.ACTIVE:
            raise AuthenticationRequiredError()
        if user.password_hash is None:
            # Signs in through the identity provider only: the CLI (SMTP_*) is the way for this account.
            raise PasswordNotSetError()
        if not await self._hasher.verify(user.password_hash, command.current_password):
            await self._throttle.login_failed(email=context.email)
            async with self._uow() as uow:
                await uow.audit.record(
                    by_user(
                        context,
                        command.client,
                        AuditAction.MAIL_SETTINGS_UPDATED,
                        target_type="user",
                        target_id=user.id,
                        details={"reason": "invalid_current_password"},
                        outcome=AuditOutcome.DENIED,
                    )
                )
                await uow.commit()
            raise InvalidInputError(
                "current_password", "invalid_current_password", "The current password is incorrect."
            )


class CheckMailSettings:
    """A test message with the current settings; success marks database settings as verified."""

    def __init__(
        self, uow: UnitOfWorkFactory, clock: Clock, throttle: AttemptThrottle, mail: MailConfiguration
    ) -> None:
        self._uow, self._clock, self._throttle, self._mail = uow, clock, throttle, mail

    async def execute(
        self, context: SecurityContext, client: ClientInfo, *, send_to: str
    ) -> MailSettingsView:
        context.require(Permission.SYSTEM_MAIL_MANAGE)
        to = validate_email(send_to, field="send_to")
        await self._throttle.before_mail_test(ip_address=client.ip_address)
        async with self._uow() as uow:
            before = await uow.mail_settings.get()
            organization = await uow.application_settings.organization_name()
        outcome = AuditOutcome.FAILURE
        details: dict[str, str | int | bool] = {"reason": "not_configured"}
        try:
            await self._mail.send_test(to=to, organization=organization, locale=context.locale)
            outcome, details = AuditOutcome.SUCCESS, {}
        except MailTestFailedError as exc:
            details = {"reason": exc.reason}
            raise
        finally:
            async with self._uow() as uow:
                if (
                    outcome is AuditOutcome.SUCCESS
                    and before is not None
                    and not self._mail.managed_by_server
                ):
                    await uow.mail_settings.mark_verified(at=self._clock.now(), updated_at=before.updated_at)
                await uow.audit.record(
                    AuditEntry(
                        action=AuditAction.MAIL_TESTED,
                        outcome=outcome,
                        actor_type=ActorType.USER,
                        actor_user_id=context.user_id,
                        target_type="mail_settings",
                        ip_address=client.ip_address,
                        user_agent=client.user_agent,
                        details=details,
                    )
                )
                await uow.commit()
        return await self._mail.view()
