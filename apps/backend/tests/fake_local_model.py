"""A stand-in for the embedding service of the local model (``LocalModelRuntime``) in backend tests."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from plummy.application.local_models.ports import (
    LocalRuntimeError,
    LocalRuntimeUnavailableError,
    LocalVectors,
    RuntimeInfo,
)
from plummy.domain.local_models import BGE_M3, RuntimeStatus
from plummy.infrastructure.integrations.ai.factory import HttpProviderGateway
from tests.integration.harness import Harness


@dataclass
class FakeLocalRuntime:
    """Deterministic unit vectors; ``down``: the service does not answer."""

    model_id: str = BGE_M3.model_id
    dimensions: int = BGE_M3.dimensions
    installed: bool = True
    loaded: bool = False
    down: bool = False
    active: int = 0
    managed: bool = False
    auto_unload: int = 600
    error: LocalRuntimeError | None = None  # of load, unload and embed
    errors: list[LocalRuntimeError] = field(default_factory=list)  # of the next calls of ``embed``
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def _answer(self) -> RuntimeInfo:
        if self.down:
            raise LocalRuntimeUnavailableError
        return RuntimeInfo(
            status=RuntimeStatus.READY if self.loaded else RuntimeStatus.UNLOADED,
            error=None,
            device="cpu" if self.loaded else None,
            last_used_at=datetime(2026, 12, 30, tzinfo=UTC) if self.loaded else None,
            auto_unload_seconds=self.auto_unload,
            auto_unload_managed=self.managed,
            memory_bytes=1_600_000_000 if self.loaded else None,
            active=self.active,
            queued=0,
            installed=self.installed,
            disk_bytes=BGE_M3.size if self.installed else 0,
        )

    def _start(self, name: str, detail: Any = None) -> None:
        self.calls.append((name, detail))
        if self.down:
            raise LocalRuntimeUnavailableError
        if self.error is not None:
            raise self.error

    async def info(self) -> RuntimeInfo:
        return self._answer()

    async def load(self) -> RuntimeInfo:
        self._start("load")
        self.loaded = True
        return self._answer()

    async def unload(self) -> RuntimeInfo:
        self._start("unload")
        self.loaded = False
        return self._answer()

    async def set_auto_unload(self, seconds: int) -> RuntimeInfo:
        self._start("set_auto_unload", seconds)
        if not self.managed:
            self.auto_unload = seconds
        return self._answer()

    async def embed(
        self,
        texts: Sequence[str],
        *,
        max_tokens: int,
        batch_size: int,
        auto_unload_seconds: int,
        interactive: bool,
    ) -> LocalVectors:
        self._start("embed", (len(texts), max_tokens, batch_size, auto_unload_seconds, interactive))
        if self.errors:
            raise self.errors.pop(0)
        if not self.installed:
            raise LocalRuntimeError("model_not_installed")
        self.loaded = True
        return LocalVectors([self._vector(text) for text in texts], sum(len(t.split()) for t in texts))

    def _vector(self, text: str) -> list[float]:
        seed = hashlib.sha256(text.encode()).digest()
        values = [seed[index % len(seed)] / 255 + index % 7 for index in range(self.dimensions)]
        norm = math.sqrt(sum(value * value for value in values))
        return [value / norm for value in values]


def use_local_runtime(harness: Harness, runtime: FakeLocalRuntime) -> HttpProviderGateway:
    """Puts it in place of the service in every use case of the application; returns the gateway to it."""
    resources = harness.resources
    resources.admin.local_model.get._models.runtime = runtime  # one object, shared by all of them
    gateway = resources.knowledge.retrieve._gateway
    assert isinstance(gateway, HttpProviderGateway)
    gateway._local = runtime
    return gateway
