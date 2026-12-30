"""What managing the local embedding model needs from the outside (ADR-043)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from plummy.domain.local_models import ModelFile, RuntimeStatus

RUNTIME_UNAVAILABLE: Final = "runtime_unavailable"
MODEL_BUSY: Final = "model_busy"
MODEL_NOT_INSTALLED: Final = "model_not_installed"


@dataclass(frozen=True, slots=True)
class RuntimeInfo:
    """The answer of the inference service; what it cannot measure is ``None``."""

    status: RuntimeStatus
    error: str | None
    device: str | None
    last_used_at: datetime | None
    auto_unload_seconds: int
    auto_unload_managed: bool  # MODEL_AUTO_UNLOAD_TIMEOUT decides, not the interface
    memory_bytes: int | None
    active: int
    queued: int
    installed: bool
    disk_bytes: int


@dataclass(frozen=True, slots=True)
class LocalVectors:
    dense: list[list[float]]
    tokens: int


class LocalRuntimeError(Exception):
    """The inference service refused or failed; ``code`` is safe to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LocalRuntimeUnavailableError(LocalRuntimeError):
    """No answer: the service is off (its Compose profile), restarting or unreachable."""

    def __init__(self) -> None:
        super().__init__(RUNTIME_UNAVAILABLE)


class LocalModelRuntime(Protocol):
    """The inference service. Every method raises :class:`LocalRuntimeError`."""

    @property
    def model_id(self) -> str:
        """The model and revision it answers for, as embedding profiles name it."""
        ...

    async def info(self) -> RuntimeInfo: ...

    async def load(self) -> RuntimeInfo:
        """Starts loading and returns at once."""
        ...

    async def unload(self) -> RuntimeInfo:
        """Waits for the current calls; ``model_busy`` if they take too long. Files stay."""
        ...

    async def set_auto_unload(self, seconds: int) -> RuntimeInfo: ...

    async def embed(
        self,
        texts: Sequence[str],
        *,
        max_tokens: int,
        batch_size: int,
        auto_unload_seconds: int,
        interactive: bool,
    ) -> LocalVectors: ...


class ModelInstallError(Exception):
    """The installation cannot go on; ``code`` is stored and shown."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ModelFiles(Protocol):
    """The files of the model on the disk. All but the last two methods raise :class:`ModelInstallError`."""

    async def prepare(self) -> int:
        """Makes room for the download, or goes on with an interrupted one. Files installed earlier are taken
        back and checked again. Returns the bytes that are already there."""
        ...

    async def download(self, file: ModelFile, received: Callable[[int], None]) -> None:
        """The missing part of the file; ``received`` gets every piece's size (negative: starting over)."""
        ...

    async def verify(self) -> None:
        """Compares every checksum."""
        ...

    async def install(self) -> None:
        """One atomic step: afterwards the inference service sees a complete model."""
        ...

    async def withdraw(self) -> None:
        """The model disappears for the inference service at once; the files go with ``remove``."""
        ...

    async def remove(self) -> None:
        """Everything of this model, unfinished downloads included, and nothing else."""
        ...
