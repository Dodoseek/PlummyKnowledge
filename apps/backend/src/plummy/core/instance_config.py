"""Instance configuration file (``CONFIG_FILE``, TOML): settings that are too structured for environment
variables. Like all Instance Settings it is read at startup and never changed through the API (ADR-006).

The outbound network allowlist (ADR-007) and, outside production only, the endpoints of the Google Drive and
Microsoft 365 and Yandex Disk connectors (ADR-020 §2, ADR-021 §2, ADR-040 §3, for end-to-end tests with fake
servers)::

    [[network.allowlist]]
    name           = "local-ollama"
    url            = "http://ollama:11434"
    purposes       = ["llm", "embedding"]
    provider_types = ["ollama"]                 # optional
    allowed_cidrs  = ["172.30.10.0/24"]         # required unless the address is public

    [[network.allowlist]]                       # an internal SMTP relay (ADR-027): smtp:// (STARTTLS) or
    name           = "mail-relay"               # smtps:// (implicit TLS), purposes = ["mail"] only
    url            = "smtp://relay.corp.example:587"
    purposes       = ["mail"]
    allowed_cidrs  = ["10.20.0.0/24"]

    [connectors.google_drive]                   # rejected at startup when APP_ENV=production
    auth_url       = "http://fake-google:8080/o/oauth2/v2/auth"
    token_url      = "http://fake-google:8080/token"
    revoke_url     = "http://fake-google:8080/revoke"
    api_url        = "http://fake-google:8080"
    download_hosts = []                         # hosts a download may redirect to (https only)

    [connectors.microsoft_365]                  # the same rules (ADR-021 §2); Microsoft has no revoke_url
    auth_url       = "http://fake-microsoft:8080/tenant/oauth2/v2.0/authorize"
    token_url      = "http://fake-microsoft:8080/tenant/oauth2/v2.0/token"
    api_url        = "http://fake-microsoft:8080/v1.0"
    download_hosts = []

    [connectors.yandex_disk]                    # ADR-040 §3; download links may also point at the origin
    auth_url       = "http://fake-yandex:8080/authorize"     # of api_url
    token_url      = "http://fake-yandex:8080/token"
    revoke_url     = "http://fake-yandex:8080/revoke_token"
    api_url        = "http://fake-yandex:8080/v1/disk"
    code_url       = "http://fake-yandex:8080/verification_code"  # the page with the code (§1a)
    download_hosts = []
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import ip_network
from pathlib import Path
from typing import Any, Final

from plummy.core.config import ConfigurationError
from plummy.core.network.addresses import IPAddress, IPNetwork, is_public, overlaps_never
from plummy.core.network.errors import EgressDeniedError
from plummy.core.network.policy import AllowlistEntry, EgressPolicy, EgressPurpose, RedirectPolicy
from plummy.core.network.urls import ALLOWED_SCHEMES, MAIL_SCHEMES, parse_egress_url
from plummy.domain.ai import ProviderType
from plummy.domain.knowledge import DataSourceType

MAX_CONFIG_FILE_BYTES: Final = 256 * 1024
_NAME_RE: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_ENTRY_KEYS: Final = frozenset({"name", "url", "purposes", "provider_types", "allowed_cidrs"})


@dataclass(frozen=True, slots=True)
class GoogleDriveEndpoints:
    """Replacement Google endpoints (test environments only); every URL still passes the network policy."""

    auth_url: str
    token_url: str
    revoke_url: str
    api_url: str
    download_hosts: frozenset[str]


@dataclass(frozen=True, slots=True)
class Microsoft365Endpoints:
    """Replacement Microsoft endpoints (test environments only, ADR-021 §2); no revoke endpoint exists."""

    auth_url: str
    token_url: str
    api_url: str
    download_hosts: frozenset[str]


@dataclass(frozen=True, slots=True)
class YandexDiskEndpoints:
    """Replacement Yandex endpoints (test environments only, ADR-040 §3). Download links may then point at the
    origin of ``api_url`` too."""

    auth_url: str
    token_url: str
    revoke_url: str
    api_url: str
    code_url: str  # the page that shows the authorization code (ADR-040 §1a)
    download_hosts: frozenset[str]


@dataclass(frozen=True, slots=True)
class InstanceConfig:
    allowlist: tuple[AllowlistEntry, ...] = ()
    google_drive: GoogleDriveEndpoints | None = None
    microsoft_365: Microsoft365Endpoints | None = None
    yandex_disk: YandexDiskEndpoints | None = None


def _fail(message: str) -> ConfigurationError:
    return ConfigurationError(f"Invalid configuration: CONFIG_FILE: {message}")


def _string_list(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _fail(f"{where} must be a list of strings")
    if len(set(value)) != len(value):
        raise _fail(f"{where} has duplicates")
    return value


def _parse_entry(raw: Any, index: int) -> AllowlistEntry:
    where = f"network.allowlist[{index}]"
    if not isinstance(raw, dict):
        raise _fail(f"{where} must be a table")
    unknown = set(raw) - _ENTRY_KEYS
    if unknown:
        raise _fail(f"{where} has unknown keys: {', '.join(sorted(unknown))}")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise _fail(f"{where}.name must be 1-64 characters of [a-z0-9_-]")
    where = f"network.allowlist '{name}'"
    url_text = raw.get("url")
    if not isinstance(url_text, str):
        raise _fail(f"{where}: url is required")
    try:
        url = parse_egress_url(url_text, schemes=ALLOWED_SCHEMES | MAIL_SCHEMES)
    except EgressDeniedError as exc:
        raise _fail(f"{where}: url: {exc}") from None
    if "?" in url_text:
        raise _fail(f"{where}: url must not have a query")

    purposes_raw = _string_list(raw.get("purposes"), f"{where}: purposes")
    if not purposes_raw:
        raise _fail(f"{where}: purposes must not be empty")
    try:
        purposes = frozenset(EgressPurpose(item) for item in purposes_raw)
    except ValueError:
        raise _fail(f"{where}: purposes must be from {sorted(p.value for p in EgressPurpose)}") from None
    is_mail = url.scheme in MAIL_SCHEMES
    if is_mail != (EgressPurpose.MAIL in purposes) or (is_mail and len(purposes) != 1):
        raise _fail(f'{where}: smtp:// and smtps:// urls go with purposes = ["mail"] only, and only them')
    if is_mail and "provider_types" in raw:
        raise _fail(f"{where}: a mail relay has no provider_types")

    provider_types: frozenset[str] | None = None
    if "provider_types" in raw:
        types = _string_list(raw["provider_types"], f"{where}: provider_types")
        # AI provider types for llm/embedding entries, external source types for connector entries,
        # "oidc" for the identity provider of the sign-in (ADR-026).
        known = (
            {item.value for item in ProviderType}
            | {item.value for item in DataSourceType if item is not DataSourceType.UPLOAD}
            | {"oidc"}
        )
        if not types or set(types) - known:
            raise _fail(f"{where}: provider_types must be a non-empty subset of {sorted(known)}")
        provider_types = frozenset(types)

    cidrs: list[IPNetwork] = []
    for text in _string_list(raw.get("allowed_cidrs", []), f"{where}: allowed_cidrs"):
        try:
            network = ip_network(text, strict=True)
        except ValueError:
            raise _fail(f"{where}: invalid CIDR {text!r} (host bits must be zero)") from None
        if overlaps_never(network):
            raise _fail(f"{where}: {text} overlaps link-local, metadata, multicast or unspecified addresses")
        cidrs.append(network)

    if (
        url.address is not None
        and not is_public(url.address)
        and not any(url.address.version == net.version and url.address in net for net in cidrs)
    ):
        raise _fail(f"{where}: allowed_cidrs must contain the internal address of the url")
    return AllowlistEntry(
        name=name, url=url, purposes=purposes, provider_types=provider_types, allowed_cidrs=tuple(cidrs)
    )


_GOOGLE_KEYS: Final = ("auth_url", "token_url", "revoke_url", "api_url", "download_hosts")
_MICROSOFT_KEYS: Final = ("auth_url", "token_url", "api_url", "download_hosts")
_YANDEX_KEYS: Final = ("auth_url", "token_url", "revoke_url", "api_url", "code_url", "download_hosts")
_CONNECTOR_SECTIONS: Final = ("google_drive", "microsoft_365", "yandex_disk")


def _parse_endpoints(raw: Any, where: str, keys: tuple[str, ...]) -> tuple[dict[str, str], frozenset[str]]:
    """The URLs of a ``[connectors.<type>]`` section (``keys`` ends with ``download_hosts``)."""
    if not isinstance(raw, dict) or set(raw) != set(keys):
        raise _fail(f"[{where}] must have exactly: {', '.join(keys)}")
    urls: dict[str, str] = {}
    for key in keys[:-1]:
        value = raw[key]
        if not isinstance(value, str):
            raise _fail(f"{where}.{key} must be a string")
        try:
            parse_egress_url(value)
        except EgressDeniedError:
            raise _fail(f"{where}.{key} is not a valid http(s) URL") from None
        urls[key] = value
    hosts = frozenset(_string_list(raw["download_hosts"], f"{where}.download_hosts"))
    try:
        RedirectPolicy(hosts=hosts)
    except ValueError:
        raise _fail(f"{where}.download_hosts must be host names or *.suffix patterns") from None
    return urls, hosts


def _parse_google_drive(raw: Any) -> GoogleDriveEndpoints:
    urls, hosts = _parse_endpoints(raw, "connectors.google_drive", _GOOGLE_KEYS)
    return GoogleDriveEndpoints(download_hosts=hosts, **urls)


def _parse_microsoft_365(raw: Any) -> Microsoft365Endpoints:
    urls, hosts = _parse_endpoints(raw, "connectors.microsoft_365", _MICROSOFT_KEYS)
    return Microsoft365Endpoints(download_hosts=hosts, **urls)


def _parse_yandex_disk(raw: Any) -> YandexDiskEndpoints:
    urls, hosts = _parse_endpoints(raw, "connectors.yandex_disk", _YANDEX_KEYS)
    return YandexDiskEndpoints(download_hosts=hosts, **urls)


def parse_instance_config(data: bytes) -> InstanceConfig:
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise _fail(f"not valid TOML ({exc})") from None
    unknown = set(document) - {"network", "connectors"}
    if unknown:
        raise _fail(f"unknown sections: {', '.join(sorted(unknown))}")
    network = document.get("network", {})
    if not isinstance(network, dict) or set(network) - {"allowlist"}:
        raise _fail("[network] may contain only 'allowlist'")
    entries_raw = network.get("allowlist", [])
    if not isinstance(entries_raw, list):
        raise _fail("network.allowlist must be an array of tables")
    entries = tuple(_parse_entry(raw, index) for index, raw in enumerate(entries_raw))
    names = [entry.name for entry in entries]
    if len(set(names)) != len(names):
        raise _fail("network.allowlist names must be unique")
    connectors = document.get("connectors", {})
    if not isinstance(connectors, dict) or set(connectors) - set(_CONNECTOR_SECTIONS):
        raise _fail("[connectors] may contain only 'google_drive', 'microsoft_365' and 'yandex_disk'")
    google_drive = _parse_google_drive(connectors["google_drive"]) if "google_drive" in connectors else None
    microsoft = _parse_microsoft_365(connectors["microsoft_365"]) if "microsoft_365" in connectors else None
    yandex = _parse_yandex_disk(connectors["yandex_disk"]) if "yandex_disk" in connectors else None
    return InstanceConfig(
        allowlist=entries, google_drive=google_drive, microsoft_365=microsoft, yandex_disk=yandex
    )


def load_instance_config(path: Path | None) -> InstanceConfig:
    if path is None:
        return InstanceConfig()
    try:
        if path.stat().st_size > MAX_CONFIG_FILE_BYTES:
            raise _fail(f"{path} is larger than {MAX_CONFIG_FILE_BYTES} bytes")
        data = path.read_bytes()
    except OSError as exc:
        raise _fail(f"cannot read {path}: {exc.strerror or type(exc).__name__}") from None
    return parse_instance_config(data)


def build_egress_policy(
    config: InstanceConfig, platform_addresses: Iterable[tuple[str, IPAddress]] = ()
) -> EgressPolicy:
    """The policy for this process. An allowlist CIDR that contains an address of the platform's own services
    (PostgreSQL, Redis, storage) is a configuration error (ADR-007 §3)."""
    forbidden: set[IPAddress] = set()
    for service, address in platform_addresses:
        forbidden.add(address)
        for entry in config.allowlist:
            if any(address.version == net.version and address in net for net in entry.allowed_cidrs):
                raise _fail(f"network.allowlist '{entry.name}' includes the address of {service}")
    return EgressPolicy(allowlist=config.allowlist, forbidden_addresses=frozenset(forbidden))
