"""OAuth clients of the connectors: the server configuration or the settings page (ADR-034).

``GOOGLE_OAUTH_*`` / ``MICROSOFT_OAUTH_*`` of the server configuration win for their type; otherwise the row
of ``connector_settings`` typed on the settings page applies (the client secret in the vault). The adapters
are built on every call, so a change applies at once in the API and the workers.

A new client or tenant cannot use the refresh tokens issued to the old one: replacing or removing it marks
the credentials of that type ``revoked`` and their sources ``error`` (``connector_auth_revoked``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from plummy.application.auth.reauthenticate import reauthenticate
from plummy.application.auth.throttle import AttemptThrottle
from plummy.application.errors import ConnectorManagedByServerError, InvalidInputError, NotFoundError
from plummy.application.ports import Clock, PasswordHasher, UnitOfWork, UnitOfWorkFactory
from plummy.application.secret_storage.vault import SecretVault, validate_secret
from plummy.application.security import ClientInfo, SecurityContext
from plummy.application.sources.ports import (
    DataSourceConnector,
    OAuthClient,
    OAuthClientConfig,
    SourceProviderFactory,
)
from plummy.core.config import normalize_microsoft_tenant
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.identity import Permission
from plummy.domain.knowledge import DataSourceType
from plummy.domain.secrets import SecretKind
from plummy.domain.sources import OAUTH_SOURCE_TYPES, ConnectorSettings, ConnectorSettingsSource

logger = logging.getLogger(__name__)

MAX_CLIENT_ID_LENGTH: Final = 256
# Google: ``<number>-<hash>.apps.googleusercontent.com``; Entra ID: a GUID. Printable, no spaces or quotes.
_CLIENT_ID: Final = re.compile(r"[A-Za-z0-9._~:@+/=-]{1,256}")


def needs_tenant(source_type: DataSourceType) -> bool:
    return source_type is DataSourceType.MICROSOFT_365


class SourceProviderRegistry:
    """:class:`~plummy.application.sources.ports.SourceProviders` over the server configuration and the
    database."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        vault: SecretVault,
        factory: SourceProviderFactory,
        *,
        server: Mapping[DataSourceType, OAuthClientConfig],
        public_url_configured: bool,
    ) -> None:
        self._uow, self._vault, self._factory = uow, vault, factory
        self.server = dict(server)
        self.public_url_configured = public_url_configured

    def managed_by_server(self, source_type: DataSourceType) -> bool:
        return source_type in self.server

    async def client_config(self, source_type: DataSourceType) -> OAuthClientConfig | None:
        if source_type in self.server:
            return self.server[source_type]
        if source_type not in OAUTH_SOURCE_TYPES:
            return None
        async with self._uow() as uow:
            row = await uow.connector_settings.get(source_type)
            if row is None:
                return None
            secret = await self._vault.reveal(uow, row.client_secret_id)
        return OAuthClientConfig(
            source_type=source_type, client_id=row.client_id, client_secret=secret, tenant_id=row.tenant_id
        )

    async def oauth(self, source_type: DataSourceType) -> OAuthClient | None:
        config = await self.client_config(source_type)
        return self._factory.oauth_client(config) if config is not None else None

    async def connector(self, source_type: DataSourceType) -> DataSourceConnector | None:
        if not self.public_url_configured:
            return None
        config = await self.client_config(source_type)
        return self._factory.connector(config) if config is not None else None

    async def configured(self, source_type: DataSourceType) -> bool:
        if not self.public_url_configured:
            return False
        if source_type in self.server:
            return True
        if source_type not in OAUTH_SOURCE_TYPES:
            return False
        async with self._uow() as uow:
            return await uow.connector_settings.get(source_type) is not None


# --- the settings page (ADR-034 §2) --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConnectorSettingsView:
    """Never the client secret: only whether one is stored."""

    source_type: DataSourceType
    source: ConnectorSettingsSource | None  # ``None``: not configured
    client_id: str | None
    tenant_id: str | None
    client_secret_configured: bool
    redirect_uri: str | None
    updated_at: datetime | None

    @property
    def configured(self) -> bool:
        return self.source is not None and self.redirect_uri is not None


@dataclass(frozen=True, slots=True)
class ConnectorSettingsInput:
    """``client_secret`` ``None`` or empty: keep the stored one (only while the client and tenant stay)."""

    client_id: str
    tenant_id: str | None = None
    client_secret: str | None = None


def _source_type(value: DataSourceType) -> DataSourceType:
    if value not in OAUTH_SOURCE_TYPES:
        raise NotFoundError()
    return value


