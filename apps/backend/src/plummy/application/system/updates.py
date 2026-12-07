"""Whether a newer release exists (ADR-041 §7).

``CheckForUpdates`` runs on the worker (the ``maintenance`` queue; the scheduler has no network) only when
``UPDATE_CHECK_ENABLED`` is set: it reads the list of releases, keeps the newest stable version and the result
for the administrators. ``GetUpdateStatus`` serves that result to ``system.settings.read``. Nothing about the
installation is sent; the release page link is built here from the version, never taken from the response.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

from plummy.application.ports import Clock
from plummy.application.security import SecurityContext
from plummy.domain.identity import Permission
from plummy.domain.versions import InvalidVersionError, Version

RELEASES_URL: Final = "https://github.com/Dodoseek/PlummyKnowledge/releases/tag/v{version}"


class UpdateCheckErrorCode(StrEnum):
    EGRESS_DENIED = "egress_denied"  # the network policy refused the address
    UNAVAILABLE = "unavailable"  # network error, timeout, 5xx
    RATE_LIMITED = "rate_limited"  # GitHub's limit for anonymous clients
    INVALID_RESPONSE = "invalid_response"


class UpdateCheckError(Exception):
    def __init__(self, code: UpdateCheckErrorCode) -> None:
        super().__init__(code.value)
        self.code = code


@dataclass(frozen=True, slots=True)
class PublishedRelease:
    tag: str
    published_at: datetime | None
    draft: bool
    prerelease: bool


class ReleaseFeed(Protocol):
    async def releases(self) -> Sequence[PublishedRelease]:
        """Newest releases of the project; raises :class:`UpdateCheckError`."""
        ...


@dataclass(frozen=True, slots=True)
class LatestRelease:
    version: str
    published_at: datetime | None


@dataclass(frozen=True, slots=True)
class UpdateCheckResult:
    checked_at: datetime
    latest: LatestRelease | None  # None: no stable release in the list
    error: UpdateCheckErrorCode | None = None


class UpdateStatusStore(Protocol):
    async def load(self) -> UpdateCheckResult | None: ...

    async def save(self, result: UpdateCheckResult) -> None: ...


def newest_stable(releases: Sequence[PublishedRelease]) -> LatestRelease | None:
    newest: tuple[Version, PublishedRelease] | None = None
    for release in releases:
        if release.draft or release.prerelease:
            continue
        try:
            version = Version.parse(release.tag)
        except InvalidVersionError:
            continue  # not a release tag
        if version.is_dev:
            continue
        if newest is None or version > newest[0]:
            newest = (version, release)
    if newest is None:
        return None
    return LatestRelease(str(newest[0]), newest[1].published_at)


class CheckForUpdates:
    def __init__(self, feed: ReleaseFeed, store: UpdateStatusStore, clock: Clock, *, enabled: bool) -> None:
        self._feed, self._store, self._clock, self._enabled = feed, store, clock, enabled

    async def execute(self) -> UpdateCheckResult | None:
        """``None`` when the check is off: then no request is made at all."""
        if not self._enabled:
            return None
        try:
            result = UpdateCheckResult(self._clock.now(), newest_stable(await self._feed.releases()))
        except UpdateCheckError as exc:
            # The last known release stays visible; only the error and the time are new.
            previous = await self._store.load()
            result = UpdateCheckResult(
                self._clock.now(), previous.latest if previous is not None else None, exc.code
            )
        await self._store.save(result)
        return result


@dataclass(frozen=True, slots=True)
class UpdateStatusView:
    current_version: str
    check_enabled: bool
    checked_at: datetime | None
    latest: LatestRelease | None
    release_url: str | None
    update_available: bool
    major_upgrade: bool
    last_error: UpdateCheckErrorCode | None


class GetUpdateStatus:
    def __init__(self, store: UpdateStatusStore, *, current_version: str, enabled: bool) -> None:
        self._store, self._current, self._enabled = store, current_version, enabled

    async def execute(self, context: SecurityContext) -> UpdateStatusView:
        context.require(Permission.SYSTEM_SETTINGS_READ)
        result = await self._store.load() if self._enabled else None
        latest = result.latest if result is not None else None
        available = major = False
        if latest is not None:
            try:
                current, newest = Version.parse(self._current), Version.parse(latest.version)
            except InvalidVersionError:
                pass  # an unknown own version (no VERSION file): no claim either way
            else:
                available = newest > current
                major = available and newest.major > current.major
        return UpdateStatusView(
            current_version=self._current,
            check_enabled=self._enabled,
            checked_at=result.checked_at if result is not None else None,
            latest=latest,
            release_url=RELEASES_URL.format(version=latest.version) if latest is not None else None,
            update_available=available,
            major_upgrade=major,
            last_error=result.error if result is not None else None,
        )
