"""The events of each generation on Redis Streams (ADR-039), shared by every API process.

One stream per run, ``plummy:chat:events:{run}``: the generation appends each event (``XADD``, bounded
length), readers follow it with ``XREAD``. The end mark is an ordinary entry named ``end``; after it the key
expires, so the answer's text does not stay in Redis longer than the TTL. Reads block for at most
``block_ms``, kept below the client's socket timeout.
"""

from __future__ import annotations

import json
from typing import Any, Final, cast
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

from plummy.application.ports import END_OF_EVENTS, ChatEventLogUnavailableError, LoggedChatEvent
from plummy.infrastructure.redis.generation_control import KEY_PREFIX

MAX_EVENTS: Final = 20_000  # far more than one answer has; a runaway stream cannot fill Redis
LIVE_TTL_SECONDS: Final = 3600  # a stream whose generation died without its end mark goes away too


class RedisChatEventLog:
    def __init__(self, client: Redis, *, prefix: str = KEY_PREFIX) -> None:
        self._client = client
        self._prefix = prefix

    def _key(self, run_id: UUID) -> str:
        return f"{self._prefix}events:{run_id.hex}"

    async def append(self, run_id: UUID, name: str, data: dict[str, Any]) -> str:
        key = self._key(run_id)
        try:
            async with self._client.pipeline(transaction=False) as pipe:
                pipe.xadd(
                    key,
                    {"event": name, "data": json.dumps(data, ensure_ascii=False)},
                    maxlen=MAX_EVENTS,
                    approximate=True,
                )
                pipe.expire(key, LIVE_TTL_SECONDS)
                position, _ = await pipe.execute()
        except (RedisError, OSError) as exc:
            raise ChatEventLogUnavailableError(type(exc).__name__) from None
        return str(position)

    async def finish(self, run_id: UUID, *, ttl_seconds: int) -> None:
        key = self._key(run_id)
        try:
            async with self._client.pipeline(transaction=False) as pipe:
                pipe.xadd(key, {"event": END_OF_EVENTS, "data": "{}"}, maxlen=MAX_EVENTS, approximate=True)
                pipe.expire(key, ttl_seconds)
                await pipe.execute()
        except (RedisError, OSError) as exc:
            raise ChatEventLogUnavailableError(type(exc).__name__) from None

    async def read(self, run_id: UUID, *, after: str, block_ms: int) -> list[LoggedChatEvent]:
        try:
            found = await self._client.xread({self._key(run_id): after}, block=block_ms or None)
        except (RedisError, OSError) as exc:
            raise ChatEventLogUnavailableError(type(exc).__name__) from None
        events: list[LoggedChatEvent] = []
        streams = cast(list[tuple[str, list[tuple[str, dict[str, str]]]]], found or [])
        for _key, entries in streams:
            for position, fields in entries:
                data = json.loads(fields.get("data") or "{}")
                events.append(LoggedChatEvent(str(position), str(fields.get("event")), data))
        return events

    async def exists(self, run_id: UUID) -> bool:
        try:
            return bool(await self._client.exists(self._key(run_id)))
        except (RedisError, OSError) as exc:
            raise ChatEventLogUnavailableError(type(exc).__name__) from None
