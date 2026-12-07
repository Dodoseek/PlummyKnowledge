"""DTOs of the connector OAuth clients (API_CONTRACTS.md §2.19, ADR-034). Requests reject unknown fields; the
client secret is write-only."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from plummy.api.v1.auth.schemas import MAX_PASSWORD_INPUT_LENGTH
from plummy.application.sources.providers import ConnectorSettingsInput, ConnectorSettingsView

MAX_SECRET_INPUT_LENGTH = 8192

ConnectorType = Literal["google_drive", "microsoft_365", "yandex_disk"]


class ConnectorSettingsResponse(BaseModel):
    """``source``: ``server`` (environment, read-only here), ``database`` or ``null`` (not configured).
    Never the client secret: only whether one is stored."""

    type: ConnectorType
    source: Literal["server", "database"] | None
    configured: bool
    client_id: str | None
    tenant_id: str | None
    client_secret_configured: bool
    redirect_uri: str | None
    public_url_configured: bool
    updated_at: datetime | None

    @classmethod
    def from_view(cls, view: ConnectorSettingsView) -> ConnectorSettingsResponse:
        return cls(
            type=view.source_type.value,
            source=view.source.value if view.source is not None else None,
            configured=view.configured,
            client_id=view.client_id,
            tenant_id=view.tenant_id,
            client_secret_configured=view.client_secret_configured,
            redirect_uri=view.redirect_uri,
            public_url_configured=view.redirect_uri is not None,
            updated_at=view.updated_at,
        )


class ConnectorSettingsList(BaseModel):
    items: list[ConnectorSettingsResponse]


class UpdateConnectorSettingsRequest(BaseModel):
    """``client_secret`` omitted or empty: keep the stored one (refused for a new client or tenant)."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1, max_length=300)
    tenant_id: str | None = Field(default=None, max_length=300)
    client_secret: SecretStr | None = Field(default=None, max_length=MAX_SECRET_INPUT_LENGTH)
    current_password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_INPUT_LENGTH)

    def to_input(self) -> ConnectorSettingsInput:
        return ConnectorSettingsInput(
            client_id=self.client_id,
            tenant_id=self.tenant_id,
            client_secret=self.client_secret.get_secret_value() if self.client_secret is not None else None,
        )


class DeleteConnectorSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_INPUT_LENGTH)
