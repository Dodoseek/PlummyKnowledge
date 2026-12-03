"""SMTP adapter (ADR-027 §1): mandatory TLS, the network policy of ADR-007 with DNS pinning, error mapping,
and no secrets or server replies in logs and errors. Runs against a fake relay on loopback."""

from __future__ import annotations

import logging
from email import message_from_bytes
from email.policy import default as default_policy
from ipaddress import ip_address
from pathlib import Path

import pytest

from plummy.application.ports import MailDeliveryError, OutgoingMail
from plummy.core.config import ConfigurationError, SmtpSecurity
from plummy.core.instance_config import build_egress_policy, parse_instance_config
from plummy.core.network.addresses import IPAddress
from plummy.core.network.errors import EgressDenialReason
from plummy.core.network.policy import EgressPolicy
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import EgressDenial
from plummy.infrastructure.mail.smtp import SmtpMailSender, build_message
from tests.fake_smtp import (
    HOST_NAME,
    PASSWORD,
    USERNAME,
    FakeSmtp,
    FakeSmtpState,
    RelayCertificates,
    closed_port,
    make_certificates,
)

MAIL = OutgoingMail(to="user@example.test", subject="Reset your password", text="Open the link.\n")
SENDER = "PlummyKnowledge <kb@example.test>"


class Resolver:
    def __init__(self, answers: dict[str, list[str]]) -> None:
        self.answers = answers
        self.lookups: list[str] = []

    async def resolve(self, host: str, port: int) -> list[IPAddress]:
        self.lookups.append(host)
        return [ip_address(item) for item in self.answers.get(host, [])]


def _loopback_policy(scheme: str, port: int) -> EgressPolicy:
    config = parse_instance_config(
        f"""
[[network.allowlist]]
name          = "test-relay"
url           = "{scheme}://{HOST_NAME}:{port}"
purposes      = ["mail"]
allowed_cidrs = ["127.0.0.0/8"]
""".encode()
    )
    return build_egress_policy(config)


@pytest.fixture(scope="module")
def certs(tmp_path_factory: pytest.TempPathFactory) -> RelayCertificates:
    return make_certificates(tmp_path_factory.mktemp("smtp-certs"))


def _sender(
    certs: RelayCertificates | None,
    port: int,
    *,
    security: SmtpSecurity = SmtpSecurity.STARTTLS,
    policy: EgressPolicy | None = None,
    resolver: Resolver | None = None,
    auth: bool = False,
    denials: list[EgressDenial] | None = None,
    password: str = PASSWORD,
) -> SmtpMailSender:
    scheme = "smtps" if security is SmtpSecurity.TLS else "smtp"

    async def record(denial: EgressDenial) -> None:
        if denials is not None:
            denials.append(denial)

    return SmtpMailSender(
        policy or _loopback_policy(scheme, port),
        host=HOST_NAME,
        port=port,
        security=security,
        sender=SENDER,
        local_hostname="kb.example.test",
        username=USERNAME if auth else None,
        password=SecretValue(password) if auth else None,
        ca_file=certs.ca_file if certs is not None else None,
        resolver=resolver or Resolver({HOST_NAME: ["127.0.0.1"]}),
        on_denied=record,
        timeout=5.0,
    )


# --- delivery -------------------------------------------------------------------------------------------


async def test_starttls_delivery_with_authentication(certs: RelayCertificates) -> None:
    with FakeSmtp(certs, FakeSmtpState(require_auth=True)) as smtp:
        await _sender(certs, smtp.port, auth=True).send(MAIL)
    (received,) = smtp.state.messages
    assert received.tls
    assert received.authenticated_as == USERNAME
    assert received.recipients == ["user@example.test"]
    message = message_from_bytes(received.data, policy=default_policy)
    assert message["Subject"] == "Reset your password"
    assert message["From"] == SENDER
    assert message["Auto-Submitted"] == "auto-generated"
    assert message.get_content_type() == "text/plain"
    # STARTTLS comes before AUTH and before the envelope.
    commands = smtp.state.commands
    assert commands.index("STARTTLS") < commands.index("AUTH") < commands.index("MAIL")


