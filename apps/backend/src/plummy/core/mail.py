"""Rules for the address of a mail relay and the sender of its messages (ADR-027 §1, ADR-028 §1).

Shared by the server configuration (``SMTP_HOST``, ``SMTP_FROM``) and the settings typed in the setup wizard
or the administration page, so both sources accept exactly the same values. Errors are ``ValueError`` with a
message that never repeats the value.
"""

from __future__ import annotations

import re
from email.utils import getaddresses, parseaddr
from typing import Final

# The address part of a sender: one local part and a domain, nothing a header could be split on.
MAIL_ADDRESS: Final = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,63}"
)
MAX_HOST_LENGTH: Final = 253
MAX_SENDER_LENGTH: Final = 320
HOST_RULE: Final = "must be a host name or an IPv4 address, without scheme or port"
SENDER_RULE: Final = "must be one address: kb@example.test or 'Name <kb@example.test>'"


def normalize_relay_host(value: str) -> str:
    host = value.strip().lower()
    if (
        not host
        or len(host) > MAX_HOST_LENGTH
        or any(char in host for char in "/@:[]? \\")
        or not host.isascii()
        or not host.isprintable()
    ):
        raise ValueError(HOST_RULE)
    return host


def normalize_sender(value: str) -> str:
    sender = value.strip()
    _, address = parseaddr(sender)
    if (
        len(sender) > MAX_SENDER_LENGTH
        or any(char in sender for char in "\r\n\0")
        or not MAIL_ADDRESS.fullmatch(address)
        or getaddresses([sender]) != [parseaddr(sender)]
    ):
        raise ValueError(SENDER_RULE)
    return sender
