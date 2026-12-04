"""Outgoing mail templates (ADR-028 §4): every message the instance sends has one of these names."""

from __future__ import annotations

from enum import StrEnum


class MailTemplate(StrEnum):
    PASSWORD_RESET = "password_reset"  # noqa: S105 - a template name
    SETUP_CODE = "setup_code"
    INVITATION = "invitation"
    EMAIL_CHANGED = "email_changed"