async def test_implicit_tls_delivery(certs: RelayCertificates) -> None:
    with FakeSmtp(certs, FakeSmtpState(implicit_tls=True)) as smtp:
        await _sender(certs, smtp.port, security=SmtpSecurity.TLS).send(MAIL)
    assert smtp.state.messages[0].tls
    assert "STARTTLS" not in smtp.state.commands


async def test_check_connects_without_sending(certs: RelayCertificates) -> None:
    with FakeSmtp(certs) as smtp:
        await _sender(certs, smtp.port, auth=True).check()
    assert smtp.state.messages == []
    assert smtp.state.auth_attempts == 1


async def test_name_is_resolved_once_and_the_vetted_address_is_used(certs: RelayCertificates) -> None:
    resolver = Resolver({HOST_NAME: ["127.0.0.1"]})
    with FakeSmtp(certs) as smtp:
        await _sender(certs, smtp.port, resolver=resolver).send(MAIL)
    assert resolver.lookups == [HOST_NAME]


# --- no downgrade, no unverified TLS --------------------------------------------------------------------


async def test_server_without_starttls_is_refused_before_auth_and_data(certs: RelayCertificates) -> None:
    with (
        FakeSmtp(certs, FakeSmtpState(offer_starttls=False)) as smtp,
        pytest.raises(MailDeliveryError) as caught,
    ):
        await _sender(certs, smtp.port, auth=True).send(MAIL)
    assert caught.value.reason == "starttls_unavailable"
    assert not caught.value.transient
    assert "AUTH" not in smtp.state.commands
    assert "MAIL" not in smtp.state.commands
    assert smtp.state.messages == []


async def test_untrusted_certificate_is_refused(certs: RelayCertificates) -> None:
    # Without the test CA the server certificate is not trusted: no fallback to unverified TLS.
    with FakeSmtp(certs) as smtp, pytest.raises(MailDeliveryError) as caught:
        await _sender(None, smtp.port, auth=True).send(MAIL)
    assert caught.value.reason == "tls_failed"
    assert not caught.value.transient
    assert "AUTH" not in smtp.state.commands
    assert smtp.state.messages == []


async def test_certificate_for_another_name_is_refused(tmp_path: Path) -> None:
    other = make_certificates(tmp_path, names=("other.test",))
    with FakeSmtp(other) as smtp, pytest.raises(MailDeliveryError) as caught:
        await _sender(other, smtp.port).send(MAIL)
    assert caught.value.reason == "tls_failed"
    assert smtp.state.messages == []


# --- network policy (ADR-007) ---------------------------------------------------------------------------


async def test_internal_relay_without_allowlist_entry_is_denied(certs: RelayCertificates) -> None:
    denials: list[EgressDenial] = []
    with FakeSmtp(certs) as smtp, pytest.raises(MailDeliveryError) as caught:
        await _sender(certs, smtp.port, policy=EgressPolicy(), denials=denials).send(MAIL)
    assert caught.value.reason == "egress_denied"
    assert not caught.value.transient
    assert smtp.state.commands == []  # no connection at all
    (denial,) = denials
    assert denial.reason is EgressDenialReason.ADDRESS_NOT_ALLOWED
    assert (denial.scheme, denial.host, denial.port) == ("smtp", HOST_NAME, smtp.port)


@pytest.mark.parametrize(
    "address",
    ["169.254.169.254", "10.0.0.5", "127.0.0.1", "::1", "0.0.0.0"],  # noqa: S104 - resolved addresses
)
async def test_public_name_resolving_to_internal_address_is_denied(address: str) -> None:
    resolver = Resolver({HOST_NAME: [address]})
    with pytest.raises(MailDeliveryError) as caught:
        await _sender(None, 587, policy=EgressPolicy(), resolver=resolver).send(MAIL)
    assert caught.value.reason == "egress_denied"


async def test_one_internal_address_among_public_ones_is_denied() -> None:
    resolver = Resolver({HOST_NAME: ["1.1.1.1", "10.0.0.5"]})
    with pytest.raises(MailDeliveryError) as caught:
        await _sender(None, 587, policy=EgressPolicy(), resolver=resolver).send(MAIL)
    assert caught.value.reason == "egress_denied"


