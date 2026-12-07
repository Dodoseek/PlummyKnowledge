"""Yandex ID OAuth and Yandex Disk REST API endpoints, and the mapping of Disk HTTP answers to typed connector
errors (ADR-040 §3, §6).

Yandex's own error text (``error``, ``description``, ``message``) may name files or paths: it is never read
into an error or a log. Only the HTTP status picks the error type.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

import httpx

from plummy.application.sources.ports import (
    ConnectorAccessTokenRejectedError,
    ConnectorError,
    ConnectorFileTooLargeError,
    ConnectorInvalidResponseError,
    ConnectorNotFoundError,
    ConnectorPermissionDeniedError,
    ConnectorQuotaExceededError,
    ConnectorRateLimitedError,
    ConnectorTransientError,
)
from plummy.core.instance_config import YandexDiskEndpoints
from plummy.core.network.policy import RedirectPolicy
from plummy.infrastructure.integrations.sources.connector_http import retry_after

PROVIDER_TYPE: Final = "yandex_disk"
DISK_READ_SCOPE: Final = "cloud_api:disk.read"
DISK_INFO_SCOPE: Final = "cloud_api:disk.info"
# Read the whole Disk (the folder is chosen in the picker) and its information (the fingerprint and account).
REQUESTED_SCOPES: Final = (DISK_READ_SCOPE, DISK_INFO_SCOPE)
REQUIRED_SCOPES: Final = (DISK_READ_SCOPE,)
AUTH_SCHEME: Final = "OAuth"  # ``Authorization: OAuth <token>`` (Disk REST API)
# Hosts a download link (``href`` of ``/resources/download``) may point at: the token goes there too, as the
# API documentation requires. Their redirects go to the storage hosts, without ``Authorization``.
LINK_HOSTS: Final = frozenset({"downloader.disk.yandex.ru", "downloader.dst.yandex.ru"})
STORAGE_HOSTS: Final = frozenset({"*.storage.yandex.net"})


@dataclass(frozen=True, slots=True)
class YandexEndpoints:
    auth_url: str = "https://oauth.yandex.ru/authorize"
    token_url: str = "https://oauth.yandex.ru/token"  # noqa: S105 - an endpoint, not a secret
    revoke_url: str = "https://oauth.yandex.ru/revoke_token"
    api_url: str = "https://cloud-api.yandex.net/v1/disk"
    # The fixed redirect URI of Yandex apps for API access: Yandex shows the code there (ADR-040 §1a).
    code_url: str = "https://oauth.yandex.ru/verification_code"
    link_hosts: frozenset[str] = LINK_HOSTS
    download_hosts: frozenset[str] = STORAGE_HOSTS
    # Test environments only (CONFIG_FILE outside production): links may point at the origin of ``api_url``.
    links_at_api_origin: bool = False

    @classmethod
    def from_config(cls, override: YandexDiskEndpoints | None) -> YandexEndpoints:
        if override is None:
            return cls()
        return cls(
            auth_url=override.auth_url,
            token_url=override.token_url,
            revoke_url=override.revoke_url,
            api_url=override.api_url.rstrip("/"),
            code_url=override.code_url,
            link_hosts=frozenset(),
            download_hosts=override.download_hosts,
            links_at_api_origin=True,
        )

    @property
    def redirects(self) -> RedirectPolicy:
        """Where a download link may redirect: another downloader or the storage (``https`` only)."""
        return RedirectPolicy(hosts=self.link_hosts | self.download_hosts)

    def allows_link(self, href: str) -> bool:
        """Whether a download link of the API may be requested (ADR-040 §3): ``https`` to a downloader host,
        or, in a test environment, the origin of ``api_url``. No user info, no other port."""
        try:
            parts = urlsplit(href)
            port = parts.port
        except ValueError:
            return False
        host = (parts.hostname or "").lower()
        if not host or parts.username is not None or parts.password is not None:
            return False
        if parts.scheme == "https" and host in self.link_hosts and port in (None, 443):
            return True
        if self.links_at_api_origin:
            api = urlsplit(self.api_url)
            return (parts.scheme, parts.netloc.lower()) == (api.scheme, api.netloc.lower())
        return False


def api_error(response: httpx.Response) -> ConnectorError:
    """A Disk API answer that is not a success, as a typed error."""
    status = response.status_code
    if status == 401:
        return ConnectorAccessTokenRejectedError()
    if status == 429:
        return ConnectorRateLimitedError(retry_after(response))
    if status == 403:
        return ConnectorPermissionDeniedError()
    if status == 404:
        return ConnectorNotFoundError()
    if status == 413:
        return ConnectorFileTooLargeError()
    if status == 507:
        return ConnectorQuotaExceededError()
    # 423: maintenance, the Disk is read-only for a while; 5xx and timeouts: worth retrying later
    if status >= 500 or status in (408, 423):
        return ConnectorTransientError(f"status {status}")
    return ConnectorInvalidResponseError(f"status {status}")
