"""Read-only Instance Settings (ADR-006): set by environment variables, never changed through the API."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta

from plummy.application.security import SecurityContext
from plummy.application.sources.ports import SourceProviders
from plummy.domain.identity import Permission
from plummy.domain.knowledge import DataSourceType


@dataclass(frozen=True, slots=True)
class SecretsSettingsView:
    """Key ring metadata only (ADR-016 §5): never key material."""

    configured: bool
    primary_key_id: str | None
    keys: int


@dataclass(frozen=True, slots=True)
class AllowlistEntryView:
    name: str
    url: str
    purposes: tuple[str, ...]
    provider_types: tuple[str, ...] | None
    allowed_cidrs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OidcSettingsView:
    """The identity provider of the sign-in (ADR-026 §7): never the client secret itself."""

    enabled: bool = False
    issuer: str | None = None
    display_name: str = "SSO"
    provisioning: str = "link_only"
    allowed_email_domains: tuple[str, ...] = ()
    redirect_uri: str | None = None
    client_secret_configured: bool = False


@dataclass(frozen=True, slots=True)
class SmtpSettingsView:
    """The mail relay (ADR-027 §3): never the password, nor the user name."""

    configured: bool = False
    host: str | None = None
    port: int | None = None
    security: str | None = None
    sender: str | None = None
    auth_configured: bool = False


@dataclass(frozen=True, slots=True)
class InstanceSettingsView:
    """Only non-secret values; secrets and connection strings are never part of this view."""

    app_env: str
    public_url: str | None
    setup_mode: str
    session_idle_ttl: timedelta
    session_absolute_ttl: timedelta
    session_cookie_secure: bool
    api_docs_enabled: bool
    secrets: SecretsSettingsView
    network_allowlist: tuple[AllowlistEntryView, ...]
    google_drive_configured: bool = False
    microsoft_365_configured: bool = False
    yandex_disk_configured: bool = False  # the settings page only (ADR-040)
    oauth_redirect_uri: str | None = None  # what to register as the redirect URI at the provider
    yandex_disk_redirect_uri: str | None = None  # fixed by Yandex: the page with the code (ADR-040 §1a)
    password_login_enabled: bool = True
    oidc: OidcSettingsView = OidcSettingsView()
    smtp: SmtpSettingsView = SmtpSettingsView()


class GetInstanceSettings:
    def __init__(self, view: InstanceSettingsView, providers: SourceProviders | None = None) -> None:
        self._view, self._providers = view, providers

    async def execute(self, context: SecurityContext) -> InstanceSettingsView:
        context.require(Permission.SYSTEM_SETTINGS_READ)
        if self._providers is None:
            return self._view
        # The connectors may be configured on the settings page since the start (ADR-034).
        return replace(
            self._view,
            google_drive_configured=await self._providers.configured(DataSourceType.GOOGLE_DRIVE),
            microsoft_365_configured=await self._providers.configured(DataSourceType.MICROSOFT_365),
            yandex_disk_configured=await self._providers.configured(DataSourceType.YANDEX_DISK),
        )
