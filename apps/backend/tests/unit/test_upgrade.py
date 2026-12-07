"""Versions, the upgrade path, release notes and the release check (ADR-041)."""

from __future__ import annotations

import io
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from plummy.application.errors import PermissionDeniedError
from plummy.application.security import SecurityContext
from plummy.application.system.release_notes import release_notes
from plummy.application.system.updates import (
    CheckForUpdates,
    GetUpdateStatus,
    LatestRelease,
    PublishedRelease,
    UpdateCheckError,
    UpdateCheckErrorCode,
    UpdateCheckResult,
    newest_stable,
)
from plummy.cli.app import main
from plummy.core.ids import new_id
from plummy.core.network.errors import EgressDenialReason, EgressDeniedError, ResponseTooLargeError
from plummy.core.network.policy import EgressPurpose
from plummy.domain.identity import SYSTEM_ROLE_PERMISSIONS, SystemRole
from plummy.domain.versions import (
    InvalidVersionError,
    UpgradeRefusal,
    Version,
    check_upgrade_path,
)
from plummy.infrastructure.integrations.releases.github import GitHubReleaseFeed, parse_releases

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)
V = Version.parse


# --- versions -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["0.0.0", "1.2.3", "v1.2.3", "10.20.30-dev.7", " 1.0.0 "])
def test_versions_parse_and_print_back(text: str) -> None:
    assert str(V(text)) == text.strip().removeprefix("v")


@pytest.mark.parametrize(
    "text", ["", "1.2", "1.2.3.4", "01.2.3", "1.2.3-rc.1", "1.2.3-dev.0", "1.2.3-dev", "x.y.z", "1.2.3+b"]
)
def test_malformed_versions_are_rejected(text: str) -> None:
    with pytest.raises(InvalidVersionError):
        V(text)


def test_versions_sort_numerically_and_dev_before_its_release() -> None:
    ordered = ["0.5.0", "0.10.0", "1.0.0", "1.2.0-dev.1", "1.2.0-dev.10", "1.2.0", "1.10.0", "2.0.0-dev.1"]
    assert sorted(V(text) for text in reversed(ordered)) == [V(text) for text in ordered]
    assert V("1.2.0-dev.3").release == V("1.2.0")
    assert V("1.2.0") == Version(1, 2, 0)


# --- upgrade path ---------------------------------------------------------------------------------------


def test_any_later_version_of_the_same_major_is_allowed() -> None:
    path = check_upgrade_path(V("1.0.0"), V("1.4.2"))
    assert path.allowed
    assert not path.crosses_major
    assert path.message == "1.0.0 → 1.4.2"


def test_the_next_major_is_allowed_from_the_supported_minimum() -> None:
    path = check_upgrade_path(V("0.5.0"), V("1.1.0"))
    assert path.allowed
    assert path.crosses_major


@pytest.mark.parametrize(
    ("current", "target", "refusal"),
    [
        ("1.1.0", "1.1.0", UpgradeRefusal.SAME_VERSION),
        ("1.2.0", "1.1.0", UpgradeRefusal.DOWNGRADE),
        ("2.0.0", "1.9.9", UpgradeRefusal.DOWNGRADE),
        ("0.4.0", "1.2.0", UpgradeRefusal.TOO_OLD),
        ("1.1.0", "1.2.0-dev.3", UpgradeRefusal.DEV_VERSION),
        ("1.2.0-dev.3", "1.2.0", UpgradeRefusal.DEV_VERSION),
    ],
)
def test_refused_paths(current: str, target: str, refusal: UpgradeRefusal) -> None:
    path = check_upgrade_path(V(current), V(target))
    assert path.refusal is refusal
    assert not path.allowed


def test_a_skipped_major_names_the_intermediate_version() -> None:
    path = check_upgrade_path(V("1.4.0"), V("3.0.0"), min_from=V("2.6.0"))
    assert path.refusal is UpgradeRefusal.TOO_OLD
    assert "upgrade 1.4.0 to 2.6.0 first" in path.message


