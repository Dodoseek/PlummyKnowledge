"""Pending sign-ins through the identity provider on Redis (ADR-026 §2): one key per ``state`` hash, read and
deleted at once (``GETDEL``), so a ``state`` works once and expires after its TTL."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Final

from redis.asyncio import Redis
from redis.exceptions import RedisError

from plummy.application.ports import PendingSignIn, SignInStateUnavailableError

KEY_PREFIX: Final = "plummy:oidc:state:"


class RedisSignInStateStore:
    def __init__(self, client: Redis, *, prefix: str = KEY_PREFIX) -> None:
        self._client = client
        self._prefix = prefix

    async def put(self, key: str, pending: PendingSignIn, *, ttl_seconds: int) -> None:
        value = json.dumps(
            {
                "nonce": pending.nonce,
                "code_verifier": pending.code_verifier,
                "return_path": pending.return_path,
                "binding_hash": pending.binding_hash,
                "created_at": pending.created_at.isoformat(),
            }
        )
        try:
            await self._client.set(self._prefix + key, value, ex=ttl_seconds, nx=True)
        except (RedisError, OSError) as exc:
            raise SignInStateUnavailableError(type(exc).__name__) from None

    async def take(self, key: str) -> PendingSignIn | None:
        try:
            raw = await self._client.getdel(self._prefix + key)
        except (RedisError, OSError) as exc:
            raise SignInStateUnavailableError(type(exc).__name__) from None
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            return PendingSignIn(
                nonce=str(data["nonce"]),
                code_verifier=str(data["code_verifier"]),
                return_path=str(data["return_path"]),
                binding_hash=str(data["binding_hash"]),
                created_at=datetime.fromisoformat(data["created_at"]),
            )
        except (ValueError, KeyError, TypeError):
            return None
