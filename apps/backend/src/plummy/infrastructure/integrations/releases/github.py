"""The release list of the project on GitHub (ADR-041 §7): ``GET /repos/{owner}/{repo}/releases``, anonymous.

Sent through ``SafeHttpClient`` with the ``updates`` purpose: no cookies, no token, no identifier or version
of the installation (the User-Agent GitHub requires is the bare product name). Only ``tag_name``, ``draft``,
``prerelease`` and ``published_at`` are read; release texts and links in the response are ignored.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final

import httpx

from plummy.application.system.updates import PublishedRelease, UpdateCheckError, UpdateCheckErrorCode
from plummy.core.network.errors import EgressDeniedError, ResponseTooLargeError
from plummy.core.network.policy import EgressPurpose
from plummy.infrastructure.http.safe_client import SafeHttpClient

RELEASES_API_URL: Final = "https://api.github.com/repos/Dodoseek/PlummyKnowledge/releases?per_page=20"
MAX_RESPONSE_BYTES: Final = 2 * 1024 * 1024
TIMEOUT: Final = httpx.Timeout(15.0, connect=10.0)
HEADERS: Final = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "PlummyKnowledge",
    "X-GitHub-Api-Version": "2022-11-28",
}
MAX_TAG_LENGTH: Final = 64


def _published(value: Any) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def parse_releases(content: bytes) -> list[PublishedRelease]:
    try:
        data = json.loads(content)
    except (ValueError, UnicodeDecodeError):
        raise UpdateCheckError(UpdateCheckErrorCode.INVALID_RESPONSE) from None
    if not isinstance(data, list):
        raise UpdateCheckError(UpdateCheckErrorCode.INVALID_RESPONSE)
    releases = []
    for item in data:
        if not isinstance(item, dict):
            continue
        tag = item.get("tag_name")
        if not isinstance(tag, str) or not 0 < len(tag) <= MAX_TAG_LENGTH:
            continue
        releases.append(
            PublishedRelease(
                tag=tag,
                published_at=_published(item.get("published_at")),
                draft=item.get("draft") is not False,  # anything but an explicit false counts as a draft
                prerelease=item.get("prerelease") is not False,
            )
        )
    return releases


class GitHubReleaseFeed:
    def __init__(self, http: SafeHttpClient, *, url: str = RELEASES_API_URL) -> None:
        self._http, self._url = http, url

    async def releases(self) -> Sequence[PublishedRelease]:
        try:
            response = await self._http.request(
                "GET",
                self._url,
                purpose=EgressPurpose.UPDATES,
                headers=HEADERS,
                timeout=TIMEOUT,
                max_response_bytes=MAX_RESPONSE_BYTES,
            )
        except EgressDeniedError:
            raise UpdateCheckError(UpdateCheckErrorCode.EGRESS_DENIED) from None
        except ResponseTooLargeError:
            raise UpdateCheckError(UpdateCheckErrorCode.INVALID_RESPONSE) from None
        except httpx.HTTPError:
            raise UpdateCheckError(UpdateCheckErrorCode.UNAVAILABLE) from None
        if response.status_code in (403, 429):
            raise UpdateCheckError(UpdateCheckErrorCode.RATE_LIMITED)
        if response.status_code != 200:
            raise UpdateCheckError(UpdateCheckErrorCode.UNAVAILABLE)
        return parse_releases(response.content)
