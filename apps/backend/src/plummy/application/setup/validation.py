"""Input rules shared by web setup and the server CLI."""

from __future__ import annotations

from dataclasses import dataclass

from plummy.application.errors import InvalidInputError
from plummy.domain.identity import (
    InvalidDisplayNameError,
    InvalidEmailError,
    InvalidLocaleError,
    PasswordPolicyError,
    check_password_policy,
    normalize_display_name,
    normalize_email,
    normalize_locale,
)


@dataclass(frozen=True, slots=True)
class AdministratorInput:
    email: str
    display_name: str
    password: str
    locale: str | None = None  # the language picked in the wizard (ADR-029 §3); None: not chosen


def validate_email(value: str, *, field: str) -> str:
    try:
        return normalize_email(value)
    except InvalidEmailError as exc:
        raise InvalidInputError(field, "invalid_email", str(exc)) from None


def validate_locale(value: str | None, *, field: str) -> str | None:
    if value is None:
        return None
    try:
        return normalize_locale(value)
    except InvalidLocaleError as exc:
        raise InvalidInputError(field, "invalid_locale", str(exc)) from None


def validate_password(password: str, *, email: str, field: str) -> None:
    try:
        check_password_policy(password, email=email)
    except PasswordPolicyError as exc:
        raise InvalidInputError(field, exc.code, exc.message) from None


def validate_administrator(raw: AdministratorInput, *, field_prefix: str = "") -> AdministratorInput:
    email = validate_email(raw.email, field=f"{field_prefix}email")
    try:
        display_name = normalize_display_name(raw.display_name)
    except InvalidDisplayNameError as exc:
        raise InvalidInputError(f"{field_prefix}display_name", "invalid_display_name", str(exc)) from None
    validate_password(raw.password, email=email, field=f"{field_prefix}password")
    locale = validate_locale(raw.locale, field=f"{field_prefix}locale")
    return AdministratorInput(email=email, display_name=display_name, password=raw.password, locale=locale)
