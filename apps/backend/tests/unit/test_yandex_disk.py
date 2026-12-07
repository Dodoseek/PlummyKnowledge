"""The Yandex Disk connector (ADR-040 §3-§6) against a fake Disk API on loopback, through the real
``SafeHttpClient`` and network policy: identifiers, the picker, listing, the fingerprint cursor, downloads and
the mapping of Disk answers to typed errors."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import pytest

from plummy.application.sources.ports import (
    BrowseKind,
    ConnectorAccessTokenRejectedError,
    ConnectorCursorInvalidError,
    ConnectorEgressDeniedError,
    ConnectorFileTooLargeError,
    ConnectorInvalidResponseError,
    ConnectorNotFoundError,
    ConnectorPermissionDeniedError,
    ConnectorRateLimitedError,
    RemoteKind,
    SourceLocation,
)
from plummy.core.instance_config import build_egress_policy, parse_instance_config
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.sources.yandex_common import YandexEndpoints
from plummy.infrastructure.integrations.sources.yandex_disk import (
    ROOT_NAME,
    YandexDiskConnector,
    parse_path_ref,
    parse_resource,
    path_ref,
    resource_ref,
)
from tests.fake_http import FakeHttpServer, Reply, serve
from tests.fake_yandex import FakeYandex, connector_config

TOKEN = "y0_access-test-token"
ACCESS = SecretValue(TOKEN)
ROOT_REF = path_ref("disk:/")
LOCATION = SourceLocation(folder_id=str(ROOT_REF))


@dataclass
class Disk:
    yandex: FakeYandex
    server: FakeHttpServer
    connector: YandexDiskConnector
    sleeps: list[float]

    def api_requests(self) -> list[Any]:
        return [request for request in self.server.requests if request.target.startswith("/v1/disk")]


@asynccontextmanager
async def disk(*, max_attempts: int = 5, **fake: Any) -> AsyncIterator[Disk]:
    yandex = FakeYandex(**fake)
    yandex.access_tokens[TOKEN] = "device-1234"
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    async with serve(yandex.handle) as server:
        config = parse_instance_config(connector_config(server.port).encode())
        http = SafeHttpClient(build_egress_policy(config))
        endpoints = YandexEndpoints.from_config(config.yandex_disk)
        connector = YandexDiskConnector(http, endpoints, max_attempts=max_attempts, sleep=sleep)
        try:
            yield Disk(yandex, server, connector, sleeps)
        finally:
            await http.aclose()


async def _read(stream: AsyncIterator[bytes]) -> bytes:
    return b"".join([chunk async for chunk in stream])


def _ref(path: str) -> str:
    ref = path_ref(path)
    assert ref is not None
    return ref


# --- identifiers and parsing ----------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["disk:/", "disk:/Документы", "disk:/a b/c,d!e/ф.pdf", "disk:/x" * 40])
def test_path_identifiers_round_trip(path: str) -> None:
    ref = _ref(path)
    assert ref.startswith("path:")
    assert parse_path_ref(ref) == path
    assert all(char.isalnum() or char in "_-:" for char in ref)  # passes the API identifier check


def test_a_path_too_long_for_an_identifier_has_none() -> None:
    assert path_ref("disk:/" + "ж" * 300) is None


@pytest.mark.parametrize(
    "value",
    [
        "res:1130000001:abc",
        "path:",
        "path:!!!",
        f"path:{_ref('disk:/')[5:]}==x",
        "item:drive:1",
        _ref("trash:/x").replace("path", "path"),  # a path outside the Disk
        _ref("app:/x"),
        _ref("disk:/a\nb"),
        "path:" + "A" * 600,
    ],
)
def test_foreign_identifiers_are_not_found(value: str) -> None:
    with pytest.raises(ConnectorNotFoundError):
        parse_path_ref(value)


def test_trash_and_app_paths_have_no_identifier_check_bypass() -> None:
    assert path_ref("trash:/x") is not None  # encodable, but never parsed back as an address
    with pytest.raises(ConnectorNotFoundError):
        parse_path_ref(_ref("trash:/x"))


def _file(**fields: Any) -> dict[str, Any]:
    return {
        "type": "file",
        "name": "a.txt",
        "path": "disk:/Docs/a.txt",
        "resource_id": "1130000001:abcdef",
        "md5": "0cc175b9c0f1b6a831c399e269772661",
        "sha256": "ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb",
        "size": 1,
        "mime_type": "text/plain",
        "modified": "2026-12-01T10:00:00+00:00",
    } | fields


def test_a_file_is_known_by_its_resource_id_and_addressed_by_its_path() -> None:
    item = parse_resource(_file())
    assert item.id == resource_ref("1130000001:abcdef")
    assert item.kind is RemoteKind.FILE
    assert item.locator == "disk:/Docs/a.txt"
    assert item.parents == (_ref("disk:/Docs"),)
    assert item.revision == "md5:0cc175b9c0f1b6a831c399e269772661"
    assert (item.size, item.mime_type, item.filename) == (1, "text/plain", "a.txt")
    assert item.modified_at is not None


def test_without_md5_the_revision_is_sha256_then_none() -> None:
    assert parse_resource(_file(md5=None)).revision is not None
    assert str(parse_resource(_file(md5=None)).revision).startswith("sha256:")
    assert parse_resource(_file(md5=None, sha256=None)).revision is None


def test_without_resource_id_a_file_is_known_by_its_path() -> None:
    item = parse_resource(_file(resource_id=None))
    assert item.id == _ref("disk:/Docs/a.txt")


def test_a_folder_and_the_root() -> None:
    folder = parse_resource({"type": "dir", "name": "Docs", "path": "disk:/Docs"})
    assert (folder.id, folder.kind, folder.parents) == (_ref("disk:/Docs"), RemoteKind.FOLDER, (ROOT_REF,))
    root = parse_resource({"type": "dir", "name": "disk", "path": "disk:/"})
    assert (root.name, root.parents) == (ROOT_NAME, ())


def test_an_unknown_mime_type_is_octet_stream() -> None:
    assert parse_resource(_file(mime_type=None)).mime_type == "application/octet-stream"
    assert parse_resource(_file(mime_type="x" * 300)).mime_type == "application/octet-stream"


def test_a_folder_too_deep_for_an_identifier_is_unsupported() -> None:
    deep = "disk:/" + "ж" * 300
    item = parse_resource({"type": "dir", "name": "ж" * 300, "path": deep})
    assert item.kind is RemoteKind.UNSUPPORTED


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        _file(type="link"),
        _file(path="trash:/a.txt"),
        _file(path=5),
        _file(name=None),
        _file(resource_id="bad id"),
        _file(md5="nothex"),
        _file(sha256="12", md5=None),
        _file(size=-1),
        _file(size="1"),
        _file(modified="yesterday"),
        _file(modified="2026-12-01T10:00:00"),
    ],
)
def test_malformed_resources_are_refused(raw: Any) -> None:
    with pytest.raises(ConnectorInvalidResponseError):
        parse_resource(raw)


# --- the picker and listing -----------------------------------------------------------------------------


async def test_the_top_level_is_the_whole_disk_without_a_request() -> None:
    async with disk() as d:
        page = await d.connector.browse(ACCESS, None, page_token=None)
        assert [(e.id, e.name, e.kind) for e in page.entries] == [(ROOT_REF, ROOT_NAME, BrowseKind.DRIVE)]
        assert d.api_requests() == []


async def test_the_picker_shows_folders_only_and_pages_by_offset() -> None:
    async with disk(page_size=2) as d:
        for name in ("A", "B", "C"):
            d.yandex.folder(name)
        d.yandex.file("note.txt", b"x")
        first = await d.connector.browse(ACCESS, ROOT_REF, page_token=None)
        assert [entry.name for entry in first.entries] == ["A", "B"]
        assert first.next_page_token == "2"
        second = await d.connector.browse(ACCESS, ROOT_REF, page_token=first.next_page_token)
        assert [entry.name for entry in second.entries] == ["C"]  # and the file, not shown
        assert second.next_page_token is None
        assert all(entry.kind is BrowseKind.FOLDER for entry in first.entries + second.entries)


async def test_get_item_of_a_folder_and_the_root() -> None:
    async with disk() as d:
        docs = d.yandex.folder("Документы")
        item = await d.connector.get_item(ACCESS, _ref(docs))
        assert (item.name, item.kind) == ("Документы", RemoteKind.FOLDER)
        root = await d.connector.get_item(ACCESS, str(ROOT_REF))
        assert root.name == ROOT_NAME
        query = d.api_requests()[0].target
        assert "limit=0" in query


async def test_unknown_folders_and_resource_ids_are_not_found() -> None:
    async with disk() as d:
        with pytest.raises(ConnectorNotFoundError):
            await d.connector.get_item(ACCESS, _ref("disk:/missing"))
        before = len(d.api_requests())
        with pytest.raises(ConnectorNotFoundError):
            await d.connector.get_item(ACCESS, resource_ref("1130000001:abc"))
        with pytest.raises(ConnectorNotFoundError):
            await d.connector.list_children(ACCESS, "item:drive:1", page_token=None)
        assert len(d.api_requests()) == before  # no request for an identifier that is not an address


async def test_a_file_has_no_children() -> None:
    async with disk() as d:
        path = d.yandex.file("a.txt", b"a")
        with pytest.raises(ConnectorNotFoundError):
            await d.connector.list_children(ACCESS, _ref(path), page_token=None)


async def test_listing_pages_through_children_with_folders_first() -> None:
    async with disk(page_size=2) as d:
        docs = d.yandex.folder("Docs")
        d.yandex.file("b.txt", b"b", parent=docs)
        d.yandex.file("a.txt", b"a", parent=docs)
        d.yandex.folder("Sub", parent=docs)
        first = await d.connector.list_children(ACCESS, _ref(docs), page_token=None)
        second = await d.connector.list_children(ACCESS, _ref(docs), page_token=first.next_page_token)
        names = [item.name for item in first.items + second.items]
        assert names == ["Sub", "a.txt", "b.txt"]
        assert second.next_page_token is None


@pytest.mark.parametrize("token", ["-1", "abc", "99999999", "1 2"])
async def test_forged_page_tokens_are_refused_without_a_request(token: str) -> None:
    async with disk() as d:
        with pytest.raises(ConnectorInvalidResponseError):
            await d.connector.list_children(ACCESS, str(ROOT_REF), page_token=token)
        assert d.api_requests() == []


@pytest.mark.parametrize(
    "body",
    [
        {"type": "dir", "path": "disk:/", "name": "disk"},
        {"type": "dir", "path": "disk:/", "name": "disk", "_embedded": {"items": "x", "total": 1}},
        {"type": "dir", "path": "disk:/", "name": "disk", "_embedded": {"items": [], "total": "1"}},
        {"type": "dir", "path": "disk:/", "name": "disk", "_embedded": {"items": [{}] * 101, "total": 101}},
    ],
)
async def test_malformed_listings_are_refused(body: dict[str, Any]) -> None:
    async with disk() as d:
        d.yandex.api_failures.append(Reply.json(body))
        with pytest.raises(ConnectorInvalidResponseError):
            await d.connector.list_children(ACCESS, str(ROOT_REF), page_token=None)


# --- the fingerprint cursor -----------------------------------------------------------------------------


async def test_an_unchanged_disk_has_no_changes_and_a_changed_one_needs_a_listing() -> None:
    async with disk() as d:
        cursor = await d.connector.start_cursor(ACCESS, LOCATION)
        assert cursor == f"rev:{d.yandex.revision}"
        page = await d.connector.get_changes(ACCESS, LOCATION, cursor)
        assert (page.changes, page.cursor, page.finished) == ((), cursor, True)
        d.yandex.file("new.txt", b"new")
        with pytest.raises(ConnectorCursorInvalidError):
            await d.connector.get_changes(ACCESS, LOCATION, cursor)


async def test_without_a_revision_every_sync_lists_the_folder() -> None:
    async with disk(report_revision=False) as d:
        cursor = await d.connector.start_cursor(ACCESS, LOCATION)
        assert cursor == "none"
        before = len(d.api_requests())
        with pytest.raises(ConnectorCursorInvalidError):
            await d.connector.get_changes(ACCESS, LOCATION, cursor)
        assert len(d.api_requests()) == before


async def test_without_the_disk_information_right_the_cursor_is_none() -> None:
    async with disk() as d:
        d.yandex.api_failures.append(Reply.json({"error": "ForbiddenError"}, status=403))
        assert await d.connector.start_cursor(ACCESS, LOCATION) == "none"


@pytest.mark.parametrize("cursor", ["rev:", "rev:-1", "token=5", "rev:1 OR 1", "rev:" + "9" * 30])
async def test_forged_cursors_are_refused_without_a_request(cursor: str) -> None:
    async with disk() as d:
        with pytest.raises(ConnectorCursorInvalidError):
            await d.connector.get_changes(ACCESS, LOCATION, cursor)
        assert d.api_requests() == []


# --- downloading ----------------------------------------------------------------------------------------


async def test_a_file_is_downloaded_through_its_link_with_the_token() -> None:
    async with disk() as d:
        path = d.yandex.file("a.txt", b"hello")
        item = parse_resource(d.yandex.resources[path])
        assert await _read(d.connector.download(ACCESS, item, max_bytes=100)) == b"hello"
        link, fetched = [r for r in d.server.requests if "download" in r.target][-2:]
        assert link.target.startswith("/v1/disk/resources/download?")
        assert fetched.target.startswith("/download/")
        assert fetched.headers["authorization"] == f"OAuth {TOKEN}"


async def test_downloads_are_bounded_and_only_files() -> None:
    async with disk() as d:
        path = d.yandex.file("big.txt", b"x" * 50)
        item = parse_resource(d.yandex.resources[path])
        with pytest.raises(ConnectorFileTooLargeError):
            await _read(d.connector.download(ACCESS, item, max_bytes=10))
        folder = parse_resource(d.yandex.resources[d.yandex.folder("F")])
        with pytest.raises(ValueError, match="only files"):
            await _read(d.connector.download(ACCESS, folder, max_bytes=10))


async def test_a_deleted_file_is_not_found_on_download() -> None:
    async with disk() as d:
        path = d.yandex.file("a.txt", b"a")
        item = parse_resource(d.yandex.resources[path])
        d.yandex.delete(path)
        with pytest.raises(ConnectorNotFoundError):
            await _read(d.connector.download(ACCESS, item, max_bytes=10))


@pytest.mark.parametrize(
    "link",
    [
        {"href": "https://evil.example/download/x", "method": "GET", "templated": False},
        {"href": "http://169.254.169.254/latest/meta-data", "method": "GET"},
        {"href": "https://downloader.disk.yandex.ru/x", "method": "GET"},  # not a host of this environment
        {"href": "x", "method": "PUT"},
        {"method": "GET"},
        {"href": "{path}", "method": "GET", "templated": True},
    ],
)
async def test_download_links_outside_the_downloader_hosts_are_refused(link: dict[str, Any]) -> None:
    async with disk() as d:
        path = d.yandex.file("a.txt", b"a")
        item = parse_resource(d.yandex.resources[path])
        d.yandex.api_failures.append(Reply.json(link))
        with pytest.raises(ConnectorInvalidResponseError):
            await _read(d.connector.download(ACCESS, item, max_bytes=10))
        assert not [r for r in d.server.requests if r.target.startswith("/download/")]


async def test_a_download_redirect_outside_the_storage_hosts_is_refused() -> None:
    async with disk(download_redirect="https://evil.example") as d:
        path = d.yandex.file("a.txt", b"a")
        item = parse_resource(d.yandex.resources[path])
        with pytest.raises(ConnectorEgressDeniedError):
            await _read(d.connector.download(ACCESS, item, max_bytes=10))


# --- errors and retries ---------------------------------------------------------------------------------


async def test_throttling_is_retried_with_retry_after() -> None:
    async with disk() as d:
        d.yandex.api_failures.extend(
            [Reply.json({"error": "TooManyRequestsError"}, status=429, **{"Retry-After": "3"})]
        )
        await d.connector.get_item(ACCESS, str(ROOT_REF))
        assert d.sleeps == [3.0]


async def test_throttling_gives_up_after_the_attempts() -> None:
    async with disk(max_attempts=2) as d:
        d.yandex.api_failures.extend([Reply.json({"error": "TooManyRequestsError"}, status=429)] * 2)
        with pytest.raises(ConnectorRateLimitedError):
            await d.connector.get_item(ACCESS, str(ROOT_REF))


async def test_a_rejected_token_and_denied_access_are_not_retried() -> None:
    async with disk() as d:
        with pytest.raises(ConnectorAccessTokenRejectedError):
            await d.connector.get_item(SecretValue("unknown"), str(ROOT_REF))
        d.yandex.api_failures.append(Reply.json({"error": "ForbiddenError"}, status=403))
        with pytest.raises(ConnectorPermissionDeniedError):
            await d.connector.get_item(ACCESS, str(ROOT_REF))
        assert d.sleeps == []


async def test_the_token_never_appears_in_a_url() -> None:
    async with disk() as d:
        path = d.yandex.file("a.txt", b"a")
        await d.connector.list_children(ACCESS, str(ROOT_REF), page_token=None)
        await _read(d.connector.download(ACCESS, parse_resource(d.yandex.resources[path]), max_bytes=10))
        await d.connector.start_cursor(ACCESS, LOCATION)
        assert all(TOKEN not in request.target for request in d.server.requests)


def test_capabilities_say_there_is_no_change_feed_but_a_revoke() -> None:
    connector = YandexDiskConnector(SafeHttpClient(build_egress_policy(parse_instance_config(b""))))
    capabilities = connector.capabilities()
    assert (capabilities.incremental_changes, capabilities.revoke, capabilities.folder_picker) == (
        False,
        True,
        True,
    )
