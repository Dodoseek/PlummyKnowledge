"""Client of the embedding service (``embedding_service/app.py``) through ``SafeHttpClient`` (ADR-043 §7).

The address comes from the server configuration only (``EMBEDDING_SERVICE_URL``) and never appears in errors.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
import struct
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final, Literal

import httpx

from plummy.application.local_models.ports import (
    LocalRuntimeError,
    LocalRuntimeUnavailableError,
    LocalVectors,
    RuntimeInfo,
)
from plummy.core.network.errors import EgressDeniedError, ResponseTooLargeError
from plummy.core.network.policy import EgressPurpose
from plummy.domain.local_models import LocalModelSpec, RuntimeStatus
from plummy.infrastructure.http.safe_client import SafeHttpClient

logger = logging.getLogger(__name__)

PROVIDER_TYPE: Final = "local_bge_m3"  # the allowlist entry of the service is only for this type
_CONTROL_TIMEOUT: Final = httpx.Timeout(10.0, connect=3.0)
_UNLOAD_TIMEOUT: Final = httpx.Timeout(45.0, connect=3.0)  # the service waits up to 30 s for current calls
# The first request loads the model, a batch waits for its turn in the queue.
_EMBED_TIMEOUT: Final = httpx.Timeout(360.0, connect=3.0)
_MAX_ANSWER_BYTES: Final = 16 * 1024 * 1024
_CODE: Final = re.compile(r"[a-z_]{1,64}")


class EmbeddingServiceClient:
    def __init__(self, http: SafeHttpClient, url: str | None, spec: LocalModelSpec) -> None:
        self._http, self._spec = http, spec
        self._url = url.rstrip("/") if url else None

    @property
    def model_id(self) -> str:
        return self._spec.model_id

    async def info(self) -> RuntimeInfo:
        return self._info(await self._call("GET", "/v1/status"))

    async def load(self) -> RuntimeInfo:
        return self._info(await self._call("POST", "/v1/load"))

    async def unload(self) -> RuntimeInfo:
        return self._info(await self._call("POST", "/v1/unload", timeout=_UNLOAD_TIMEOUT))

    async def set_auto_unload(self, seconds: int) -> RuntimeInfo:
        return self._info(await self._call("PUT", "/v1/settings", {"auto_unload_seconds": seconds}))

    async def embed(
        self,
        texts: Sequence[str],
        *,
        max_tokens: int,
        batch_size: int,
        auto_unload_seconds: int,
        interactive: bool,
    ) -> LocalVectors:
        answer = await self._call(
            "POST",
            "/v1/embed",
            {
                "model": self._spec.model_id,
                "texts": list(texts),
                "outputs": ["dense"],
                "max_tokens": max_tokens,
                "batch_size": batch_size,
                "auto_unload_seconds": auto_unload_seconds,
                "interactive": interactive,
            },
            timeout=_EMBED_TIMEOUT,
        )
        try:
            vectors = [self._vector(item) for item in answer["dense"]]
            tokens = int(answer["tokens"])
        except (KeyError, TypeError, ValueError, binascii.Error, struct.error):
            raise LocalRuntimeError("invalid_response") from None
        if len(vectors) != len(texts):
            raise LocalRuntimeError("invalid_response")
        return LocalVectors(vectors, tokens)

    def _vector(self, encoded: str) -> list[float]:
        return list(struct.unpack(f"<{self._spec.dimensions}f", base64.b64decode(encoded, validate=True)))

    async def _call(
        self,
        method: Literal["GET", "POST", "PUT"],
        path: str,
        body: dict[str, Any] | None = None,
        *,
        timeout: httpx.Timeout = _CONTROL_TIMEOUT,  # noqa: ASYNC109 - per-phase httpx timeouts
    ) -> dict[str, Any]:
        if self._url is None:
            raise LocalRuntimeUnavailableError
        try:
            response = await self._http.request(
                method,
                self._url + path,
                purpose=EgressPurpose.EMBEDDING,
                provider_type=PROVIDER_TYPE,
                json=body,
                timeout=timeout,
                max_response_bytes=_MAX_ANSWER_BYTES,
            )
        except (httpx.HTTPError, EgressDeniedError, ResponseTooLargeError) as exc:
            # Normal while the Compose profile is off: not worth a warning on every look at the page.
            logger.info("embedding service unreachable", extra={"error_type": type(exc).__name__})
            raise LocalRuntimeUnavailableError from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise LocalRuntimeError("invalid_response")
        if not response.is_success:
            code = answer.get("code")
            raise LocalRuntimeError(code if isinstance(code, str) and _CODE.fullmatch(code) else "failed")
        return answer

    @staticmethod
    def _info(answer: dict[str, Any]) -> RuntimeInfo:
        try:
            used = answer["last_used_at"]
            memory = answer["memory_bytes"]
            return RuntimeInfo(
                status=RuntimeStatus(answer["runtime_status"]),
                error=str(answer["error"]) if answer["error"] is not None else None,
                device=str(answer["device"]) if answer["device"] is not None else None,
                last_used_at=datetime.fromisoformat(used) if used is not None else None,
                auto_unload_seconds=int(answer["auto_unload_seconds"]),
                auto_unload_managed=bool(answer["auto_unload_managed"]),
                memory_bytes=int(memory) if memory is not None else None,
                active=int(answer["active"]),
                queued=int(answer["queued"]),
                installed=bool(answer["installed"]),
                disk_bytes=int(answer["disk_bytes"]),
            )
        except (KeyError, TypeError, ValueError):
            raise LocalRuntimeError("invalid_response") from None
