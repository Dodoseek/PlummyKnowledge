# Russian texts are Cyrillic on purpose; the "ambiguous character" check is for code, not for them.
# ruff: noqa: RUF001
"""Fixed plain-text messages (ADR-027 §4, ADR-028 §4) in the recipient's language (ADR-029 §6).

Nothing from user input goes into a header except the recipient address (``EmailMessage`` refuses CR/LF in
headers anyway). The organization name, typed by the administrator in the setup wizard, appears only in the
body and is never read as a template. No HTML, no tracking, no external images.

Every message exists in every language of :data:`MAIL_LOCALES`; a language without texts gets English
(:func:`mail_locale`). Adding a language means adding its texts here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from plummy.application.ports import OutgoingMail

PRODUCT: Final = "PlummyKnowledge"
DEFAULT_MAIL_LOCALE: Final = "en"


@dataclass(frozen=True, slots=True)
class _Texts:
    relay_check_subject: str
    relay_check_body: str
    setup_code_subject: str
    setup_code_body: str
    invitation_subject: str
    invitation_body: str
    email_changed_subject: str
    email_changed_body: str
    reset_subject: str
    reset_body: str
    minutes: Callable[[int], str]
    limit_threshold_subject: str
    limit_reached_subject: str
    limit_body: str
    limit_hard_note: str
    limit_scopes: Mapping[str, str]
    billing_failed_subject: str
    billing_failed_body: str


def _en_minutes(count: int) -> str:
    return f"{count} minute" if count == 1 else f"{count} minutes"


def _ru_minutes(count: int) -> str:
    tens, ones = count % 100, count % 10
    if ones == 1 and tens != 11:
        word = "минуту"
    elif 2 <= ones <= 4 and not 12 <= tens <= 14:
        word = "минуты"
    else:
        word = "минут"
    return f"{count} {word}"


_TEXTS: Final[Mapping[str, _Texts]] = {
    "en": _Texts(
        relay_check_subject=f"{PRODUCT} test message",
        relay_check_body=(
            "{greeting}\n\nThis test message was sent from the mail settings. Outgoing mail works.\n"
        ),
        setup_code_subject=f"Your {PRODUCT} confirmation code",
        setup_code_body=(
            "{greeting}\n"
            "\n"
            "Enter this code in the setup wizard to confirm the administrator's email address:\n"
            "\n"
            "    {code}\n"
            "\n"
            f"The code expires in {{minutes}}. If you are not setting up {PRODUCT}, ignore this message.\n"
        ),
        invitation_subject=f"You are invited to {PRODUCT}",
        invitation_body=(
            "{greeting}\n"
            "\n"
            "An administrator created an account for you at {public_url}.\n"
            "\n"
            "Open this link to choose your password. It works once and expires on {expires} UTC:\n"
            "\n"
            "{link}\n"
            "\n"
            "If you did not expect this invitation, ignore this message.\n"
        ),
        email_changed_subject=f"Your {PRODUCT} sign-in address was changed",
        email_changed_body=(
            "{greeting}\n"
            "\n"
            "An administrator changed the sign-in email of your account at {public_url}: this address is no "
            "longer used for it.\n"
            "\n"
            "If you did not ask for this, contact your administrator.\n"
        ),
        reset_subject=f"Reset your {PRODUCT} password",
        reset_body=(
            f"Someone asked to reset the password of your {PRODUCT} account at {{public_url}}.\n"
            "\n"
            "Open this link to choose a new password. It works once and expires in {minutes}:\n"
            "\n"
            "{link}\n"
            "\n"
            "If you did not ask for this, ignore this message: your password stays the same.\n"
        ),
        minutes=_en_minutes,
        limit_threshold_subject=f"{PRODUCT}: {{percent}}% of a spending limit used",
        limit_reached_subject=f"{PRODUCT}: a spending limit is reached",
        limit_body=(
            "{greeting}\n"
            "\n"
            "The monthly spending limit of {scope} is {percent}% used in {month}: about {spent} of {amount} "
            "{currency}, by the estimated cost.\n"
            "{hard_note}"
            "\n"
            "Usage and limits: {link}\n"
        ),
        limit_hard_note=(
            "\nThis limit is hard: new AI requests it covers are refused until the next month or until an "
            "administrator raises or removes the limit.\n"
        ),
        limit_scopes={
            "instance": "the installation",
            "provider": "an AI provider",
            "assistant": "an assistant",
            "user": "a user",
        },
        billing_failed_subject=f"{PRODUCT}: billing data of a provider is not updating",
        billing_failed_body=(
            "{greeting}\n"
            "\n"
            "Reading the billed costs of an AI provider failed {failures} times in a row "
            "(error: {error_code}). The statistics show estimated costs for it meanwhile.\n"
            "\n"
            "Check the billing key of the provider: {link}\n"
        ),
    ),
    "ru": _Texts(
        relay_check_subject=f"Тестовое письмо {PRODUCT}",
        relay_check_body=(
            "{greeting}\n\nЭто тестовое письмо отправлено из настроек почты. Исходящая почта работает.\n"
        ),
        setup_code_subject=f"Код подтверждения {PRODUCT}",
        setup_code_body=(
            "{greeting}\n"
            "\n"
            "Введите этот код в мастере установки, чтобы подтвердить адрес администратора:\n"
            "\n"
            "    {code}\n"
            "\n"
            f"Код действует {{minutes}}. Если вы не устанавливаете {PRODUCT}, просто проигнорируйте письмо.\n"
        ),
        invitation_subject=f"Приглашение в {PRODUCT}",
        invitation_body=(
            "{greeting}\n"
            "\n"
            "Администратор создал для вас учётную запись на {public_url}.\n"
            "\n"
            "Откройте ссылку, чтобы задать пароль. Она работает один раз и действует до {expires} UTC:\n"
            "\n"
            "{link}\n"
            "\n"
            "Если вы не ждали приглашения, просто проигнорируйте письмо.\n"
        ),
        email_changed_subject=f"Адрес входа в {PRODUCT} изменён",
        email_changed_body=(
            "{greeting}\n"
            "\n"
            "Администратор изменил email для входа в вашу учётную запись на {public_url}: этот адрес для неё "
            "больше не используется.\n"
            "\n"
            "Если вы об этом не просили, обратитесь к администратору.\n"
        ),
        reset_subject=f"Сброс пароля {PRODUCT}",
        reset_body=(
            f"Кто-то запросил сброс пароля вашей учётной записи {PRODUCT} на {{public_url}}.\n"
            "\n"
            "Откройте ссылку, чтобы задать новый пароль. Она работает один раз и действует {minutes}:\n"
            "\n"
            "{link}\n"
            "\n"
            "Если вы этого не запрашивали, проигнорируйте письмо: пароль останется прежним.\n"
        ),
        minutes=_ru_minutes,
        limit_threshold_subject=f"{PRODUCT}: израсходовано {{percent}}% лимита",
        limit_reached_subject=f"{PRODUCT}: лимит расходов исчерпан",
        limit_body=(
            "{greeting}\n"
            "\n"
            "Месячный лимит расходов ({scope}) за {month} израсходован на {percent}%: "
            "около {spent} из {amount} {currency} по оценке стоимости.\n"
            "{hard_note}"
            "\n"
            "Использование и лимиты: {link}\n"
        ),
        limit_hard_note=(
            "\nЛимит жёсткий: новые запросы к AI, на которые он распространяется, отклоняются до следующего "
            "месяца или пока администратор не увеличит или не снимет лимит.\n"
        ),
        limit_scopes={
            "instance": "вся инсталляция",
            "provider": "AI-провайдер",
            "assistant": "ассистент",
            "user": "пользователь",
        },
        billing_failed_subject=f"{PRODUCT}: данные биллинга провайдера не обновляются",
        billing_failed_body=(
            "{greeting}\n"
            "\n"
            "Чтение начисленных расходов AI-провайдера не удалось {failures} раза подряд "
            "(ошибка: {error_code}). Пока статистика показывает для него оценку стоимости.\n"
            "\n"
            "Проверьте ключ биллинга провайдера: {link}\n"
        ),
    ),
}

MAIL_LOCALES: Final = tuple(_TEXTS)


def mail_locale(*preferences: str | None) -> str:
    """The first preference with texts: the exact tag, then its language (``ru-RU`` → ``ru``).

    English when none has texts."""
    for preference in preferences:
        if not preference:
            continue
        if preference in _TEXTS:
            return preference
        language = preference.split("-", 1)[0].lower()
        if language in _TEXTS:
            return language
    return DEFAULT_MAIL_LOCALE


def _texts(locale: str | None) -> _Texts:
    return _TEXTS[mail_locale(locale)]


def _greeting(organization: str | None) -> str:
    return f"{PRODUCT} — {organization}" if organization else PRODUCT


def _minutes(ttl: timedelta) -> int:
    return int(ttl.total_seconds() // 60)


def relay_check_message(*, to: str, organization: str | None, locale: str | None = None) -> OutgoingMail:
    texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.relay_check_subject,
        text=texts.relay_check_body.format(greeting=_greeting(organization)),
    )


def setup_code_message(
    *, to: str, code: str, ttl: timedelta, organization: str | None, locale: str | None = None
) -> OutgoingMail:
    texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.setup_code_subject,
        text=texts.setup_code_body.format(
            greeting=_greeting(organization), code=code, minutes=texts.minutes(_minutes(ttl))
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
    texts = _texts(locale)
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
    texts = _texts(locale)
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
    texts = _texts(locale)
    return OutgoingMail(
        to=to,
        subject=texts.reset_subject,
        text=texts.reset_body.format(
            public_url=public_url.rstrip("/"), link=link, minutes=texts.minutes(_minutes(ttl))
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
    texts = _texts(locale)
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
    texts = _texts(locale)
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
