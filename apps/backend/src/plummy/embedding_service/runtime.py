"""One model in memory and everything that decides when it is there (ADR-043 §3).

Every change of state happens under ``_transition``. A model call takes it for a moment to make sure that the
model is loaded and to be counted, so

- parallel first requests start one process and share it;
- an unload that has begun keeps new calls waiting, and they load the model again afterwards;
- an unload never interrupts a call: it waits for the ones that were counted.

Calls take turns by priority: a question of a user goes before the next text of a document.
"""

from __future__ import annotations

import asyncio
import heapq
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import IntEnum
from pathlib import Path
from typing import Final

from plummy.core.model_files import disk_usage, installed_directory
from plummy.domain.local_models import DEFAULT_AUTO_UNLOAD_SECONDS, LocalModelSpec, RuntimeStatus
from plummy.embedding_service.child import LoadOptions
from plummy.embedding_service.process import ModelProcess, ModelProcessError
from plummy.embedding_service.settings import Device

logger = logging.getLogger(__name__)

UNLOAD_WAIT_SECONDS: Final = 30.0


class Priority(IntEnum):
    INTERACTIVE = 0  # a question, a test: somebody waits for it
    BATCH = 1  # documents


class ModelNotInstalledError(Exception):
    pass


class ModelBusyError(Exception):
    """The model is in use: it was not unloaded."""


class QueueFullError(Exception):
    pass


class ClientGoneError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class EmbedRequest:
    texts: Sequence[str]
    max_tokens: int
    batch_size: int
    priority: Priority


@dataclass(frozen=True, slots=True)
class RuntimeState:
    status: RuntimeStatus
    error: str | None
    device: str | None
    last_used_at: datetime | None
    auto_unload_seconds: int
    auto_unload_managed: bool
    memory_bytes: int | None
    active: int
    queued: int
    installed: bool
    disk_bytes: int


async def _nobody_left() -> bool:
    return False


class _Turns:
    """A semaphore that wakes the waiting calls by priority, then in the order they came."""

    def __init__(self, places: int) -> None:
        self._free = places
        self._count = 0
        self._waiting: list[tuple[int, int, asyncio.Future[None]]] = []

    @property
    def waiting(self) -> int:
        return sum(not future.done() for _, _, future in self._waiting)

    @asynccontextmanager
    async def turn(self, priority: Priority) -> AsyncIterator[None]:
        if self._free > 0:
            self._free -= 1
        else:
            future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._count += 1
            heapq.heappush(self._waiting, (priority, self._count, future))
            try:
                await future
            except asyncio.CancelledError:
                if future.done() and not future.cancelled():
                    self._release()  # the turn came at the same moment
                raise
        try:
            yield
        finally:
            self._release()

    def _release(self) -> None:
        while self._waiting:
            _, _, future = heapq.heappop(self._waiting)
            if not future.done():
                future.set_result(None)
                return
        self._free += 1


