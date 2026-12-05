"""Concurrent generations and stop requests on Redis (ADR-019 §2-3), shared by every API process.

The slots of a user are a sorted set of run IDs scored by their expiry: expired slots (a process that died
mid-answer) are dropped before counting, so a crash never holds a slot longer than its TTL. The same run is
also counted in one set for the whole installation (audit SEC-03): a slot is taken only when both the user's
and the installation's limits allow it. Taking a slot is one Lua script, atomic against concurrent requests.
"""

from __future__ import annotations

import time
from typing import Final
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

from plummy.application.ports import GenerationControlUnavailableError, SlotOutcome

KEY_PREFIX: Final = "plummy:chat:"

# KEYS: the user's slots, the installation's slots. ARGV: now, expiry, user limit, run, installation limit
# (0 = none). Returns 1 when taken, 0 when the user is at the limit, -1 when the installation is.
_ACQUIRE: Final = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[3]) then
  return 0
end
local instance_limit = tonumber(ARGV[5])
if instance_limit > 0 and redis.call('ZCARD', KEYS[2]) >= instance_limit then
  return -1
end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[4])
redis.call('PEXPIREAT', KEYS[1], ARGV[2])
redis.call('ZADD', KEYS[2], ARGV[2], ARGV[4])
if redis.call('PTTL', KEYS[2]) < tonumber(ARGV[2]) - tonumber(ARGV[1]) then
  redis.call('PEXPIREAT', KEYS[2], ARGV[2])
end
return 1
"""


class RedisGenerationControl:
    def __init__(self, client: Redis, *, prefix: str = KEY_PREFIX) -> None:
        self._client = client
        self._prefix = prefix

    def _slots(self, user_id: UUID) -> str:
        return f"{self._prefix}active:{user_id.hex}"

    def _instance_slots(self) -> str:
        return f"{self._prefix}active:all"

    def _stop(self, run_id: UUID) -> str:
        return f"{self._prefix}stop:{run_id.hex}"

    async def acquire(
        self,
        user_id: UUID,
        run_id: UUID,
        *,
        limit: int,
        ttl_seconds: int,
        instance_limit: int | None = None,
    ) -> SlotOutcome:
        now_ms = int(time.time() * 1000)
        expires_ms = now_ms + ttl_seconds * 1000
        try:
            taken = await self._client.eval(
                _ACQUIRE,
                2,
                self._slots(user_id),
                self._instance_slots(),
                now_ms,
                expires_ms,
                limit,
                run_id.hex,
                instance_limit or 0,
            )
        except (RedisError, OSError) as exc:
            raise GenerationControlUnavailableError(type(exc).__name__) from None
        return {1: SlotOutcome.TAKEN, 0: SlotOutcome.USER_BUSY}.get(int(taken), SlotOutcome.INSTANCE_BUSY)

    async def release(self, user_id: UUID, run_id: UUID) -> None:
        try:
            async with self._client.pipeline(transaction=True) as pipe:
                pipe.zrem(self._slots(user_id), run_id.hex)
                pipe.zrem(self._instance_slots(), run_id.hex)
                await pipe.execute()
        except (RedisError, OSError) as exc:
            raise GenerationControlUnavailableError(type(exc).__name__) from None

    async def request_stop(self, run_id: UUID, *, ttl_seconds: int) -> None:
        try:
            await self._client.set(self._stop(run_id), "1", ex=ttl_seconds)
        except (RedisError, OSError) as exc:
            raise GenerationControlUnavailableError(type(exc).__name__) from None

    async def stop_requested(self, run_id: UUID) -> bool:
        try:
            return bool(await self._client.exists(self._stop(run_id)))
        except (RedisError, OSError) as exc:
            raise GenerationControlUnavailableError(type(exc).__name__) from None
