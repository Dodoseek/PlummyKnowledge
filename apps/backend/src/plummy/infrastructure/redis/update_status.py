"""The result of the last release check (ADR-041 §7) on Redis: one key, kept for a week, so a check that stops
(the setting turned off, the worker gone) does not show a stale answer forever."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Final

from redis.asyncio import Redis
from redis.exceptions import RedisError

from plummy.application.system.updates import LatestRelease, UpdateCheckErrorCode, UpdateCheckResult
from plummy.domain.versions import InvalidVersionError, Version

KEY: Final = "plummy:updates:status"
TTL_SECONDS: Final = 7 * 24 * 60 * 60


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class RedisUpdateStatusStore:
    def __init__(self, client: Redis, *, key: str = KEY) -> None:
        self._client, self._key = client, key

    async def save(self, result: UpdateCheckResult) -> None:
        latest = result.latest
        value = {
            "checked_at": result.checked_at.isoformat(),
            "latest": None
            if latest is None
            else {
                "version": latest.version,
                "published_at": latest.published_at.isoformat() if latest.published_at else None,
            },
            "error": result.error.value if result.error is not None else None,
        }
        await self._client.set(self._key, json.dumps(value), ex=TTL_SECONDS)

    async def load(self) -> UpdateCheckResult | None:
        """``None`` without a result, or when Redis cannot be read: the notice is not worth an error page."""
        try:
            raw = await self._client.get(self._key)
        except (RedisError, OSError):
            return None
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            checked_at = _time(data["checked_at"])
            if checked_at is None:
                return None
            latest = None
            if data.get("latest") is not None:
                version = str(Version.parse(str(data["latest"]["version"])))
                latest = LatestRelease(version, _time(data["latest"].get("published_at")))
            error = UpdateCheckErrorCode(data["error"]) if data.get("error") else None
        except (ValueError, KeyError, TypeError, InvalidVersionError):
            return None
        return UpdateCheckResult(checked_at, latest, error)
