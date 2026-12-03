"""Fake SMTP relay of the end-to-end stack (compose.e2e.yaml, ADR-027). Test infrastructure only.

* SMTP on :2525 with mandatory STARTTLS and ``AUTH PLAIN`` (only after TLS): the backend's SMTP adapter
  refuses a relay without TLS, so this is the configuration it must handle. The certificate is issued at
  start by a throwaway CA for ``FAKE_SMTP_HOSTNAME``; the CA is written to ``FAKE_SMTP_CA_FILE`` for the
  worker's ``SMTP_CA_FILE`` (a shared volume).
* HTTP on :8080 for the test runner: ``GET /health``, ``GET /_control/messages`` (the delivered messages:
  envelope, subject, plain-text body, whether TLS and authentication were used).

Runs on the backend image (it needs ``cryptography``); nothing from the application is imported.
"""

from __future__ import annotations

import base64
import datetime
import email
import email.policy
import json
import os
import socketserver
import ssl
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

HOSTNAME = os.environ.get("FAKE_SMTP_HOSTNAME", "fake-smtp")
USERNAME = os.environ["FAKE_SMTP_USERNAME"]
PASSWORD = os.environ["FAKE_SMTP_PASSWORD"]
CA_FILE = Path(os.environ.get("FAKE_SMTP_CA_FILE", "/certs/ca.pem"))

_lock = threading.Lock()
_messages: list[dict[str, object]] = []


def _certificates(directory: Path) -> ssl.SSLContext:
    now = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PlummyKnowledge E2E mail CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=2))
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
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOSTNAME)]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOSTNAME)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    cert_file, key_file = directory / "cert.pem", directory / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    CA_FILE.parent.mkdir(parents=True, exist_ok=True)
    partial = CA_FILE.with_suffix(".tmp")
    partial.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    partial.chmod(0o644)
    partial.replace(CA_FILE)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert_file), str(key_file))
    return context


def _path(argument: str) -> str:
    start, end = argument.find("<"), argument.find(">")
    return argument[start + 1 : end] if 0 <= start < end else argument


def _record(sender: str, recipients: list[str], data: bytes, *, tls: bool, user: str | None) -> None:
    message = email.message_from_bytes(data, policy=email.policy.default)
    body = message.get_body(preferencelist=("plain",))
    text = body.get_content() if body is not None else ""
    with _lock:
        _messages.append(
            {
                "from": sender,
                "to": recipients,
                "subject": str(message["Subject"] or ""),
                "text": text,
                "tls": tls,
                "authenticated": user is not None,
            }
        )


class _SmtpHandler(socketserver.StreamRequestHandler):
    server: _SmtpServer

    def _reply(self, line: str) -> None:
        self.wfile.write(line.encode("ascii") + b"\r\n")
        self.wfile.flush()

    def handle(self) -> None:
        tls, user = False, None
        sender, recipients = "", []
        self._reply(f"220 {HOSTNAME} fake ESMTP")
        while True:
            raw = self.rfile.readline(4096)
            if not raw:
                return
            verb, _, argument = raw.decode("utf-8", "replace").rstrip("\r\n").partition(" ")
            verb = verb.upper()
            if verb in {"EHLO", "HELO"}:
                self._reply(f"250-{HOSTNAME}")
                self._reply("250 AUTH PLAIN" if tls else "250 STARTTLS")
            elif verb == "STARTTLS" and not tls:
                self._reply("220 ready")
                try:
                    wrapped = self.server.context.wrap_socket(self.request, server_side=True)
                except (ssl.SSLError, OSError):
                    return
                self.request = self.connection = wrapped
                self.rfile, self.wfile = wrapped.makefile("rb"), wrapped.makefile("wb")
                tls = True
            elif verb == "AUTH" and tls:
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
                if not tls or user is None:
                    self._reply("530 authentication required")
                    continue
                sender, recipients = _path(argument), []
                self._reply("250 ok")
            elif verb == "RCPT":
                recipients.append(_path(argument))
                self._reply("250 ok")
            elif verb == "DATA":
                self._reply("354 go ahead")
                lines: list[bytes] = []
                while True:
                    line = self.rfile.readline(65536)
                    if not line or line == b".\r\n":
                        break
                    lines.append(line[1:] if line.startswith(b"..") else line)
                _record(sender, recipients, b"".join(lines), tls=tls, user=user)
                self._reply("250 queued")
            elif verb in {"RSET", "NOOP"}:
                self._reply("250 ok")
            elif verb == "QUIT":
                self._reply("221 bye")
                return
            else:
                self._reply("502 not implemented")


class _SmtpServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, context: ssl.SSLContext) -> None:
        super().__init__(("0.0.0.0", 2525), _SmtpHandler)  # noqa: S104 - container network only
        self.context = context


class _ControlHandler(BaseHTTPRequestHandler):
    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._json(200, {"status": "ok"})
        elif self.path == "/_control/messages":
            with _lock:
                self._json(200, {"messages": list(_messages)})
        else:
            self._json(404, {"error": "not_found"})

    def log_message(self, *_: object) -> None:
        pass  # the messages carry one-time links: never print them


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        context = _certificates(Path(directory))
        smtp = _SmtpServer(context)
        threading.Thread(target=smtp.serve_forever, daemon=True).start()
        ThreadingHTTPServer(("0.0.0.0", 8080), _ControlHandler).serve_forever()  # noqa: S104


if __name__ == "__main__":
    main()
