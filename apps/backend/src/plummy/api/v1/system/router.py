"""``/api/v1/system`` (API_CONTRACTS.md §2.17): Instance Settings, read-only and without secrets (ADR-006)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import require_permission
from plummy.application.security import SecurityContext
from plummy.application.system.use_cases import InstanceSettingsView
from plummy.domain.identity import Permission

router = APIRouter(prefix="/system", tags=["system"])

Reader = Annotated[SecurityContext, Depends(require_permission(Permission.SYSTEM_SETTINGS_READ))]


class SessionSettings(BaseModel):
    idle_ttl_seconds: int
    absolute_ttl_seconds: int
    cookie_secure: bool


class SecretsSettings(BaseModel):
    configured: bool
    primary_key_id: str | None
    keys: int


class AllowlistEntry(BaseModel):
    name: str
    url: str
    purposes: list[str]
    provider_types: list[str] | None
    allowed_cidrs: list[str]


class NetworkSettings(BaseModel):
    allowlist: list[AllowlistEntry]


class ConnectorSettings(BaseModel):
    configured: bool  # the OAuth client is in Instance Settings (never its values)
    redirect_uri: str | None


class ConnectorsSettings(BaseModel):
    google_drive: ConnectorSettings
    microsoft_365: ConnectorSettings
    yandex_disk: ConnectorSettings


class ClientSecretState(BaseModel):
    configured: bool


class OidcSettings(BaseModel):
    enabled: bool
    issuer: str | None
    display_name: str
    provisioning: str
    allowed_email_domains: list[str]
    redirect_uri: str | None  # what to register at the identity provider
    client_secret: ClientSecretState


class AuthSettings(BaseModel):
    password_login_enabled: bool
    oidc: OidcSettings


class SmtpAuthState(BaseModel):
    configured: bool


class SmtpSettings(BaseModel):
    """The mail relay of password reset links (ADR-027 §3): no password or user name."""

    configured: bool = Field(description="SMTP_HOST, SMTP_FROM and PUBLIC_URL are set: reset mail is on.")
    host: str | None
    port: int | None
    security: str | None = Field(description="`starttls` or `tls`.")
    sender: str | None = Field(description="SMTP_FROM.")
    auth: SmtpAuthState


class InstanceSettingsResponse(BaseModel):
    app_env: str
    public_url: str | None
    setup_mode: str
    session: SessionSettings
    api_docs_enabled: bool
    secrets: SecretsSettings
    network: NetworkSettings
    connectors: ConnectorsSettings
    auth: AuthSettings
    smtp: SmtpSettings


@router.get("/settings", response_model=InstanceSettingsResponse)
async def get_instance_settings(context: Reader, resources: ResourcesDep) -> InstanceSettingsResponse:
    view = await resources.admin.instance_settings.execute(context)
    return InstanceSettingsResponse(
        app_env=view.app_env,
        public_url=view.public_url,
        setup_mode=view.setup_mode,
        session=SessionSettings(
            idle_ttl_seconds=int(view.session_idle_ttl.total_seconds()),
            absolute_ttl_seconds=int(view.session_absolute_ttl.total_seconds()),
            cookie_secure=view.session_cookie_secure,
        ),
        api_docs_enabled=view.api_docs_enabled,
        secrets=SecretsSettings(
            configured=view.secrets.configured,
            primary_key_id=view.secrets.primary_key_id,
            keys=view.secrets.keys,
        ),
        network=NetworkSettings(
            allowlist=[
                AllowlistEntry(
                    name=entry.name,
                    url=entry.url,
                    purposes=list(entry.purposes),
                    provider_types=list(entry.provider_types) if entry.provider_types is not None else None,
                    allowed_cidrs=list(entry.allowed_cidrs),
                )
                for entry in view.network_allowlist
            ]
        ),
        connectors=ConnectorsSettings(
            google_drive=ConnectorSettings(
                configured=view.google_drive_configured, redirect_uri=view.oauth_redirect_uri
            ),
            microsoft_365=ConnectorSettings(
                configured=view.microsoft_365_configured, redirect_uri=view.oauth_redirect_uri
            ),
            yandex_disk=ConnectorSettings(
                configured=view.yandex_disk_configured, redirect_uri=view.yandex_disk_redirect_uri
            ),
        ),
        auth=_auth(view),
        smtp=SmtpSettings(
            configured=view.smtp.configured,
            host=view.smtp.host,
            port=view.smtp.port,
            security=view.smtp.security,
            sender=view.smtp.sender,
            auth=SmtpAuthState(configured=view.smtp.auth_configured),
        ),
    )


def _auth(view: InstanceSettingsView) -> AuthSettings:
    oidc = view.oidc
    return AuthSettings(
        password_login_enabled=view.password_login_enabled,
        oidc=OidcSettings(
            enabled=oidc.enabled,
            issuer=oidc.issuer,
            display_name=oidc.display_name,
            provisioning=oidc.provisioning,
            allowed_email_domains=list(oidc.allowed_email_domains),
            redirect_uri=oidc.redirect_uri,
            client_secret=ClientSecretState(configured=oidc.client_secret_configured),
        ),
    )


class LatestReleaseResponse(BaseModel):
    version: str
    published_at: datetime | None
    release_url: str = Field(description="The release page on GitHub, built from the version.")


class UpdateStatusResponse(BaseModel):
    """ADR-041 §7: the installed version and, with UPDATE_CHECK_ENABLED, the newest release."""

    current_version: str
    check_enabled: bool = Field(description="UPDATE_CHECK_ENABLED: without it nothing is requested.")
    checked_at: datetime | None = Field(description="The last check; null before the first one.")
    latest: LatestReleaseResponse | None
    update_available: bool
    major_upgrade: bool = Field(description="The newest release is a new major version (read its notes).")
    last_error: str | None = Field(
        description="`egress_denied`, `unavailable`, `rate_limited` or `invalid_response` of the last check."
    )


@router.get("/updates", response_model=UpdateStatusResponse)
async def get_update_status(context: Reader, resources: ResourcesDep) -> UpdateStatusResponse:
    view = await resources.admin.update_status.execute(context)
    latest = None
    if view.latest is not None and view.release_url is not None:
        latest = LatestReleaseResponse(
            version=view.latest.version, published_at=view.latest.published_at, release_url=view.release_url
        )
    return UpdateStatusResponse(
        current_version=view.current_version,
        check_enabled=view.check_enabled,
        checked_at=view.checked_at,
        latest=latest,
        update_available=view.update_available,
        major_upgrade=view.major_upgrade,
        last_error=view.last_error.value if view.last_error is not None else None,
    )
