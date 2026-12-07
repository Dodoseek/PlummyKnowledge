"""The texts of one mail language (ADR-029 §6) and the plural form of a count in it.

Every language is a module ``plummy.application.mail.locales.<tag>`` (``pt-BR`` → ``pt_br``) with
``TEXTS``; the English one is the reference. Plural forms use the CLDR categories of the language, as the
interface catalogs do.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final, Literal

PluralCategory = Literal["zero", "one", "two", "few", "many", "other"]


@dataclass(frozen=True, slots=True)
class MailTexts:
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
    # "{count} minutes" by plural category; "other" is always present.
    minutes: Mapping[str, str]
    limit_threshold_subject: str
    limit_reached_subject: str
    limit_body: str
    limit_hard_note: str
    limit_scopes: Mapping[str, str]
    billing_failed_subject: str
    billing_failed_body: str


def _one(n: int) -> PluralCategory:
    return "one" if n == 1 else "other"


def _one_zero_or_one(n: int) -> PluralCategory:
    return "one" if n in (0, 1) else "other"


def _romance(first: Callable[[int], PluralCategory]) -> Callable[[int], PluralCategory]:
    """Spanish, French, Italian, Portuguese: ``many`` for whole millions ("1 000 000 de minutes")."""

    def rule(n: int) -> PluralCategory:
        if n != 0 and n % 1_000_000 == 0:
            return "many"
        return first(n)

    return rule


def _east_slavic(n: int) -> PluralCategory:
    ones, tens = n % 10, n % 100
    if ones == 1 and tens != 11:
        return "one"
    if 2 <= ones <= 4 and not 12 <= tens <= 14:
        return "few"
    return "many"


def _polish(n: int) -> PluralCategory:
    if n == 1:
        return "one"
    ones, tens = n % 10, n % 100
    if 2 <= ones <= 4 and not 12 <= tens <= 14:
        return "few"
    return "many"


def _arabic(n: int) -> PluralCategory:
    tens = n % 100
    if n == 0:
        return "zero"
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    if 3 <= tens <= 10:
        return "few"
    if 11 <= tens <= 99:
        return "many"
    return "other"


def _none(_n: int) -> PluralCategory:
    return "other"


# CLDR plural rules for whole non-negative numbers, by language subtag.
_RULES: Final[Mapping[str, Callable[[int], PluralCategory]]] = {
    "ar": _arabic,
    "de": _one,
    "en": _one,
    "es": _romance(_one),
    "fr": _romance(_one_zero_or_one),
    "id": _none,
    "it": _romance(_one),
    "ja": _none,
    "ko": _none,
    "nl": _one,
    "pl": _polish,
    "pt": _romance(_one_zero_or_one),
    "ru": _east_slavic,
    "tr": _one,
    "uk": _east_slavic,
    "zh": _none,
}


def plural_category(locale: str, count: int) -> PluralCategory:
    """The CLDR plural category of a whole number in a language; ``one``/``other`` for an unknown one."""
    rule = _RULES.get(locale.split("-", 1)[0].lower(), _one)
    return rule(abs(count))


def plural(forms: Mapping[str, str], locale: str, count: int) -> str:
    """The form of ``count`` with ``{count}`` filled in."""
    text = forms.get(plural_category(locale, count), forms["other"])
    return text.replace("{count}", str(count))
