"""DTOs of the mail settings (API_CONTRACTS.md §2.18), shared by ``/mail`` and the setup wizard (ADR-028).
Requests reject unknown fields; the relay password is write-only."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from plummy.api.v1.auth.schemas import MAX_EMAIL_INPUT_LENGTH, MAX_PASSWORD_INPUT_LENGTH
from plummy.application.mail.settings import MailSettingsInput, MailSettingsView
from plummy.domain.mail import MailSecurity

MAX_HOST_INPUT_LENGTH = 300
MAX_SENDER_INPUT_LENGTH = 400
MAX_SECRET_INPUT_LENGTH = 8192


class MailSettingsRequest(BaseModel):
    """``password`` omitted or empty: keep the stored one (refused when the server or account changes)."""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=MAX_HOST_INPUT_LENGTH)
    port: int | None = Field(default=None, ge=1, le=65535)
    security: Literal["starttls", "tls"]
    sender: str = Field(min_length=1, max_length=MAX_SENDER_INPUT_LENGTH)
    username: str | None = Field(default=None, max_length=300)
    password: SecretStr | None = Field(default=None, max_length=MAX_SECRET_INPUT_LENGTH)
    provider: str | None = Field(default=None, max_length=64)

    def to_input(self) -> MailSettingsInput:
        return MailSettingsInput(
            host=self.host,
            port=self.port,
            security=MailSecurity(self.security),
            sender=self.sender,
            username=self.username,
            password=self.password.get_secret_value() if self.password is not None else None,
            provider=self.provider,
        )


class MailTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    send_to: str = Field(min_length=1, max_length=MAX_EMAIL_INPUT_LENGTH)


class MailSettingsResponse(BaseModel):
    """``source``: ``server`` (``SMTP_*``, read-only here), ``database`` or ``null`` (not configured).
    Never the password: only whether one is stored."""

    source: Literal["server", "database"] | None
    configured: bool
    public_url_configured: bool
    host: str | None
    port: int | None
    security: Literal["starttls", "tls"] | None
    sender: str | None
    username: str | None
    password_configured: bool
    provider: str | None
    verified_at: datetime | None

    @classmethod
    def from_view(cls, view: MailSettingsView) -> MailSettingsResponse:
        return cls(
            source=view.source.value if view.source is not None else None,
            configured=view.configured,
            public_url_configured=view.public_url_configured,
            host=view.host,
            port=view.port,
            security=view.security.value if view.security is not None else None,
            sender=view.sender,
            username=view.username,
            password_configured=view.password_configured,
            provider=view.provider,
            verified_at=view.verified_at,
        )


class UpdateMailSettingsRequest(MailSettingsRequest):
    """The administrator's own password, as for a password change (ADR-028 §2)."""

    current_password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_INPUT_LENGTH)
