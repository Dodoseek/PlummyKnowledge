"""``python -m plummy.cli mail check`` (ADR-027 §1): the relay is reached through the network policy, with TLS
and authentication; the password is never printed."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from plummy.cli.app import main
from plummy.core.config import Settings
from tests.conftest import make_settings
from tests.fake_smtp import PASSWORD, USERNAME, FakeSmtp, FakeSmtpState, RelayCertificates, make_certificates


@pytest.fixture(scope="module")
def certs(tmp_path_factory: pytest.TempPathFactory) -> RelayCertificates:
    return make_certificates(tmp_path_factory.mktemp("smtp-certs"))


def _settings(tmp_path: Path, certs: RelayCertificates, port: int, *, allowlisted: bool = True) -> Settings:
    config = tmp_path / "plummy.toml"
    entry = (
        f'[[network.allowlist]]\nname = "relay"\nurl = "smtp://127.0.0.1:{port}"\n'
        'purposes = ["mail"]\nallowed_cidrs = ["127.0.0.0/8"]\n'
    )
    config.write_text(entry if allowlisted else "", encoding="utf-8")
    return make_settings(
        config_file=config,
        smtp_host="127.0.0.1",
        smtp_port=port,
        smtp_from="kb@example.test",
        smtp_username=USERNAME,
        smtp_password=PASSWORD,
        smtp_ca_file=certs.ca_file,
    )


def _cli(settings: Settings, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), settings=settings, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_check_connects_and_authenticates(tmp_path: Path, certs: RelayCertificates) -> None:
    with FakeSmtp(certs) as smtp:
        code, out, err = _cli(_settings(tmp_path, certs, smtp.port), "mail", "check")
    assert (code, err) == (0, "")
    assert "TLS and authentication: OK" in out
    assert PASSWORD not in out
    assert smtp.state.messages == []


def test_check_sends_a_test_message(tmp_path: Path, certs: RelayCertificates) -> None:
    with FakeSmtp(certs) as smtp:
        code, out, _ = _cli(
            _settings(tmp_path, certs, smtp.port), "mail", "check", "--send-to", "Me@Example.com"
        )
    assert code == 0
    assert "Test message sent." in out
    assert smtp.state.messages[0].recipients == ["me@example.com"]


def test_check_reports_the_reason_only(tmp_path: Path, certs: RelayCertificates) -> None:
    with FakeSmtp(certs, FakeSmtpState(offer_starttls=False)) as smtp:
        code, _, err = _cli(_settings(tmp_path, certs, smtp.port), "mail", "check")
    assert code == 1
    assert err.strip() == "error: mail relay: starttls_unavailable"


def test_check_respects_the_network_policy(tmp_path: Path, certs: RelayCertificates) -> None:
    with FakeSmtp(certs) as smtp:
        code, _, err = _cli(_settings(tmp_path, certs, smtp.port, allowlisted=False), "mail", "check")
    assert code == 1
    assert "egress_denied" in err
    assert smtp.state.commands == []


def test_check_without_server_configuration_reads_the_database() -> None:
    # Without SMTP_HOST the relay comes from the database (ADR-028 §1); here it is unreachable.
    code, _, err = _cli(make_settings(), "mail", "check")
    assert code == 1
    assert "database unavailable" in err
