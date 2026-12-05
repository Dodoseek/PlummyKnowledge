"""Outgoing mail (ADR-027, ADR-028): message templates and the relay settings kept in the database."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class MailTemplate(StrEnum):
    """Every message the instance sends has one of these names (ADR-028 §4)."""

    PASSWORD_RESET = "password_reset"  # noqa: S105 - a template name
    SETUP_CODE = "setup_code"
    INVITATION = "invitation"
    EMAIL_CHANGED = "email_changed"
    USAGE_NOTICE = "usage_notice"  # a spending limit threshold or failing billing sync (ADR-031 §9)


class MailSecurity(StrEnum):
    """How the connection to the relay is encrypted. There is no unencrypted option (ADR-027 §1)."""

    STARTTLS = "starttls"
    TLS = "tls"  # implicit TLS ("SMTPS")


class MailSettingsSource(StrEnum):
    SERVER = "server"  # SMTP_* of the server configuration: read-only in the API
    DATABASE = "database"  # typed in the setup wizard or on the administration page


@dataclass(slots=True)
class MailSettings:
    """The singleton row ``mail_settings`` (ADR-028 §1). The relay password lives in ``secret_references``.

    ``provider`` is the preset the administrator picked (``gmail``, ``custom``…): a hint for the interface.
    ``verified_at`` is the last successful test message; every change clears it.
    """

    host: str
    port: int
    security: MailSecurity
    sender: str
    username: str | None
    password_secret_id: UUID | None
    provider: str | None
    verified_at: datetime | None
    updated_at: datetime
    updated_by: UUID | None
