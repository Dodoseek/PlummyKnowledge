"""Adapters of a source type for one OAuth client (ADR-034): Google Drive, Microsoft 365 and Yandex Disk.

Provider addresses are fixed in code; ``CONFIG_FILE`` may replace them outside production only (ADR-020 §2,
ADR-021 §2, ADR-040 §3). Everything goes through ``SafeHttpClient`` and its network policy.
"""

from __future__ import annotations

from plummy.application.sources.ports import DataSourceConnector, OAuthClient, OAuthClientConfig
from plummy.core.instance_config import GoogleDriveEndpoints, Microsoft365Endpoints, YandexDiskEndpoints
from plummy.domain.knowledge import DataSourceType
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.sources.google_common import GoogleEndpoints
from plummy.infrastructure.integrations.sources.google_drive import GoogleDriveConnector
from plummy.infrastructure.integrations.sources.google_oauth import GoogleOAuthClient
from plummy.infrastructure.integrations.sources.microsoft_common import MicrosoftEndpoints
from plummy.infrastructure.integrations.sources.microsoft_graph import MicrosoftGraphConnector
from plummy.infrastructure.integrations.sources.microsoft_oauth import MicrosoftOAuthClient
from plummy.infrastructure.integrations.sources.yandex_common import YandexEndpoints
from plummy.infrastructure.integrations.sources.yandex_disk import YandexDiskConnector
from plummy.infrastructure.integrations.sources.yandex_oauth import YandexOAuthClient


class UnsupportedSourceTypeError(ValueError):
    """No adapters for this source type."""


class HttpSourceProviderFactory:
    def __init__(
        self,
        http: SafeHttpClient,
        *,
        google_drive: GoogleDriveEndpoints | None,
        microsoft_365: Microsoft365Endpoints | None,
        yandex_disk: YandexDiskEndpoints | None = None,
        max_attempts: int,
    ) -> None:
        self._http, self._max_attempts = http, max_attempts
        self._google = GoogleEndpoints.from_config(google_drive)
        self._microsoft_override = microsoft_365
        self._yandex = YandexEndpoints.from_config(yandex_disk)

    def _microsoft(self, config: OAuthClientConfig) -> MicrosoftEndpoints:
        if config.tenant_id is None:
            raise UnsupportedSourceTypeError("Microsoft 365 needs a tenant")
        return MicrosoftEndpoints.for_tenant(config.tenant_id, self._microsoft_override)

    def oauth_client(self, config: OAuthClientConfig) -> OAuthClient:
        if config.source_type is DataSourceType.GOOGLE_DRIVE:
            return GoogleOAuthClient(
                self._http,
                client_id=config.client_id,
                client_secret=config.client_secret,
                endpoints=self._google,
            )
        if config.source_type is DataSourceType.MICROSOFT_365:
            return MicrosoftOAuthClient(
                self._http,
                client_id=config.client_id,
                client_secret=config.client_secret,
                endpoints=self._microsoft(config),
            )
        if config.source_type is DataSourceType.YANDEX_DISK:
            return YandexOAuthClient(
                self._http,
                client_id=config.client_id,
                client_secret=config.client_secret,
                endpoints=self._yandex,
            )
        raise UnsupportedSourceTypeError(config.source_type.value)

    def connector(self, config: OAuthClientConfig) -> DataSourceConnector:
        if config.source_type is DataSourceType.GOOGLE_DRIVE:
            return GoogleDriveConnector(self._http, self._google, max_attempts=self._max_attempts)
        if config.source_type is DataSourceType.MICROSOFT_365:
            return MicrosoftGraphConnector(
                self._http, self._microsoft(config), max_attempts=self._max_attempts
            )
        if config.source_type is DataSourceType.YANDEX_DISK:
            return YandexDiskConnector(self._http, self._yandex, max_attempts=self._max_attempts)
        raise UnsupportedSourceTypeError(config.source_type.value)