def validate_connector_input(
    source_type: DataSourceType, raw: ConnectorSettingsInput
) -> ConnectorSettingsInput:
    client_id = raw.client_id.strip()
    if not _CLIENT_ID.fullmatch(client_id):
        raise InvalidInputError(
            "client_id",
            "invalid_client_id",
            "The client ID must be 1-256 characters: letters, digits and . _ ~ : @ + / = -",
        )
    tenant_id: str | None = None
    if needs_tenant(source_type):
        if raw.tenant_id is None or not raw.tenant_id.strip():
            raise InvalidInputError("tenant_id", "tenant_required", "Enter the directory (tenant) ID.")
        try:
            tenant_id = normalize_microsoft_tenant(raw.tenant_id)
        except ValueError as exc:
            raise InvalidInputError("tenant_id", "invalid_tenant", str(exc)) from None
    elif raw.tenant_id:
        raise InvalidInputError("tenant_id", "tenant_not_allowed", "This connector has no tenant.")
    secret = raw.client_secret if raw.client_secret else None
    if secret is not None:
        validate_secret("client_secret", secret)
    return ConnectorSettingsInput(client_id=client_id, tenant_id=tenant_id, client_secret=secret)


class ConnectorSettingsService:
    """The page's view of the connectors; shared by the use cases below."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        registry: SourceProviderRegistry,
        redirect_uri: str | None,
        code_redirect_uris: Mapping[DataSourceType, str] | None = None,
    ) -> None:
        self._uow, self.registry, self._redirect_uri = uow, registry, redirect_uri
        self._code_redirect_uris = dict(code_redirect_uris or {})

    def redirect_uri_of(self, source_type: DataSourceType) -> str | None:
        """What the provider's app shows as its redirect URI: our callback, or the provider's own code
        page (Yandex apps for API access, ADR-040 §1a). ``None`` without ``PUBLIC_URL``, as the connector
        then is."""
        if self._redirect_uri is None:
            return None
        return self._code_redirect_uris.get(source_type, self._redirect_uri)

    async def view(self, source_type: DataSourceType) -> ConnectorSettingsView:
        server = self.registry.server.get(source_type)
        if server is not None:
            return ConnectorSettingsView(
                source_type=source_type,
                source=ConnectorSettingsSource.SERVER,
                client_id=server.client_id,
                tenant_id=server.tenant_id,
                client_secret_configured=True,
                redirect_uri=self.redirect_uri_of(source_type),
                updated_at=None,
            )
        async with self._uow() as uow:
            row = await uow.connector_settings.get(source_type)
        if row is None:
            return ConnectorSettingsView(
                source_type, None, None, None, False, self.redirect_uri_of(source_type), None
            )
        return ConnectorSettingsView(
            source_type=source_type,
            source=ConnectorSettingsSource.DATABASE,
            client_id=row.client_id,
            tenant_id=row.tenant_id,
            client_secret_configured=True,
            redirect_uri=self.redirect_uri_of(source_type),
            updated_at=row.updated_at,
        )

    async def views(self) -> list[ConnectorSettingsView]:
        return [await self.view(source_type) for source_type in OAUTH_SOURCE_TYPES]


class ListConnectorSettings:
    def __init__(self, service: ConnectorSettingsService) -> None:
        self._service = service

    async def execute(self, context: SecurityContext) -> list[ConnectorSettingsView]:
        context.require(Permission.SYSTEM_CONNECTORS_MANAGE)
        return await self._service.views()


@dataclass(frozen=True, slots=True)
class UpdateConnectorSettingsCommand:
    source_type: DataSourceType
    settings: ConnectorSettingsInput
    current_password: str
    client: ClientInfo


async def _revoke_connections(uow: UnitOfWork, source_type: DataSourceType, now: datetime) -> int:
    return await uow.source_credentials.revoke_for_type(source_type, at=now)


class UpdateConnectorSettings:
    """Needs ``system.connectors.manage`` and the administrator's current password (login throttling)."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        vault: SecretVault,
        hasher: PasswordHasher,
        throttle: AttemptThrottle,
        service: ConnectorSettingsService,
    ) -> None:
        self._uow, self._clock, self._vault = uow, clock, vault
        self._hasher, self._throttle, self._service = hasher, throttle, service

    async def execute(
        self, context: SecurityContext, command: UpdateConnectorSettingsCommand
    ) -> ConnectorSettingsView:
        context.require(Permission.SYSTEM_CONNECTORS_MANAGE)
        source_type = _source_type(command.source_type)
        if self._service.registry.managed_by_server(source_type):
            raise ConnectorManagedByServerError()
        data = validate_connector_input(source_type, command.settings)
        await reauthenticate(
            self._uow,
            self._hasher,
            self._throttle,
            context,
            command.client,
            command.current_password,
            AuditAction.CONNECTORS_SETTINGS_UPDATED,
        )
        now = self._clock.now()
        async with self._uow() as uow:
            current = await uow.connector_settings.get_for_update(source_type)
            client_changed = current is None or (current.client_id, current.tenant_id) != (
                data.client_id,
                data.tenant_id,
            )
            if data.client_secret is not None:
                value = validate_secret("client_secret", data.client_secret)
                if current is None:
                    secret_id = (await self._vault.store(uow, SecretKind.OAUTH_CLIENT_SECRET, value)).id
                else:
                    secret_id = current.client_secret_id
                    await self._vault.replace(uow, secret_id, value)
            elif current is not None and not client_changed:
                secret_id = current.client_secret_id
            else:
                raise InvalidInputError(
                    "client_secret",
                    "client_secret_required",
                    "Enter the client secret: it is needed for a new client.",
                )
            await uow.connector_settings.save(
                ConnectorSettings(
                    source_type=source_type,
                    client_id=data.client_id,
                    tenant_id=data.tenant_id,
                    client_secret_id=secret_id,
                    updated_at=now,
                    updated_by=context.user_id,
                )
            )
            revoked = (
                await _revoke_connections(uow, source_type, now)
                if current is not None and client_changed
                else 0
            )
            await uow.audit.record(
                AuditEntry(
                    action=AuditAction.CONNECTORS_SETTINGS_UPDATED,
                    outcome=AuditOutcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=context.user_id,
                    target_type="connector",
                    ip_address=command.client.ip_address,
                    user_agent=command.client.user_agent,
                    details={
                        "source_type": source_type.value,
                        "client_changed": client_changed,
                        "secret_changed": data.client_secret is not None,
                        "connections_revoked": revoked,
                    },
                )
            )
            await uow.commit()
        if revoked:
            logger.info(
                "connector client replaced, connections revoked",
                extra={"source_type": source_type.value, "sources": revoked},
            )
        return await self._service.view(source_type)


