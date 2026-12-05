"""Letters about spending limits and billing sync (ADR-031 §9): numbers and a link, in the recipient's
language, nothing else."""

from __future__ import annotations

import pytest

from plummy.application.mail.templates import billing_failed_message, usage_limit_message


def limit_letter(**overrides: object) -> tuple[str, str]:
    fields: dict[str, object] = {
        "to": "admin@example.com",
        "scope": "provider",
        "percent": 85,
        "spent": "8.500000",
        "amount": "10",
        "currency": "USD",
        "month": "2026-12-01",
        "hard": True,
        "reached": False,
        "public_url": "https://kb.example.com/",
        "organization": "Acme",
        **overrides,
    }
    message = usage_limit_message(**fields)  # type: ignore[arg-type]
    assert message.to == "admin@example.com"
    return message.subject, message.text


def test_a_threshold_letter_has_the_numbers_and_the_link() -> None:
    subject, text = limit_letter()
    assert "85%" in subject
    assert "an AI provider" in text
    assert "8.500000 of 10 USD" in text
    assert "2026-12" in text
    assert "https://kb.example.com/admin/usage" in text
    assert "hard" not in text  # the hard note is for a reached limit only


def test_a_reached_hard_limit_says_requests_are_refused() -> None:
    subject, text = limit_letter(percent=100, reached=True)
    assert "reached" in subject
    assert "refused" in text
    _, soft = limit_letter(percent=100, reached=True, hard=False)
    assert "refused" not in soft


@pytest.mark.parametrize(("locale", "word"), [("ru", "лимит"), ("ru-RU", "лимит"), ("de", "limit")])
def test_the_recipients_language_or_english(locale: str, word: str) -> None:
    subject, text = limit_letter(locale=locale)
    assert word in (subject + text).lower()


def test_the_billing_letter() -> None:
    message = billing_failed_message(
        to="admin@example.com",
        failures=3,
        error_code="billing_key_invalid",
        public_url="https://kb.example.com",
        organization=None,
        locale="ru",
    )
    assert "3 раза подряд" in message.text
    assert "billing_key_invalid" in message.text
    assert "https://kb.example.com/admin/providers" in message.text
