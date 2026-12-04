"""DTOs for ``/api/v1/setup`` (API_CONTRACTS.md §2.0). Requests reject unknown fields."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from plummy.api.v1.auth.schemas import (
    MAX_EMAIL_INPUT_LENGTH,
    MAX_LOCALE_INPUT_LENGTH,
    MAX_PASSWORD_INPUT_LENGTH,
)
from plummy.api.v1.mail.schemas import MailSettingsRequest, MailSettingsResponse
from plummy.application.setup.wizard import WizardState


class SetupStatusResponse(BaseModel):
    status: Literal["uninitialized", "initialized"]
    web_setup_enabled: bool


class AdministratorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=1, max_length=MAX_EMAIL_INPUT_LENGTH)
    display_name: str = Field(min_length=1, max_length=400)
    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_INPUT_LENGTH)
    locale: str | None = Field(
        default=None,
        max_length=MAX_LOCALE_INPUT_LENGTH,
        description="Interface and mail language of the administrator (ADR-029), e.g. `en` or `ru`.",
    )


class InitializeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bootstrap_token: SecretStr = Field(min_length=1, max_length=256)
    admin: AdministratorRequest


# --- the setup wizard (ADR-028 §3): the bootstrap token in the body of every step ----------------------


class WizardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bootstrap_token: SecretStr = Field(min_length=1, max_length=256)


class OrganizationRequest(WizardRequest):
    name: str = Field(min_length=1, max_length=400)


class WizardMailRequest(WizardRequest, MailSettingsRequest):
    pass


class WizardMailTestRequest(WizardRequest):
    send_to: str = Field(min_length=1, max_length=MAX_EMAIL_INPUT_LENGTH)
    locale: str | None = Field(
        default=None,
        max_length=MAX_LOCALE_INPUT_LENGTH,
        description="Language of the test message (ADR-029); English when absent.",
    )


class WizardAdministratorRequest(WizardRequest, AdministratorRequest):
    pass


class CompleteRequest(WizardRequest):
    code: str = Field(min_length=1, max_length=32)


class PendingAdministrator(BaseModel):
    email: str
    display_name: str | None
    locale: str | None


class CodeState(BaseModel):
    """``delivery``: ``pending`` while ``worker-mail`` sends it, then ``sent`` or ``failed``."""

    delivery: Literal["pending", "sent", "failed"] | None
    expires_at: datetime | None
    attempts_left: int
    resend_available_at: datetime | None


class WizardStateResponse(BaseModel):
    """Where the wizard is. ``step`` is the first step not done yet; earlier steps may be revisited."""

    step: Literal["organization", "mail", "administrator", "verification"]
    organization_name: str | None
    public_url: str | None
    secrets_configured: bool
    mail: MailSettingsResponse
    mail_verified: bool
    administrator: PendingAdministrator | None
    code: CodeState

    @classmethod
    def from_state(cls, state: WizardState) -> WizardStateResponse:
        return cls(
            step=state.step.value,
            organization_name=state.organization_name,
            public_url=state.public_url,
            secrets_configured=state.secrets_configured,
            mail=MailSettingsResponse.from_view(state.mail),
            mail_verified=state.mail_verified,
            administrator=(
                PendingAdministrator(
                    email=state.administrator_email,
                    display_name=state.administrator_display_name,
                    locale=state.administrator_locale,
                )
                if state.administrator_email is not None
                else None
            ),
            code=CodeState(
                delivery=state.code_delivery.value if state.code_delivery is not None else None,
                expires_at=state.code_expires_at,
                attempts_left=state.code_attempts_left,
                resend_available_at=state.resend_available_at,
            ),
        )