async def test_metadata_address_is_denied_even_inside_an_allowlisted_cidr() -> None:
    config = parse_instance_config(
        f"""
[[network.allowlist]]
name          = "relay"
url           = "smtp://{HOST_NAME}:587"
purposes      = ["mail"]
allowed_cidrs = ["10.0.0.0/8"]
""".encode()
    )
    # The platform's own services inside the CIDR are a configuration error...
    with pytest.raises(ConfigurationError, match="includes the address of PostgreSQL"):
        build_egress_policy(config, [("PostgreSQL", ip_address("10.0.0.7"))])
    # ...and metadata is never reachable.
    resolver = Resolver({HOST_NAME: ["169.254.169.254"]})
    with pytest.raises(MailDeliveryError) as caught:
        await _sender(None, 587, policy=build_egress_policy(config), resolver=resolver).send(MAIL)
    assert caught.value.reason == "egress_denied"


async def test_unresolvable_relay_is_transient() -> None:
    with pytest.raises(MailDeliveryError) as caught:
        await _sender(None, 587, policy=EgressPolicy(), resolver=Resolver({})).send(MAIL)
    assert caught.value.reason == "connection_failed"
    assert caught.value.transient


# --- failures -------------------------------------------------------------------------------------------


async def test_refused_connection_is_transient(certs: RelayCertificates) -> None:
    with pytest.raises(MailDeliveryError) as caught:
        await _sender(certs, closed_port()).send(MAIL)
    assert caught.value.reason == "connection_failed"
    assert caught.value.transient


@pytest.mark.parametrize(("code", "transient"), [(450, True), (451, True), (550, False), (553, False)])
async def test_rejected_recipient_maps_reply_class(
    certs: RelayCertificates, code: int, transient: bool
) -> None:
    with FakeSmtp(certs, FakeSmtpState(rcpt_code=code)) as smtp, pytest.raises(MailDeliveryError) as caught:
        await _sender(certs, smtp.port).send(MAIL)
    assert caught.value.reason == "rejected"
    assert caught.value.smtp_code == code
    assert caught.value.transient is transient


async def test_temporary_greeting_failure_is_transient(certs: RelayCertificates) -> None:
    with (
        FakeSmtp(certs, FakeSmtpState(greeting_code=421)) as smtp,
        pytest.raises(MailDeliveryError) as caught,
    ):
        await _sender(certs, smtp.port).send(MAIL)
    assert caught.value.transient
    assert caught.value.smtp_code == 421


async def test_wrong_password_fails_without_leaking_it(
    certs: RelayCertificates, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    wrong = "wrong-relay-password-canary"
    with FakeSmtp(certs) as smtp, pytest.raises(MailDeliveryError) as caught:
        await _sender(certs, smtp.port, auth=True, password=wrong).send(MAIL)
    assert caught.value.reason == "auth_failed"
    assert not caught.value.transient
    assert caught.value.smtp_code == 535
    assert caught.value.__cause__ is None  # the smtplib exception (with the reply text) is not chained
    text = str(caught.value) + repr(caught.value) + caplog.text
    assert wrong not in text
    assert "authentication failed" not in text
    assert smtp.state.messages == []


async def test_secrets_and_message_are_not_logged(
    certs: RelayCertificates, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    canary = OutgoingMail(to="user@example.test", subject="s", text="token-canary-0123456789\n")
    with FakeSmtp(certs) as smtp:
        await _sender(certs, smtp.port, auth=True).send(canary)
    assert PASSWORD not in caplog.text
    assert "token-canary-0123456789" not in caplog.text
    assert "user@example.test" not in caplog.text


# --- message --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mail",
    [
        OutgoingMail(to="user@example.test\r\nBcc: x@evil.test", subject="s", text="t"),
        OutgoingMail(to="user@example.test", subject="s\r\nBcc: x@evil.test", text="t"),
    ],
)
def test_header_injection_is_refused(mail: OutgoingMail) -> None:
    with pytest.raises(ValueError, match=r"linefeed|carriage return"):
        build_message(mail, sender=SENDER)
