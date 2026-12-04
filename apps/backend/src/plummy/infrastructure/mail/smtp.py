"""``SmtpMailSender``: outgoing mail through the organization's SMTP relay (ADR-027 §1).

The connection follows the network policy of ADR-007 like ``SafeHttpClient`` does:

1. the relay is matched against the allowlist as ``smtp://host:port`` (STARTTLS) or ``smtps://host:port``
   (implicit TLS) with purpose ``mail``; without an entry only public addresses are allowed;
2. the host name is resolved **once** and every address is checked (metadata, link-local and the platform's
   own services are never reachable);
3. the socket is opened to the vetted IP, while TLS verifies the certificate against the configured host name.
   A relay name often resolves to several addresses and some of them may not answer (a filtered port, a dead
   node): the addresses are tried in parallel, each started 250 ms after the previous one (RFC 8305), and the
   first connection wins, so one silent address costs a quarter of a second, not a whole timeout.

TLS is mandatory: with ``starttls`` a server that does not offer ``STARTTLS`` is refused before ``AUTH`` and
before the message (no downgrade). Certificate checks cannot be disabled; ``ca_file`` only adds trusted CAs.
Nothing the server answers is logged or kept beyond its reply code: replies may echo addresses or credentials.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import smtplib
import socket
import ssl
import threading
from collections.abc import Sequence
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from typing import Final

from plummy.application.ports import MailDeliveryError, OutgoingMail, RelayConfig
from plummy.core.config import SmtpSecurity
from plummy.core.network.addresses import IPAddress
from plummy.core.network.errors import EgressDeniedError
from plummy.core.network.policy import EgressPolicy, EgressPurpose
from plummy.core.network.urls import MAIL_SCHEMES, EgressUrl, parse_egress_url
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import (
    DenialHook,
    EgressDenial,
    Resolver,
    SystemResolver,
    report_denial,
)

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS: Final = 30.0  # each SMTP command
CONNECT_TIMEOUT_SECONDS: Final = 10.0  # one TCP connection attempt
ATTEMPT_DELAY_SECONDS: Final = 0.25  # RFC 8305 "Connection Attempt Delay"


def connect_first(
    addresses: Sequence[IPAddress],
    port: int,
    *,
    timeout: float = CONNECT_TIMEOUT_SECONDS,
    attempt_delay: float = ATTEMPT_DELAY_SECONDS,
) -> socket.socket:
    """The first TCP connection to any of ``addresses`` (all of them already vetted by the network policy).

    The next attempt starts ``attempt_delay`` after the previous one or as soon as it fails; a connection that
    completes after the winner is closed at once. Raises ``OSError`` when every attempt failed."""
    if not addresses:
        raise OSError("no address to connect to")
    results: queue.Queue[socket.socket | None] = queue.Queue()
    lock = threading.Lock()
    finished = False

    def attempt(address: IPAddress) -> None:
        try:
            connection: socket.socket | None = socket.create_connection((str(address), port), timeout)
        except OSError:
            connection = None
        with lock:  # under the lock: the winner's cleanup below sees every connection queued before it
            if finished:
                if connection is not None:
                    connection.close()  # a slower attempt: the winner is already in use
                return
            results.put(connection)

    started = running = 0

    def start_next() -> None:
        nonlocal started, running
        threading.Thread(target=attempt, args=(addresses[started],), daemon=True).start()
        started += 1
        running += 1

    start_next()
    while running:
        wait = attempt_delay if started < len(addresses) else None
        try:
            connection = results.get(timeout=wait)
        except queue.Empty:
            start_next()  # the current attempts are slow: do not wait for their timeout
            continue
        running -= 1
        if connection is not None:
            with lock:
                finished = True
            # Attempts that connected in the meantime are already queued: close them.
            while True:
                try:
                    late = results.get_nowait()
                except queue.Empty:
                    break
                if late is not None:
                    late.close()
            return connection
        if started < len(addresses):
            start_next()
    raise OSError("no address answered")


class _PinnedSMTP(smtplib.SMTP):
    """``smtplib.SMTP`` to vetted IPs; ``self._host`` (the STARTTLS server name) stays the host name."""

    def __init__(
        self, addresses: Sequence[IPAddress], *, local_hostname: str, timeout: float, connect_timeout: float
    ) -> None:
        self._pinned, self._connect_timeout = addresses, connect_timeout
        super().__init__(local_hostname=local_hostname, timeout=timeout)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        raw = connect_first(self._pinned, port, timeout=self._connect_timeout)
        raw.settimeout(timeout)
        return raw


class _PinnedSMTPSSL(smtplib.SMTP_SSL):
    """Implicit TLS to vetted IPs; the certificate is checked against the host name."""

    def __init__(
        self,
        addresses: Sequence[IPAddress],
        *,
        local_hostname: str,
        timeout: float,
        connect_timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        self._pinned, self._connect_timeout = addresses, connect_timeout
        super().__init__(local_hostname=local_hostname, timeout=timeout, context=context)

    def _get_socket(self, host: str, port: int, timeout: float) -> ssl.SSLSocket:
        raw = connect_first(self._pinned, port, timeout=self._connect_timeout)
        raw.settimeout(timeout)
        try:
            return self.context.wrap_socket(raw, server_hostname=host)
        except BaseException:
            raw.close()
            raise


def tls_context(ca_file: Path | None) -> ssl.SSLContext:
    """System trust store (plus ``ca_file``), certificate and host name verification, TLS 1.2 or newer."""
    context = ssl.create_default_context()
    if ca_file is not None:
        context.load_verify_locations(cafile=str(ca_file))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def build_message(mail: OutgoingMail, *, sender: str) -> EmailMessage:
    """Headers are set through ``EmailMessage``: CR/LF in a value raises instead of injecting a header."""
    message = EmailMessage(policy=SMTP_POLICY)
    message["From"] = sender
    message["To"] = mail.to
    message["Subject"] = mail.subject
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=parseaddr(sender)[1].rpartition("@")[2] or None)
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(mail.text)
    return message


def _reply_error(code: int, reason: str = "rejected") -> MailDeliveryError:
    # RFC 5321: 4yz is a transient failure, 5yz a permanent one.
    return MailDeliveryError(reason, transient=400 <= code < 500, smtp_code=code)


class SmtpMailSender:
    def __init__(
        self,
        policy: EgressPolicy,
        *,
        host: str,
        port: int,
        security: SmtpSecurity,
        sender: str,
        local_hostname: str,
        username: str | None = None,
        password: SecretValue | None = None,
        ca_file: Path | None = None,
        resolver: Resolver | None = None,
        on_denied: DenialHook | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        connect_timeout: float = CONNECT_TIMEOUT_SECONDS,
    ) -> None:
        self._policy = policy
        self._host, self._port, self._security = host, port, security
        self._sender, self._local_hostname = sender, local_hostname
        self._username, self._password = username, password
        self._context = tls_context(ca_file)
        self._resolver = resolver or SystemResolver()
        self._on_denied = on_denied
        self._timeout, self._connect_timeout = timeout, connect_timeout

    @property
    def _scheme(self) -> str:
        return "smtps" if self._security is SmtpSecurity.TLS else "smtp"

    async def send(self, mail: OutgoingMail) -> None:
        message = build_message(mail, sender=self._sender)
        addresses = await self._vetted_addresses()
        await asyncio.to_thread(self._deliver, addresses, message)

    async def check(self) -> None:
        """Connect, negotiate TLS and authenticate without sending anything (``plummy.cli mail check``)."""
        addresses = await self._vetted_addresses()
        await asyncio.to_thread(self._deliver, addresses, None)

    async def _vetted_addresses(self) -> list[IPAddress]:
        url: EgressUrl | None = None
        rule_name: str | None = None
        try:
            host = f"[{self._host}]" if ":" in self._host else self._host
            url = parse_egress_url(f"{self._scheme}://{host}:{self._port}", schemes=MAIL_SCHEMES)
            rule = self._policy.rule_for(url, EgressPurpose.MAIL, None)
            rule_name = rule.entry
            if url.address is not None:
                return [url.address]
            try:
                async with asyncio.timeout(self._timeout):
                    addresses = await self._resolver.resolve(url.host, url.port)
            except (TimeoutError, OSError):
                raise MailDeliveryError("connection_failed", transient=True) from None
            if not addresses:
                raise MailDeliveryError("connection_failed", transient=True)
            self._policy.check_addresses(rule, addresses)
            return addresses
        except EgressDeniedError as exc:
            await report_denial(
                EgressDenial(
                    purpose=EgressPurpose.MAIL,
                    provider_type=None,
                    scheme=self._scheme,
                    host=url.host if url is not None else self._host,
                    port=self._port,
                    reason=exc.reason,
                    rule=rule_name,
                ),
                self._on_denied,
            )
            raise MailDeliveryError("egress_denied", transient=False) from None

    def _open(self, addresses: list[IPAddress]) -> smtplib.SMTP:
        if self._security is SmtpSecurity.TLS:
            client: smtplib.SMTP = _PinnedSMTPSSL(
                addresses,
                local_hostname=self._local_hostname,
                timeout=self._timeout,
                connect_timeout=self._connect_timeout,
                context=self._context,
            )
        else:
            client = _PinnedSMTP(
                addresses,
                local_hostname=self._local_hostname,
                timeout=self._timeout,
                connect_timeout=self._connect_timeout,
            )
        try:
            code, _ = client.connect(self._host, self._port)
        except BaseException:
            client.close()
            raise
        if code != 220:
            client.close()
            raise _reply_error(code)
        return client

    def _deliver(self, addresses: list[IPAddress], message: EmailMessage | None) -> None:
        client: smtplib.SMTP | None = None
        try:
            try:
                client = self._open(addresses)
            except ssl.SSLError:
                raise
            except (OSError, smtplib.SMTPServerDisconnected):
                raise MailDeliveryError("connection_failed", transient=True) from None
            self._session(client, message)
        except MailDeliveryError:
            raise
        except ssl.SSLError:
            # Certificate, host name or protocol: a configuration problem, not worth retrying.
            raise MailDeliveryError("tls_failed", transient=False) from None
        except smtplib.SMTPAuthenticationError as exc:
            raise MailDeliveryError("auth_failed", transient=False, smtp_code=exc.smtp_code) from None
        except smtplib.SMTPNotSupportedError:
            raise MailDeliveryError("auth_failed", transient=False) from None
        except smtplib.SMTPRecipientsRefused as exc:
            codes = [code for code, _ in exc.recipients.values()]
            raise _reply_error(codes[0] if codes else 550) from None
        except smtplib.SMTPResponseException as exc:
            raise _reply_error(exc.smtp_code) from None
        except (smtplib.SMTPException, OSError):
            raise MailDeliveryError("connection_failed", transient=True) from None
        finally:
            if client is not None:
                try:
                    client.quit()
                except (smtplib.SMTPException, OSError):
                    client.close()

    def _session(self, client: smtplib.SMTP, message: EmailMessage | None) -> None:
        client.ehlo()
        if self._security is SmtpSecurity.STARTTLS:
            if not client.has_extn("starttls"):
                # Never continue in plain text: that is exactly what a downgrade attack looks like.
                raise MailDeliveryError("starttls_unavailable", transient=False)
            client.starttls(context=self._context)
            client.ehlo()
        if self._username is not None and self._password is not None:
            client.login(self._username, self._password.reveal())
        if message is not None:
            client.send_message(message)


class SmtpMailSenderFactory:
    """``MailSenderFactory``: the adapter for whatever relay applies now (ADR-028 §1). The network policy,
    the extra CAs (``SMTP_CA_FILE``) and the denial hook are the instance's, whatever the source."""

    def __init__(
        self,
        policy: EgressPolicy,
        *,
        local_hostname: str,
        ca_file: Path | None = None,
        resolver: Resolver | None = None,
        on_denied: DenialHook | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._policy, self._local_hostname, self._ca_file = policy, local_hostname, ca_file
        self._resolver, self._on_denied, self._timeout = resolver, on_denied, timeout

    def create(self, config: RelayConfig) -> SmtpMailSender:
        return SmtpMailSender(
            self._policy,
            host=config.host,
            port=config.port,
            security=SmtpSecurity(config.security.value),
            sender=config.sender,
            local_hostname=self._local_hostname,
            username=config.username,
            password=config.password,
            ca_file=self._ca_file,
            resolver=self._resolver,
            on_denied=self._on_denied,
            timeout=self._timeout,
        )
