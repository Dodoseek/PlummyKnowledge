"""Mail in every language of the interface (ADR-029 §6): every message exists, every placeholder is
filled, the minutes take the plural form of the language."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from plummy.application.mail.templates import (
    MAIL_LOCALES,
    billing_failed_message,
    email_changed_message,
    invitation_message,
    password_reset_message,
    relay_check_message,
    setup_code_message,
    usage_limit_message,
)
from plummy.application.mail.texts import plural, plural_category
from plummy.application.ports import OutgoingMail

URL = "https://kb.example.com/"


def all_messages(locale: str) -> list[OutgoingMail]:
    org = {"organization": "Acme", "locale": locale}
    return [
        relay_check_message(to="a@example.com", **org),
        setup_code_message(to="a@example.com", code="042137", ttl=timedelta(minutes=15), **org),
        invitation_message(
            to="u@example.com",
            link=f"{URL}activate#token=abc",
            expires_at=datetime(2026, 12, 11, 9, 30, tzinfo=UTC),
            public_url=URL,
            **org,
        ),
        email_changed_message(to="o@example.com", public_url=URL, **org),
        password_reset_message(
            to="a@example.com",
            link=f"{URL}reset#token=x",
            public_url=URL,
            ttl=timedelta(minutes=30),
            locale=locale,
        ),
        *(
            usage_limit_message(
                to="a@example.com",
                scope=scope,
                percent=100,
                spent="10.5",
                amount="10",
                currency="USD",
                month="2026-12-01",
                hard=True,
                reached=True,
                public_url=URL,
                **org,
            )
            for scope in ("instance", "provider", "assistant", "user")
        ),
        billing_failed_message(
            to="a@example.com", failures=3, error_code="unauthorized", public_url=URL, **org
        ),
    ]


def test_seventeen_languages() -> None:
    assert len(MAIL_LOCALES) == 17
    assert {"en", "ru", "ar", "zh-Hans", "zh-Hant", "pt-BR"} <= set(MAIL_LOCALES)


@pytest.mark.parametrize("locale", MAIL_LOCALES)
def test_every_message_is_complete(locale: str) -> None:
    english = all_messages("en")
    for mail, reference in zip(all_messages(locale), english, strict=True):
        assert mail.subject.strip()
        assert "{" not in mail.subject + mail.text, mail  # every placeholder filled
        assert "\n" not in mail.subject
        if locale != "en":
            assert mail.text != reference.text, f"{locale}: not translated"
    texts = [mail.text for mail in all_messages(locale)]
    assert "042137" in texts[1]
    assert "2026-12-11 09:30" in texts[2]
    assert f"{URL}activate#token=abc" in texts[2]
    assert f"{URL}reset#token=x" in texts[4]
    assert f"{URL.rstrip('/')}/admin/usage" in texts[5]
    assert "unauthorized" in texts[-1]


@pytest.mark.parametrize(
    ("locale", "counts"),
    [
        ("en", {"one": [1], "other": [0, 2, 15]}),
        ("de", {"one": [1], "other": [0, 2, 15]}),
        ("tr", {"one": [1], "other": [0, 2]}),
        ("fr", {"one": [0, 1], "other": [2, 15], "many": [1_000_000]}),
        ("pt-BR", {"one": [0, 1], "other": [2], "many": [2_000_000]}),
        ("es", {"one": [1], "other": [0, 2, 1_000_001], "many": [1_000_000]}),
        ("ru", {"one": [1, 21, 101], "few": [2, 3, 22], "many": [0, 5, 11, 12, 15, 111]}),
        ("uk", {"one": [1, 31], "few": [4, 24], "many": [0, 13, 25]}),
        ("pl", {"one": [1], "few": [2, 22], "many": [0, 5, 12, 21, 112]}),
        (
            "ar",
            {
                "zero": [0],
                "one": [1],
                "two": [2],
                "few": [3, 10, 103],
                "many": [11, 15, 99],
                "other": [100, 102],
            },
        ),
        ("ja", {"other": [0, 1, 2]}),
        ("zh-Hant", {"other": [0, 1, 2]}),
        ("xx", {"one": [1], "other": [3]}),
    ],
)
def test_plural_categories(locale: str, counts: dict[str, list[int]]) -> None:
    for category, numbers in counts.items():
        for number in numbers:
            assert plural_category(locale, number) == category, (locale, number)


def test_plural_fills_the_count_and_falls_back_to_other() -> None:
    assert plural({"one": "{count} minute", "other": "{count} minutes"}, "en", 1) == "1 minute"
    assert plural({"other": "{count} 分"}, "ja", 15) == "15 分"
    assert plural({"other": "{count} x"}, "ru", 1) == "1 x"
