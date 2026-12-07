"""Fixed plain-text messages (ADR-027 §4, ADR-028 §4) in the recipient's language (ADR-029 §6).

Nothing from user input goes into a header except the recipient address (``EmailMessage`` refuses CR/LF in
headers anyway). The organization name, typed by the administrator in the setup wizard, appears only in the
body and is never read as a template. No HTML, no tracking, no external images.

The texts of a language are the module ``locales/<tag>.py`` (``zh-Hant`` → ``zh_hant``); every language of
:data:`MAIL_LOCALES` has every message, and a language without texts gets English (:func:`mail_locale`).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from importlib import import_module
from typing import Final

from plummy.application.mail.texts import MailTexts, plural
from plummy.application.ports import OutgoingMail

PRODUCT: Final = "PlummyKnowledge"
DEFAULT_MAIL_LOCALE: Final = "en"

MAIL_LOCALES: Final = (
    "ar",
    "de",
    "en",
    "es",
    "fr",
    "id",
    "it",
    "ja",
    "ko",
    "nl",
    "pl",
    "pt-BR",
    "ru",
    "tr",
    "uk",
    "zh-Hans",
    "zh-Hant",
)

_TEXTS: Final[Mapping[str, MailTexts]] = {
    tag: import_module(f"plummy.application.mail.locales.{tag.lower().replace('-', '_')}").TEXTS
    for tag in MAIL_LOCALES
}
_BY_LOWER: Final = {tag.lower(): tag for tag in MAIL_LOCALES}
# Chinese without a script subtag: these regions write Traditional characters, the others Simplified.
_TRADITIONAL_CHINESE_REGIONS: Final = frozenset({"tw", "hk", "mo"})


def _match(preference: str) -> str | None:
    wanted = preference.lower()
    if wanted in _BY_LOWER:
        return _BY_LOWER[wanted]
    language, _, rest = wanted.partition("-")
    if language == "zh":
        subtags = set(rest.split("-"))
        traditional = "hant" in subtags or bool(subtags & _TRADITIONAL_CHINESE_REGIONS)
        return "zh-Hant" if traditional else "zh-Hans"
    if language in _BY_LOWER:
        return _BY_LOWER[language]
    return next((tag for tag in MAIL_LOCALES if tag.lower().split("-", 1)[0] == language), None)


def mail_locale(*preferences: str | None) -> str:
    """The first preference with texts: the exact tag (any case), then its language (``ru-RU`` → ``ru``),
    then another tag of the language (``pt`` → ``pt-BR``; Chinese by script or region).

    English when none has texts."""
    for preference in preferences:
        if preference:
            matched = _match(preference)
            if matched is not None:
                return matched
    return DEFAULT_MAIL_LOCALE


def _texts(locale: str | None) -> tuple[str, MailTexts]:
    tag = mail_locale(locale)
    return tag, _TEXTS[tag]


def _greeting(organization: str | None) -> str:
    return f"{PRODUCT} — {organization}" if organization else PRODUCT


def _minutes(ttl: timedelta) -> int:
    return int(ttl.total_seconds() // 60)


def relay_check_message(*, to: str, organization: str | None, locale: str | None = None) -> OutgoingMail:
    _, texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.relay_check_subject,
        text=texts.relay_check_body.format(greeting=_greeting(organization)),
    )


def setup_code_message(
    *, to: str, code: str, ttl: timedelta, organization: str | None, locale: str | None = None
) -> OutgoingMail:
    tag, texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.setup_code_subject,
        text=texts.setup_code_body.format(
            greeting=_greeting(organization), code=code, minutes=plural(texts.minutes, tag, _minutes(ttl))
        ),
    )


def invitation_message(
    *,
    to: str,
    link: str,
    expires_at: datetime,
    public_url: str,
    organization: str | None,
    locale: str | None = None,
) -> OutgoingMail:
    _, texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.invitation_subject,
        text=texts.invitation_body.format(
            greeting=_greeting(organization),
            public_url=public_url.rstrip("/"),
            expires=f"{expires_at:%Y-%m-%d %H:%M}",
            link=link,
        ),
    )


def email_changed_message(
    *, to: str, public_url: str, organization: str | None, locale: str | None = None
) -> OutgoingMail:
    """To the address that is no longer the account's: no link, nothing to click."""
    _, texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.email_changed_subject,
        text=texts.email_changed_body.format(
            greeting=_greeting(organization), public_url=public_url.rstrip("/")
        ),
    )


def password_reset_message(
    *, to: str, link: str, public_url: str, ttl: timedelta, locale: str | None = None
) -> OutgoingMail:
    tag, texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.reset_subject,
        text=texts.reset_body.format(
            public_url=public_url.rstrip("/"), link=link, minutes=plural(texts.minutes, tag, _minutes(ttl))
        ),
    )


def usage_limit_message(
    *,
    to: str,
    scope: str,
    percent: int,
    spent: str,
    amount: str,
    currency: str,
    month: str,
    hard: bool,
    reached: bool,
    public_url: str,
    organization: str | None,
    locale: str | None = None,
) -> OutgoingMail:
    """Numbers and a link only: no names of providers, assistants or users."""
    _, texts = _texts(locale)
    subject = (
        texts.limit_reached_subject if reached else texts.limit_threshold_subject.format(percent=percent)
    )
    return OutgoingMail(
        to=to,
        subject=subject,
        text=texts.limit_body.format(
            greeting=_greeting(organization),
            scope=texts.limit_scopes.get(scope, scope),
            percent=percent,
            month=month[:7],
            spent=spent,
            amount=amount,
            currency=currency,
            hard_note=texts.limit_hard_note if hard and reached else "",
            link=f"{public_url.rstrip('/')}/admin/usage",
        ),
    )


def billing_failed_message(
    *,
    to: str,
    failures: int,
    error_code: str,
    public_url: str,
    organization: str | None,
    locale: str | None = None,
) -> OutgoingMail:
    _, texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.billing_failed_subject,
        text=texts.billing_failed_body.format(
            greeting=_greeting(organization),
            failures=failures,
            error_code=error_code,
            link=f"{public_url.rstrip('/')}/admin/providers",
        ),
    )