def test_development_versions_need_the_flag_and_still_refuse_downgrades() -> None:
    assert check_upgrade_path(V("1.1.0"), V("1.2.0-dev.3"), allow_dev=True).allowed
    assert check_upgrade_path(V("1.2.0-dev.3"), V("1.2.0-dev.4"), allow_dev=True).allowed
    later_dev = check_upgrade_path(V("1.2.0"), V("1.2.0-dev.9"), allow_dev=True)
    assert later_dev.refusal is UpgradeRefusal.DOWNGRADE


def _cli(*argv: str, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), stdout=out, stderr=err, stdin=io.StringIO(stdin))
    return code, out.getvalue(), err.getvalue()


def test_check_path_command_needs_no_configuration_or_database() -> None:
    code, out, err = _cli("upgrade", "check-path", "--from", "1.0.0", "--to", "1.1.0")
    assert (code, err) == (0, "")
    assert "1.0.0 → 1.1.0" in out


def test_check_path_command_explains_a_refusal() -> None:
    code, out, err = _cli("upgrade", "check-path", "--from", "1.1.0", "--to", "1.0.1")
    assert code == 1
    assert out == ""
    assert "upgrade refused (downgrade)" in err
    assert "restore the backup" in err


def test_check_path_command_warns_about_a_major_upgrade() -> None:
    code, out, _ = _cli("upgrade", "check-path", "--from", "1.9.0", "--to", "2.0.0")
    assert code == 0
    assert "Major upgrade" in out


def test_check_path_command_rejects_malformed_versions() -> None:
    code, _, err = _cli("upgrade", "check-path", "--from", "latest", "--to", "1.1.0")
    assert code == 1
    assert "not a version" in err


# --- release notes --------------------------------------------------------------------------------------

CHANGELOG = """# Changelog

## [Unreleased]

### Added

- Something new.

## [1.2.0] - 2026-12-10

### Added

- A feature.
- Another feature.

### Upgrade notes

- Run the new script.

### Security

- A fix.

## [1.1.0] - 2026-12-03

### Changed

- A change.

## [1.0.0] - 2026-11-30

### Changed

- Old change.

[Unreleased]: https://example.com/compare/v1.2.0...HEAD
[1.2.0]: https://example.com/compare/v1.1.0...v1.2.0
"""


def test_release_notes_cover_the_skipped_versions_only() -> None:
    notes = release_notes(CHANGELOG, V("1.0.0"), V("1.2.0"), repository_url="https://r")
    assert "== 1.2.0" in notes
    assert "== 1.1.0" in notes
    assert "== 1.0.0" not in notes
    assert "Unreleased" not in notes
    assert "-- Added: 2 entries" in notes  # additions are counted, not listed
    assert "- Run the new script." in notes
    assert "- A fix." in notes
    assert "- A change." in notes
    assert "Full notes: https://r/releases/tag/v1.2.0" in notes
    assert "example.com/compare" not in notes  # the link block is not part of a section
    assert notes.index("== 1.2.0") < notes.index("== 1.1.0")


def test_a_development_target_includes_the_unreleased_section() -> None:
    notes = release_notes(CHANGELOG, V("1.1.0"), V("1.3.0-dev.2"), repository_url="https://r")
    assert "== Unreleased" in notes
    assert "== 1.2.0" in notes
    assert "== 1.1.0" not in notes


def test_release_notes_without_sections_say_so() -> None:
    notes = release_notes(CHANGELOG, V("1.2.0"), V("1.2.1"), repository_url="https://r")
    assert notes == "No CHANGELOG sections between 1.2.0 and 1.2.1.\n"


def test_notes_command_reads_the_changelog_from_stdin() -> None:
    code, out, _ = _cli("upgrade", "notes", "--from", "1.1.0", "--to", "1.2.0", stdin=CHANGELOG)
    assert code == 0
    assert "== 1.2.0" in out
    assert "Full notes: https://github.com/Dodoseek/PlummyKnowledge/releases/tag/v1.2.0" in out


# --- release check --------------------------------------------------------------------------------------


def _release(tag: str, *, draft: bool = False, prerelease: bool = False) -> PublishedRelease:
    return PublishedRelease(tag, NOW, draft, prerelease)


