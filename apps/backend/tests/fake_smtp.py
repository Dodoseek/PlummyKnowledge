"""A fake SMTP relay on loopback for the mail tests (ADR-027): STARTTLS or implicit TLS with a test CA,
``AUTH PLAIN``, and switches for hostile or failing servers (no ``STARTTLS``, rejected recipients, temporary
failures). Messages are kept in memory for the tests to read."""

from __future__ import annotations

import base64
import contextlib
import datetime
import ipaddress
import socket
import socketserver
import ssl
import threading
from dataclasses import dataclass, field
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

HOST_NAME = "smtp.test"
USERNAME = "relay-user"
PASSWORD = "relay-password:with/odd+chars"


@dataclass(frozen=True, slots=True)
class RelayCertificates:
    ca_file: Path
    cert_file: Path
    key_file: Path


def make_certificates(directory: Path, *, names: tuple[str, ...] = (HOST_NAME,)) -> RelayCertificates:
    """A throwaway CA and a server certificate for ``names`` (and 127.0.0.1)."""
    now = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Plummy test CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    alt_names: list[x509.GeneralName] = [x509.DNSName(name) for name in names]
    alt_names.append(x509.IPAddress(ipaddress.ip_address("127.0.0.1")))
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    directory.mkdir(parents=True, exist_ok=True)
    files = RelayCertificates(directory / "ca.pem", directory / "cert.pem", directory / "key.pem")
    files.ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    files.cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    files.key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return files


@dataclass
class ReceivedMail:
    sender: str
    recipients: list[str]
    data: bytes
    tls: bool
    authenticated_as: str | None


@dataclass
class FakeSmtpState:
    implicit_tls: bool = False
    offer_starttls: bool = True
    require_auth: bool = False
    greeting_code: int = 220
    rcpt_code: int = 250  # e.g. 450 (temporary) or 550 (permanent)
    data_code: int = 250
    messages: list[ReceivedMail] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)  # verbs only, never arguments
    auth_attempts: int = 0


def _path(argument: str) -> str:
    """``FROM:<a@b> SIZE=1`` → ``a@b``."""
    start, end = argument.find("<"), argument.find(">")
    return argument[start + 1 : end] if 0 <= start < end else argument


class _Handler(socketserver.StreamRequestHandler):
    server: _Server

    def _reply(self, line: str) -> None:
        self.wfile.write(line.encode("ascii") + b"\r\n")
        self.wfile.flush()

    def _wrap(self) -> None:
        self.rfile.close()
        self.wfile.close()
        tls = self.server.context.wrap_socket(self.request, server_side=True)
        self.request = tls
        self.connection = tls
        self.rfile = tls.makefile("rb")
        self.wfile = tls.makefile("wb")
        self.tls = True

    def finish(self) -> None:
        with contextlib.suppress(OSError):
            super().finish()
        if isinstance(self.request, ssl.SSLSocket):
            self.request.close()

    def handle(self) -> None:
        state = self.server.state
        self.tls = False
        if state.implicit_tls:
            try:
                self._wrap()
            except (ssl.SSLError, OSError):
                return
        self._reply(f"{state.greeting_code} {HOST_NAME} fake ESMTP")
        user: str | None = None
        sender, recipients = "", []
        while True:
            raw = self.rfile.readline(4096)
            if not raw:
                return
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            verb, _, argument = line.partition(" ")
            verb = verb.upper()
            state.commands.append(verb)
            if verb in {"EHLO", "HELO"}:
                features = [HOST_NAME]
                if state.offer_starttls and not self.tls and not state.implicit_tls:
                    features.append("STARTTLS")
                if self.tls:
                    features.append("AUTH PLAIN")
                for feature in features[:-1]:
                    self._reply(f"250-{feature}")
                self._reply(f"250 {features[-1]}")
            elif verb == "STARTTLS" and state.offer_starttls and not self.tls:
                self._reply("220 ready")
                try:
                    self._wrap()
                except (ssl.SSLError, OSError):
                    return
            elif verb == "AUTH" and self.tls:
                state.auth_attempts += 1
                mechanism, _, initial = argument.partition(" ")
                try:
                    _, name, secret = base64.b64decode(initial).decode().split("\0")
                except ValueError:
                    self._reply("501 malformed")
                    continue
                if mechanism.upper() == "PLAIN" and (name, secret) == (USERNAME, PASSWORD):
                    user = name
                    self._reply("235 authenticated")
                else:
                    self._reply("535 authentication failed")
            elif verb == "MAIL":
                if state.require_auth and user is None:
                    self._reply("530 authentication required")
                    continue
                sender, recipients = _path(argument), []
                self._reply("250 ok")
            elif verb == "RCPT":
                if state.rcpt_code != 250:
                    self._reply(f"{state.rcpt_code} recipient not accepted")
                    continue
                recipients.append(_path(argument))
                self._reply("250 ok")
            elif verb == "DATA":
                self._reply("354 go ahead")
                lines: list[bytes] = []
                while True:
                    data_line = self.rfile.readline(65536)
                    if not data_line or data_line == b".\r\n":
                        break
                    lines.append(data_line[1:] if data_line.startswith(b"..") else data_line)
                if state.data_code != 250:
                    self._reply(f"{state.data_code} not accepted")
                    continue
                state.messages.append(ReceivedMail(sender, recipients, b"".join(lines), self.tls, user))
                self._reply("250 queued")
            elif verb in {"RSET", "NOOP"}:
                self._reply("250 ok")
            elif verb == "QUIT":
                self._reply("221 bye")
                return
            else:
                self._reply("502 not implemented")


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, state: FakeSmtpState, context: ssl.SSLContext) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.state, self.context = state, context


class FakeSmtp:
    """``with FakeSmtp(certs) as smtp:`` — listens on ``smtp.port`` until the block ends."""

    def __init__(self, certs: RelayCertificates, state: FakeSmtpState | None = None) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(certs.cert_file), str(certs.key_file))
        self.state = state or FakeSmtpState()
        self._server = _Server(self.state, context)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def __enter__(self) -> FakeSmtp:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def closed_port() -> int:
    """A loopback port nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