class ModelRuntime:
    def __init__(
        self,
        spec: LocalModelSpec,
        models_path: Path,
        command: Sequence[str],
        *,
        device: Device,
        threads: int,
        concurrency: int = 1,
        queue_size: int = 32,
        load_timeout: float = 300,
        unload_wait: float = UNLOAD_WAIT_SECONDS,
        auto_unload: int | None = None,
    ) -> None:
        """``auto_unload``: the server's own timeout; requests cannot change it then."""
        self._spec, self._models_path, self._command = spec, models_path, command
        self._device, self._threads, self._concurrency = device, threads, concurrency
        self._queue_size, self._load_timeout, self._unload_wait = queue_size, load_timeout, unload_wait
        self._status = RuntimeStatus.UNLOADED
        self._error: str | None = None
        self._process: ModelProcess | None = None
        self._transition = asyncio.Lock()
        self._turns = _Turns(concurrency)
        self._requests = 0  # accepted and not answered yet
        self._active = 0  # model calls
        self._idle = asyncio.Event()
        self._idle.set()
        self._used = time.monotonic()
        self._last_used_at: datetime | None = None
        self._auto_unload_managed = auto_unload is not None
        self._auto_unload = DEFAULT_AUTO_UNLOAD_SECONDS if auto_unload is None else auto_unload
        self._timer_changed = asyncio.Event()
        self._loading: asyncio.Task[None] | None = None

    # --- state -------------------------------------------------------------------------------------------

    async def state(self) -> RuntimeState:
        installed, disk_bytes = await asyncio.to_thread(self._files)
        self._notice_crash()
        process = self._process
        return RuntimeState(
            status=self._status,
            error=self._error,
            device=process.device if process is not None else None,
            last_used_at=self._last_used_at,
            auto_unload_seconds=self._auto_unload,
            auto_unload_managed=self._auto_unload_managed,
            memory_bytes=process.memory_bytes() if process is not None else None,
            active=self._active,
            queued=self._turns.waiting,
            installed=installed,
            disk_bytes=disk_bytes,
        )

    def _files(self) -> tuple[bool, int]:
        installed = installed_directory(self._models_path, self._spec) is not None
        return installed, disk_usage(self._models_path, self._spec)

    def set_auto_unload(self, seconds: int) -> None:
        if seconds != self._auto_unload and not self._auto_unload_managed:
            self._auto_unload = seconds
            self._timer_changed.set()

    def _notice_crash(self) -> None:
        if self._process is not None and not self._process.alive:
            self._process.kill()
            self._status, self._error, self._process = RuntimeStatus.ERROR, "runtime_crashed", None
            logger.error("the model process ended unexpectedly")

    # --- inference ---------------------------------------------------------------------------------------

    async def embed(
        self, request: EmbedRequest, *, client_gone: Callable[[], Awaitable[bool]] = _nobody_left
    ) -> tuple[bytes, int]:
        """The vectors of all texts, in order, and the number of input tokens."""
        if self._requests >= self._queue_size:
            raise QueueFullError
        self._requests += 1
        try:
            parts, tokens, done = [], 0, 0
            while done < len(request.texts):
                async with self._turns.turn(request.priority):
                    if await client_gone():
                        raise ClientGoneError
                    async with self._model() as process:
                        # On a CPU texts of different length cost more together than one by one, and a
                        # question would wait for the whole batch (ADR-043 §3).
                        size = request.batch_size if process.device == Device.CUDA else 1
                        texts = request.texts[done : done + size]
                        vectors, count = await process.embed(texts, request.max_tokens)
                parts.append(vectors)
                tokens += count
                done += len(texts)
            return b"".join(parts), tokens
        finally:
            self._requests -= 1

    @asynccontextmanager
    async def _model(self) -> AsyncIterator[ModelProcess]:
        async with self._transition:
            process = await self._loaded()
            self._active += 1
            self._idle.clear()
        try:
            yield process
            self._last_used_at = datetime.now(UTC)
        finally:
            self._used = time.monotonic()
            self._active -= 1
            if self._active == 0:
                self._idle.set()
            self._notice_crash()

    # --- load and unload ---------------------------------------------------------------------------------

    async def _loaded(self) -> ModelProcess:
        """Under ``_transition``."""
        self._notice_crash()
        if self._process is not None:
            return self._process
        directory = installed_directory(self._models_path, self._spec)
        if directory is None:
            self._status, self._error = RuntimeStatus.UNLOADED, None
            raise ModelNotInstalledError
        self._status, self._error = RuntimeStatus.LOADING, None
        started = time.monotonic()
        try:
            self._process = await ModelProcess.start(
                self._command,
                LoadOptions(
                    directory=str(directory),
                    device=self._device,
                    threads=self._threads,
                    concurrency=self._concurrency,
                    dimensions=self._spec.dimensions,
                ),
                load_timeout=self._load_timeout,
            )
        except ModelProcessError as exc:
            self._status, self._error = RuntimeStatus.ERROR, exc.code
            logger.error("the model was not loaded", extra={"code": exc.code})
            raise
        except BaseException:
            self._status = RuntimeStatus.UNLOADED
            raise
        self._status = RuntimeStatus.READY
        self._used = time.monotonic()
        self._timer_changed.set()
        logger.info(
            "model loaded",
            extra={"device": self._process.device, "seconds": round(self._used - started, 1)},
        )
        return self._process

    async def _load(self) -> None:
        async with self._transition:
            with suppress(ModelNotInstalledError, ModelProcessError):  # the state says what happened
                await self._loaded()

    def start_loading(self) -> None:
        """Returns at once; ``state`` shows the progress. Repeated calls share one load."""
        if installed_directory(self._models_path, self._spec) is None:
            raise ModelNotInstalledError
        self._notice_crash()
        if self._status is RuntimeStatus.READY or (self._loading is not None and not self._loading.done()):
            return
        self._status, self._error = RuntimeStatus.LOADING, None
        self._loading = asyncio.create_task(self._load())

    async def unload(self) -> None:
        """Waits for the current calls; ``ModelBusyError`` if they take longer than ``unload_wait``."""
        async with self._transition:
            try:
                async with asyncio.timeout(self._unload_wait):
                    await self._idle.wait()
            except TimeoutError:
                raise ModelBusyError from None
            await self._stop()

    async def _stop(self) -> None:
        """Under ``_transition``, without active calls."""
        process, self._process = self._process, None
        if process is not None:
            self._status = RuntimeStatus.UNLOADING
            await process.stop()
            logger.info("model unloaded")
        self._status, self._error = RuntimeStatus.UNLOADED, None

    async def unload_when_idle(self) -> None:
        """Runs for the life of the service."""
        while True:
            self._timer_changed.clear()
            timeout = self._auto_unload
            left = None
            if self._process is not None and timeout > 0:
                left = max(0.0, self._used + timeout - time.monotonic())
            with suppress(TimeoutError):
                async with asyncio.timeout(left):
                    await self._timer_changed.wait()
                continue  # loaded, or another timeout: count again
            async with self._transition:
                idle = time.monotonic() - self._used
                if self._active == 0 and self._requests == 0 and idle >= self._auto_unload > 0:
                    await self._stop()
                    continue
            if self._active or self._requests:
                await asyncio.sleep(min(1.0, timeout))

    async def close(self) -> None:
        if self._loading is not None:
            self._loading.cancel()
        async with self._transition:
            await self._stop()