def test_newest_stable_skips_drafts_prereleases_and_other_tags() -> None:
    releases = [
        _release("v1.1.0"),
        _release("v2.0.0", draft=True),
        _release("v1.3.0", prerelease=True),
        _release("nightly"),
        _release("v1.2.0-dev.4"),
        _release("v1.2.0"),
        _release("v1.0.1"),
    ]
    assert newest_stable(releases) == LatestRelease("1.2.0", NOW)
    assert newest_stable([_release("nightly")]) is None


class FakeFeed:
    def __init__(self, releases: Sequence[PublishedRelease] = (), error: UpdateCheckErrorCode | None = None):
        self.calls = 0
        self._releases, self._error = releases, error

    async def releases(self) -> Sequence[PublishedRelease]:
        self.calls += 1
        if self._error is not None:
            raise UpdateCheckError(self._error)
        return self._releases


class MemoryStore:
    def __init__(self, result: UpdateCheckResult | None = None) -> None:
        self.result = result

    async def load(self) -> UpdateCheckResult | None:
        return self.result

    async def save(self, result: UpdateCheckResult) -> None:
        self.result = result


class FixedClock:
    def now(self) -> datetime:
        return NOW


async def test_the_check_does_nothing_when_it_is_off() -> None:
    feed, store = FakeFeed([_release("v9.0.0")]), MemoryStore()
    assert await CheckForUpdates(feed, store, FixedClock(), enabled=False).execute() is None
    assert feed.calls == 0
    assert store.result is None


async def test_the_check_stores_the_newest_release() -> None:
    feed, store = FakeFeed([_release("v1.1.0"), _release("v1.2.0")]), MemoryStore()
    result = await CheckForUpdates(feed, store, FixedClock(), enabled=True).execute()
    assert result == UpdateCheckResult(NOW, LatestRelease("1.2.0", NOW))
    assert store.result == result


async def test_a_failed_check_keeps_the_last_known_release() -> None:
    earlier = UpdateCheckResult(datetime(2026, 12, 1, tzinfo=UTC), LatestRelease("1.2.0", NOW))
    store = MemoryStore(earlier)
    feed = FakeFeed(error=UpdateCheckErrorCode.RATE_LIMITED)
    result = await CheckForUpdates(feed, store, FixedClock(), enabled=True).execute()
    assert result == UpdateCheckResult(NOW, LatestRelease("1.2.0", NOW), UpdateCheckErrorCode.RATE_LIMITED)


def _context(role: SystemRole) -> SecurityContext:
    return SecurityContext(
        user_id=new_id(),
        session_id=new_id(),
        email="someone@example.com",
        display_name="Someone",
        roles=frozenset({role.value}),
        permissions=frozenset(permission.value for permission in SYSTEM_ROLE_PERMISSIONS[role]),
        session_expires_at=NOW,
        session_idle_expires_at=NOW,
    )


async def test_the_status_compares_the_newest_release_with_the_running_version() -> None:
    store = MemoryStore(UpdateCheckResult(NOW, LatestRelease("2.0.0", NOW)))
    view = await GetUpdateStatus(store, current_version="1.1.0", enabled=True).execute(
        _context(SystemRole.ADMIN)
    )
    assert view.update_available
    assert view.major_upgrade
    assert view.release_url == "https://github.com/Dodoseek/PlummyKnowledge/releases/tag/v2.0.0"
    assert view.checked_at == NOW
    assert view.last_error is None


@pytest.mark.parametrize(
    ("current", "available"),
    [("1.2.0", False), ("1.3.0-dev.5", False), ("1.2.0-dev.5", True), ("0.0.0+unknown", False)],
)
async def test_an_older_or_equal_release_is_no_update(current: str, available: bool) -> None:
    store = MemoryStore(UpdateCheckResult(NOW, LatestRelease("1.2.0", NOW)))
    view = await GetUpdateStatus(store, current_version=current, enabled=True).execute(
        _context(SystemRole.ADMIN)
    )
    assert view.update_available is available
    assert not view.major_upgrade