@dataclass(frozen=True, slots=True)
class DeleteConnectorSettingsCommand:
    source_type: DataSourceType
    current_password: str
    client: ClientInfo


class DeleteConnectorSettings:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        hasher: PasswordHasher,
        throttle: AttemptThrottle,
        service: ConnectorSettingsService,
    ) -> None:
        self._uow, self._clock = uow, clock
        self._hasher, self._throttle, self._service = hasher, throttle, service

    async def execute(
        self, context: SecurityContext, command: DeleteConnectorSettingsCommand
    ) -> ConnectorSettingsView:
        context.require(Permission.SYSTEM_CONNECTORS_MANAGE)
        source_type = _source_type(command.source_type)
        if self._service.registry.managed_by_server(source_type):
            raise ConnectorManagedByServerError()
        await reauthenticate(
            self._uow,
            self._hasher,
            self._throttle,
            context,
            command.client,
            command.current_password,
            AuditAction.CONNECTORS_SETTINGS_DELETED,
        )
        now = self._clock.now()
        async with self._uow() as uow:
            current = await uow.connector_settings.get_for_update(source_type)
            if current is None:
                raise NotFoundError()
            await uow.connector_settings.delete(source_type)
            await uow.secrets.delete(current.client_secret_id)
            revoked = await _revoke_connections(uow, source_type, now)
            await uow.audit.record(
                AuditEntry(
                    action=AuditAction.CONNECTORS_SETTINGS_DELETED,
                    outcome=AuditOutcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=context.user_id,
                    target_type="connector",
                    ip_address=command.client.ip_address,
                    user_agent=command.client.user_agent,
                    details={"source_type": source_type.value, "connections_revoked": revoked},
                )
            )
            await uow.commit()
        return await self._service.view(source_type)


__all__ = [
    "ConnectorSettingsInput",
    "ConnectorSettingsService",
    "ConnectorSettingsView",
    "DeleteConnectorSettings",
    "DeleteConnectorSettingsCommand",
    "ListConnectorSettings",
    "SourceProviderRegistry",
    "UpdateConnectorSettings",
    "UpdateConnectorSettingsCommand",
    "needs_tenant",
    "validate_connector_input",
]
