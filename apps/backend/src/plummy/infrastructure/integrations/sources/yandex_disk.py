"""Yandex Disk REST API as a :class:`DataSourceConnector` (ADR-040 §3-§6). Plain HTTP through the shared
:class:`ConnectorTransport`; no SDK.

The API addresses resources by path only. Identifiers given out are opaque to the client:

- ``path:{base64url of the path}`` — a folder (and a file without ``resource_id``): its address;
- ``res:{resource_id}`` — a file: stable across renames and moves, so a rename only updates metadata. Its path
  travels in :attr:`RemoteItem.locator` for the download.

There is no change feed. The cursor is a fingerprint of the Disk (``rev:{revision}`` of ``GET /v1/disk``, or
``none`` when the API gives none): unchanged — nothing to do; changed — the cursor is refused and the sync
engine lists the folder in full, downloading only files whose checksum changed (ADR-040 §5).

A download link (``href`` of ``/resources/download``) is requested only when it points at a Yandex downloader
host over ``https`` (ADR-040 §3); its redirects go to the storage hosts without ``Authorization``.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any, Final

from plummy.application.sources.ports import (
    BrowseEntry,
    BrowseKind,
    BrowsePage,
    ChangesPage,
    ConnectorCapabilities,
    ConnectorCursorInvalidError,
    ConnectorFileTooLargeError,
    ConnectorInvalidResponseError,
    ConnectorNotFoundError,
    ConnectorPermissionDeniedError,
    RemoteItem,
    RemoteKind,
    RemotePage,
    SourceLocation,
)
from plummy.domain.knowledge import DataSourceType
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.sources.connector_http import ConnectorTransport, Sleep
from plummy.infrastructure.integrations.sources.yandex_common import (
    AUTH_SCHEME,
    PROVIDER_TYPE,
    YandexEndpoints,
    api_error,
)

ROOT_PATH: Final = "disk:/"
ROOT_NAME: Final = "Yandex Disk"
FOLDER_MIME: Final = "application/vnd.yandex.disk.folder"
OCTET_STREAM: Final = "application/octet-stream"
LIST_PAGE_SIZE: Final = 100
MAX_OFFSET: Final = 1_000_000
MAX_NAME_LENGTH: Final = 1024
MAX_PATH_LENGTH: Final = 4096
MAX_LINK_LENGTH: Final = 8192
MAX_ID_LENGTH: Final = 512  # the identifier check of the API (plausible_remote_id)
NO_FINGERPRINT: Final = "none"
_RESOURCE_ID: Final = re.compile(r"[A-Za-z0-9:_.-]{1,256}")
_MD5: Final = re.compile(r"[0-9a-f]{32}")
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_FINGERPRINT: Final = re.compile(r"rev:[0-9]{1,20}")
_OFFSET: Final = re.compile(r"[0-9]{1,7}")


# --- identifiers ------------------------------------------------------------------------------------------


def path_ref(path: str) -> str | None:
    """``path:{base64url}``, or ``None`` when the path is too long for an identifier."""
    encoded = base64.urlsafe_b64encode(path.encode("utf-8")).decode("ascii").rstrip("=")
    ref = f"path:{encoded}"
    return ref if len(ref) <= MAX_ID_LENGTH else None


def resource_ref(resource_id: str) -> str:
    return f"res:{resource_id}"


def parse_path_ref(value: str) -> str:
    """The Disk path of a ``path:`` identifier this adapter gave out; anything else is not found."""
    kind, _, encoded = value.partition(":")
    if kind != "path" or not encoded or len(value) > MAX_ID_LENGTH:
        raise ConnectorNotFoundError()
    try:
        path = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
    except (binascii.Error, ValueError):
        raise ConnectorNotFoundError() from None
    if not _valid_path(path):
        raise ConnectorNotFoundError()
    return path


def _valid_path(path: str) -> bool:
    return (
        path.startswith(ROOT_PATH)
        and len(path) <= MAX_PATH_LENGTH
        and path.isprintable()
        and "/../" not in f"{path}/"
    )


def _parent_path(path: str) -> str | None:
    if path == ROOT_PATH:
        return None
    head = path.rstrip("/").rsplit("/", 1)[0]
    return head + "/" if head == ROOT_PATH.rstrip("/") else head


# --- parsing ----------------------------------------------------------------------------------------------


def _string(data: Mapping[str, Any], key: str, limit: int) -> str:
    value = data.get(key)
    if not isinstance(value, str) or len(value) > limit:
        raise ConnectorInvalidResponseError(f"invalid {key}")
    return value


def _size(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    raise ConnectorInvalidResponseError("invalid size")


def _time(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConnectorInvalidResponseError("invalid modified")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ConnectorInvalidResponseError("invalid modified") from None
    if moment.tzinfo is None:
        raise ConnectorInvalidResponseError("invalid modified")
    return moment


def _revision(data: Mapping[str, Any]) -> str | None:
    """Changes exactly when the content does (ADR-040 §5): ``md5`` (documented), else ``sha256``."""
    for key, pattern in (("md5", _MD5), ("sha256", _SHA256)):
        value = data.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or pattern.fullmatch(value.lower()) is None:
            raise ConnectorInvalidResponseError(f"invalid {key}")
        return f"{key}:{value.lower()}"
    return None


def _mime(data: Mapping[str, Any]) -> str:
    value = data.get("mime_type")
    if isinstance(value, str) and 0 < len(value) <= 255 and value.isprintable():
        return value
    return OCTET_STREAM


def parse_resource(data: Any) -> RemoteItem:
    """A ``Resource`` of the Disk, checked field by field."""
    if not isinstance(data, dict):
        raise ConnectorInvalidResponseError("invalid resource")
    path = _string(data, "path", MAX_PATH_LENGTH)
    if not _valid_path(path):
        raise ConnectorInvalidResponseError("invalid path")
    kind_value = data.get("type")
    name = ROOT_NAME if path == ROOT_PATH else (_string(data, "name", MAX_NAME_LENGTH) or "(untitled)")
    parent = _parent_path(path)
    parent_ref = path_ref(parent) if parent is not None else None
    parents = (parent_ref,) if parent_ref is not None else ()
    resource_id = data.get("resource_id")
    if resource_id is not None and (
        not isinstance(resource_id, str) or _RESOURCE_ID.fullmatch(resource_id) is None
    ):
        raise ConnectorInvalidResponseError("invalid resource_id")
    own_path = path_ref(path)
    if kind_value == "dir":
        kind, mime, ident = RemoteKind.FOLDER, FOLDER_MIME, own_path
    elif kind_value == "file":
        kind, mime = RemoteKind.FILE, _mime(data)
        ident = resource_ref(resource_id) if resource_id is not None else own_path
    else:
        raise ConnectorInvalidResponseError("invalid type")
    if ident is None:  # a path too long for an identifier: listed, but neither opened nor taken in
        kind, ident = RemoteKind.UNSUPPORTED, resource_ref(resource_id or "unaddressable")
    is_file = kind is RemoteKind.FILE
    return RemoteItem(
        id=ident,
        name=name,
        kind=kind,
        mime_type=mime,
        parents=parents,
        trashed=False,  # trashed resources live under trash:/, never in /resources
        size=_size(data.get("size")) if is_file else None,
        revision=_revision(data) if is_file else None,
        modified_at=_time(data.get("modified")),
        drive_id=None,
        filename=name,
        content_type=mime,
        locator=path,
    )


# --- the connector ----------------------------------------------------------------------------------------


class YandexDiskConnector:
    def __init__(
        self,
        http: SafeHttpClient,
        endpoints: YandexEndpoints | None = None,
        *,
        max_attempts: int = 5,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._endpoints = endpoints or YandexEndpoints()
        self._transport = ConnectorTransport(
            http,
            provider_type=PROVIDER_TYPE,
            api_error=api_error,
            max_attempts=max_attempts,
            sleep=sleep,
            auth_scheme=AUTH_SCHEME,
        )

    @property
    def source_type(self) -> DataSourceType:
        return DataSourceType.YANDEX_DISK

    def capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(incremental_changes=False, folder_picker=True, revoke=True, exports={})

    async def _get(self, access_token: SecretValue, path: str, params: Mapping[str, str]) -> dict[str, Any]:
        return await self._transport.get_json(access_token, f"{self._endpoints.api_url}{path}", params)

    # --- reading ----------------------------------------------------------------------------------------

    async def browse(
        self, access_token: SecretValue, parent_id: str | None, *, page_token: str | None
    ) -> BrowsePage:
        if parent_id is None:  # the whole Disk: opened, or chosen as the folder
            root = path_ref(ROOT_PATH)
            assert root is not None  # noqa: S101 - a short constant
            return BrowsePage((BrowseEntry(root, ROOT_NAME, BrowseKind.DRIVE),), None)
        page = await self.list_children(access_token, parent_id, page_token=page_token)
        entries = tuple(
            BrowseEntry(item.id, item.name, BrowseKind.FOLDER)
            for item in page.items
            if item.kind is RemoteKind.FOLDER
        )
        return BrowsePage(entries, page.next_page_token)

    async def get_item(self, access_token: SecretValue, item_id: str) -> RemoteItem:
        path = parse_path_ref(item_id)  # ``res:`` identifiers are not addresses: not found
        return parse_resource(await self._get(access_token, "/resources", {"path": path, "limit": "0"}))

    async def list_children(
        self, access_token: SecretValue, folder_id: str, *, page_token: str | None
    ) -> RemotePage:
        path = parse_path_ref(folder_id)
        offset = 0
        if page_token is not None:
            if _OFFSET.fullmatch(page_token) is None or int(page_token) > MAX_OFFSET:
                raise ConnectorInvalidResponseError("invalid page token")
            offset = int(page_token)
        data = await self._get(
            access_token,
            "/resources",
            {"path": path, "limit": str(LIST_PAGE_SIZE), "offset": str(offset), "sort": "name"},
        )
        if data.get("type") != "dir":
            raise ConnectorNotFoundError()  # a file has no children
        embedded = data.get("_embedded")
        if not isinstance(embedded, dict):
            raise ConnectorInvalidResponseError("invalid _embedded")
        raw_items = embedded.get("items", [])
        total = embedded.get("total")
        if not isinstance(raw_items, list) or len(raw_items) > LIST_PAGE_SIZE:
            raise ConnectorInvalidResponseError("invalid items")
        if not isinstance(total, int) or isinstance(total, bool) or total < 0:
            raise ConnectorInvalidResponseError("invalid total")
        items = tuple(parse_resource(raw) for raw in raw_items)
        following = offset + len(items)
        more = bool(items) and following < total and following <= MAX_OFFSET
        return RemotePage(items, str(following) if more else None)

    # --- the fingerprint instead of a change feed ---------------------------------------------------------

    async def _fingerprint(self, access_token: SecretValue) -> str:
        try:
            data = await self._get(access_token, "", {})
        except ConnectorPermissionDeniedError:
            return NO_FINGERPRINT  # without the Disk information right: a full listing every time
        revision = data.get("revision")
        if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0:
            fingerprint = f"rev:{revision}"
            if _FINGERPRINT.fullmatch(fingerprint):
                return fingerprint
        return NO_FINGERPRINT

    async def start_cursor(self, access_token: SecretValue, location: SourceLocation) -> str:
        del location  # the fingerprint covers the whole Disk
        return await self._fingerprint(access_token)

    async def get_changes(
        self, access_token: SecretValue, location: SourceLocation, cursor: str
    ) -> ChangesPage:
        """Nothing when the Disk is unchanged; otherwise the cursor is refused: a full listing follows."""
        del location
        if cursor == NO_FINGERPRINT or _FINGERPRINT.fullmatch(cursor) is None:
            raise ConnectorCursorInvalidError()
        if await self._fingerprint(access_token) != cursor:
            raise ConnectorCursorInvalidError()
        return ChangesPage((), cursor, finished=True)

    # --- downloading ------------------------------------------------------------------------------------

    async def download(
        self, access_token: SecretValue, item: RemoteItem, *, max_bytes: int
    ) -> AsyncIterator[bytes]:
        if item.kind is not RemoteKind.FILE or item.locator is None:
            raise ValueError("only files with a path can be downloaded")
        if item.size is not None and item.size > max_bytes:
            raise ConnectorFileTooLargeError()
        if not _valid_path(item.locator):
            raise ConnectorNotFoundError()
        link = await self._get(access_token, "/resources/download", {"path": item.locator})
        href, method = link.get("href"), link.get("method", "GET")
        if (
            not isinstance(href, str)
            or len(href) > MAX_LINK_LENGTH
            or method != "GET"
            or link.get("templated") is True
            or not self._endpoints.allows_link(href)
        ):
            raise ConnectorInvalidResponseError("download link outside the downloader hosts")
        # The link carries its own short-lived grant in the query: kept as it is and never logged.
        async for chunk in self._transport.download(
            access_token, href, None, max_bytes=max_bytes, redirects=self._endpoints.redirects
        ):
            yield chunk