async def test_the_status_ignores_a_stored_result_when_the_check_is_off() -> None:
    store = MemoryStore(UpdateCheckResult(NOW, LatestRelease("9.0.0", NOW)))
    view = await GetUpdateStatus(store, current_version="1.1.0", enabled=False).execute(
        _context(SystemRole.ADMIN)
    )
    assert not view.check_enabled
    assert view.latest is None
    assert not view.update_available
    assert view.current_version == "1.1.0"


async def test_the_status_needs_the_settings_permission() -> None:
    use_case = GetUpdateStatus(MemoryStore(), current_version="1.1.0", enabled=True)
    with pytest.raises(PermissionDeniedError):
        await use_case.execute(_context(SystemRole.MEMBER))


# --- GitHub feed ----------------------------------------------------------------------------------------


def test_parse_releases_reads_only_the_needed_fields() -> None:
    body = json.dumps(
        [
            {
                "tag_name": "v1.2.0",
                "draft": False,
                "prerelease": False,
                "published_at": "2026-12-10T09:00:00Z",
                "body": "<script>alert(1)</script>",
                "html_url": "https://evil.example/",
            },
            {"tag_name": "v1.3.0", "prerelease": "yes", "draft": False},
            {"tag_name": "x" * 200, "draft": False, "prerelease": False},
            "not an object",
            {"draft": False},
        ]
    ).encode()
    releases = parse_releases(body)
    assert releases == [
        PublishedRelease("v1.2.0", datetime(2026, 12, 10, 9, tzinfo=UTC), draft=False, prerelease=False),
        PublishedRelease("v1.3.0", None, draft=False, prerelease=True),  # not an explicit false
    ]


@pytest.mark.parametrize("body", [b"{}", b"not json", b'"text"'])
def test_parse_releases_rejects_other_shapes(body: bytes) -> None:
    with pytest.raises(UpdateCheckError) as raised:
        parse_releases(body)
    assert raised.value.code is UpdateCheckErrorCode.INVALID_RESPONSE


class FakeHttp:
    def __init__(self, response: httpx.Response | None = None, error: Exception | None = None) -> None:
        self.response, self.error = response, error
        self.calls: list[dict[str, Any]] = []

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append({"method": method, "url": url, **kwargs})
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


async def test_the_feed_sends_an_anonymous_request_with_the_updates_purpose() -> None:
    http = FakeHttp(
        httpx.Response(200, content=b'[{"tag_name": "v1.2.0", "draft": false, "prerelease": false}]')
    )
    releases = await GitHubReleaseFeed(http).releases()  # type: ignore[arg-type]
    assert [release.tag for release in releases] == ["v1.2.0"]
    (call,) = http.calls
    assert call["method"] == "GET"
    assert call["purpose"] is EgressPurpose.UPDATES
    assert call["url"].startswith("https://api.github.com/repos/Dodoseek/PlummyKnowledge/releases")
    assert call["headers"]["User-Agent"] == "PlummyKnowledge"  # no version, no instance identifier
    assert not {"Authorization", "Cookie"} & set(call["headers"])


@pytest.mark.parametrize(
    ("response", "error", "code"),
    [
        (httpx.Response(403), None, UpdateCheckErrorCode.RATE_LIMITED),
        (httpx.Response(429), None, UpdateCheckErrorCode.RATE_LIMITED),
        (httpx.Response(502), None, UpdateCheckErrorCode.UNAVAILABLE),
        (None, httpx.ConnectTimeout("slow"), UpdateCheckErrorCode.UNAVAILABLE),
        (None, EgressDeniedError(EgressDenialReason.ADDRESS_NOT_ALLOWED), UpdateCheckErrorCode.EGRESS_DENIED),
        (None, ResponseTooLargeError(10), UpdateCheckErrorCode.INVALID_RESPONSE),
    ],
)
async def test_the_feed_maps_failures_to_error_codes(
    response: httpx.Response | None, error: Exception | None, code: UpdateCheckErrorCode
) -> None:
    with pytest.raises(UpdateCheckError) as raised:
        await GitHubReleaseFeed(FakeHttp(response, error)).releases()  # type: ignore[arg-type]
    assert raised.value.code is code
