"""Validation of the relay settings typed in the wizard or on the administration page (ADR-028 §1, §2) and the
fixed messages (ADR-028 §4): the same rules as ``SMTP_*``, and no value in an error message."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from plummy.application.errors import InvalidInputError
from plummy.application.mail.settings import MailSettingsInput, validate_mail_input
from plummy.application.mail.templates import (
    email_changed_message,
    invitation_message,
    mail_locale,
    relay_check_message,
    setup_code_message,
)
from plummy.domain.mail import MailSecurity
from plummy.domain.secrets import MAX_SECRET_LENGTH

SECRET = "relay-password-1"


def _input(**overrides: object) -> MailSettingsInput:
    values: dict[str, object] = {
        "host": "smtp.example.com",
        "security": MailSecurity.STARTTLS,
        "sender": "kb@example.com",
        "username": "kb@example.com",
        "password": SECRET,
        "provider": "custom",
    }
    values.update(overrides)
    return MailSettingsInput(**values)  # type: ignore[arg-type]


def _error(**overrides: object) -> InvalidInputError:
    with pytest.raises(InvalidInputError) as caught:
        validate_mail_input(_input(**overrides))
    return caught.value


@pytest.mark.parametrize(("security", "port"), [(MailSecurity.STARTTLS, 587), (MailSecurity.TLS, 465)])
def test_default_port_follows_the_encryption(security: MailSecurity, port: int) -> None:
    assert validate_mail_input(_input(security=security)).port == port


def test_values_are_normalized() -> None:
    data = validate_mail_input(
        _input(host="  SMTP.Example.COM ", sender=" KB <kb@example.com> ", username="  kb  ", port=2525)
    )
    assert (data.host, data.sender, data.username, data.port) == (
        "smtp.example.com",
        "KB <kb@example.com>",
        "kb",
        2525,
    )


def test_no_account_means_no_authentication() -> None:
    data = validate_mail_input(_input(username="  ", password=None, provider=None))
    assert (data.username, data.password, data.provider) == (None, None, None)


def test_an_empty_password_keeps_the_stored_one() -> None:
    assert validate_mail_input(_input(password="")).password is None


@pytest.mark.parametrize(
    "host", ["", "smtp://relay", "relay:25", "user@relay", "[::1]", "relay/x", "rélay.example", "a b"]
)
def test_bad_hosts(host: str) -> None:
    error = _error(host=host)
    assert (error.field, error.error_code) == ("host", "invalid_host")


@pytest.mark.parametrize(
    "sender", ["", "not an address", "a@b.c, d@e.f", "kb@example.com\r\nBcc: x@y.z", "kb@localhost"]
)
def test_bad_senders(sender: str) -> None:
    error = _error(sender=sender)
    assert (error.field, error.error_code) == ("sender", "invalid_sender")
    assert "Bcc" not in str(error)


@pytest.mark.parametrize("port", [0, 65536, -1])
def test_bad_ports(port: int) -> None:
    assert _error(port=port).error_code == "invalid_port"


@pytest.mark.parametrize("username", ["кб", "a" * 257, "kb\x00"])
def test_bad_account_names(username: str) -> None:
    assert _error(username=username).error_code == "invalid_username"


def test_password_without_account() -> None:
    assert _error(username=None).error_code == "password_without_username"


@pytest.mark.parametrize("password", [" padded ", "line\nbreak", "x" * (MAX_SECRET_LENGTH + 1)])
def test_bad_passwords_are_not_repeated(password: str) -> None:
    error = _error(password=password)
    assert error.field == "password"
    assert password.strip() not in str(error)


@pytest.mark.parametrize("provider", ["Gmail", "a" * 33, "../x"])
def test_unknown_provider_presets(provider: str) -> None:
    assert _error(provider=provider).error_code == "invalid_provider"


# --- messages -------------------------------------------------------------------------------------------


def test_setup_code_message() -> None:
    mail = setup_code_message(
        to="a@example.com", code="042137", ttl=timedelta(minutes=15), organization="Acme"
    )
    assert mail.to == "a@example.com"
    assert "042137" in mail.text
    assert "15 minutes" in mail.text
    assert "Acme" in mail.text
    assert "Acme" not in mail.subject  # typed by the administrator: only in the body


def test_invitation_message_has_the_link_and_expiry() -> None:
    mail = invitation_message(
        to="u@example.com",
        link="https://kb.example.com/activate#token=abc",
        expires_at=datetime(2026, 12, 11, 9, 30, tzinfo=UTC),
        public_url="https://kb.example.com/",
        organization=None,
    )
    assert "https://kb.example.com/activate#token=abc" in mail.text
    assert "2026-12-11 09:30 UTC" in mail.text
    assert "at https://kb.example.com." in mail.text


def test_email_changed_and_test_messages_have_no_link_to_click() -> None:
    changed = email_changed_message(
        to="old@example.com", public_url="https://kb.example.com", organization=None
    )
    assert "#token=" not in changed.text
    assert "test message" in relay_check_message(to="a@example.com", organization=None).subject


@pytest.mark.parametrize(
    ("preferences", "expected"),
    [
        (("ru",), "ru"),
        (("ru-RU",), "ru"),
        ((None, "ru"), "ru"),
        (("pt-BR", "ru"), "pt-BR"),
        (("pt",), "pt-BR"),
        (("PT-br",), "pt-BR"),
        (("de-AT",), "de"),
        (("zh-Hant",), "zh-Hant"),
        (("zh-TW",), "zh-Hant"),
        (("zh-Hant-HK",), "zh-Hant"),
        (("zh-CN",), "zh-Hans"),
        (("zh",), "zh-Hans"),
        (("xx", "ar"), "ar"),
        (("xx",), "en"),
        ((None, None), "en"),
        ((), "en"),
    ],
)
def test_mail_language_falls_back_to_english(preferences: tuple[str | None, ...], expected: str) -> None:
    assert mail_locale(*preferences) == expected


def test_every_message_exists_in_russian() -> None:
    kwargs = {"organization": "Acme"}
    messages = [
        relay_check_message(to="a@example.com", locale="ru", **kwargs),
        setup_code_message(
            to="a@example.com", code="042137", ttl=timedelta(minutes=15), locale="ru", **kwargs
        ),
        invitation_message(
            to="u@example.com",
            link="https://kb.example.com/activate#token=abc",
            expires_at=datetime(2026, 12, 11, 9, 30, tzinfo=UTC),
            public_url="https://kb.example.com/",
            locale="ru",
            **kwargs,
        ),
        email_changed_message(to="o@example.com", public_url="https://kb.example.com", locale="ru", **kwargs),
    ]
    for mail in messages:
        assert re.search("[а-яё]", mail.subject + mail.text, re.IGNORECASE), mail  # noqa: RUF001
        assert "{" not in mail.text  # every placeholder filled
    assert "042137" in messages[1].text
    assert "15 минут" in messages[1].text
    assert "2026-12-11 09:30 UTC" in messages[2].text
    assert "https://kb.example.com/activate#token=abc" in messages[2].text


def test_the_organization_name_is_not_read_as_a_template() -> None:
    mail = relay_check_message(to="a@example.com", organization="{greeting} {code}", locale="ru")
    assert "{greeting} {code}" in mail.text


@pytest.mark.parametrize(
    ("minutes", "text"),
    [(1, "1 минуту"), (2, "2 минуты"), (5, "5 минут"), (11, "11 минут"), (21, "21 минуту"), (60, "60 минут")],
)
def test_russian_minutes(minutes: int, text: str) -> None:
    mail = setup_code_message(
        to="a@example.com", code="1", ttl=timedelta(minutes=minutes), organization=None, locale="ru"
    )
    assert f"Код действует {text}." in mail.text
