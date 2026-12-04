"""Fixed plain-text messages (ADR-027 §4, ADR-028 §4).

Nothing from user input goes into a header except the recipient address (``EmailMessage`` refuses CR/LF in
headers anyway). The organization name, typed by the administrator in the setup wizard, appears only in the
body. No HTML, no tracking, no external images. English, like the interface; localization comes later.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from plummy.application.ports import OutgoingMail

PRODUCT = "PlummyKnowledge"


def _greeting(organization: str | None) -> str:
    return f"{PRODUCT} — {organization}" if organization else PRODUCT


def _minutes(ttl: timedelta) -> int:
    return int(ttl.total_seconds() // 60)


def relay_check_message(*, to: str, organization: str | None) -> OutgoingMail:
    return OutgoingMail(
        to=to,
        subject=f"{PRODUCT} test message",
        text=(
            f"{_greeting(organization)}\n"
            "\n"
            "This test message was sent from the mail settings. Outgoing mail works.\n"
        ),
    )


def setup_code_message(*, to: str, code: str, ttl: timedelta, organization: str | None) -> OutgoingMail:
    return OutgoingMail(
        to=to,
        subject=f"Your {PRODUCT} confirmation code",
        text=(
            f"{_greeting(organization)}\n"
            "\n"
            "Enter this code in the setup wizard to confirm the administrator's email address:\n"
            "\n"
            f"    {code}\n"
            "\n"
            f"The code expires in {_minutes(ttl)} minutes. If you are not setting up {PRODUCT}, ignore this "
            "message.\n"
        ),
    )


def invitation_message(
    *, to: str, link: str, expires_at: datetime, public_url: str, organization: str | None
) -> OutgoingMail:
    return OutgoingMail(
        to=to,
        subject=f"You are invited to {PRODUCT}",
        text=(
            f"{_greeting(organization)}\n"
            "\n"
            f"An administrator created an account for you at {public_url.rstrip('/')}.\n"
            "\n"
            "Open this link to choose your password. It works once and expires on "
            f"{expires_at:%Y-%m-%d %H:%M} UTC:\n"
            "\n"
            f"{link}\n"
            "\n"
            "If you did not expect this invitation, ignore this message.\n"
        ),
    )


def email_changed_message(*, to: str, public_url: str, organization: str | None) -> OutgoingMail:
    """To the address that is no longer the account's: no link, nothing to click."""
    return OutgoingMail(
        to=to,
        subject=f"Your {PRODUCT} sign-in address was changed",
        text=(
            f"{_greeting(organization)}\n"
            "\n"
            f"An administrator changed the sign-in email of your account at {public_url.rstrip('/')}: this "
            "address is no longer used for it.\n"
            "\n"
            "If you did not ask for this, contact your administrator.\n"
        ),
    )
