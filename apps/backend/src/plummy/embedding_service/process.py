"""The model process as the service sees it: start, embed, measure, stop."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from asyncio.subprocess import PIPE, Process
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, Final

from plummy.embedding_service import protocol
from plummy.embedding_service.child import LoadOptions

logger = logging.getLogger(__name__)

STOP_SECONDS: Final = 10
# The official builds of ONNX Runtime send usage events to Microsoft unless this is set before they start.
CHILD_ENVIRONMENT: Final = {"ORT_DISABLE_TELEMETRY": "1"}


class ModelProcessError(Exception):
    """The model process did not start, ended or refused a request. ``code`` is safe to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ModelProcess:
    def __init__(self, process: Process, device: str) -> None:
        self._process = process
        self.device = device
        self._pending: dict[int, asyncio.Future[protocol.Frame]] = {}
        self._next = 0
        self._closed = False
        self._reader = asyncio.create_task(self._read())

    @classmethod
    async def start(
        cls, command: Sequence[str], options: LoadOptions, *, load_timeout: float
    ) -> ModelProcess:
        process = await asyncio.create_subprocess_exec(
            *command, stdin=PIPE, stdout=PIPE, env={**os.environ, **CHILD_ENVIRONMENT}
        )
        assert process.stdin is not None  # noqa: S101 (PIPE)
        assert process.stdout is not None  # noqa: S101 (PIPE)
        try:
            process.stdin.write(protocol.encode(asdict(options)))
            async with asyncio.timeout(load_timeout):
                await process.stdin.drain()
                first = await protocol.read_async(process.stdout)
        except TimeoutError:
            await _end(process, 0)
            raise ModelProcessError("model_load_timeout") from None
        except (ConnectionError, protocol.ProtocolError):
            await _end(process, 0)
            raise ModelProcessError("model_load_failed") from None
        except BaseException:
            await _end(process, 0)
            raise
        if first is None or not first[0].get("loaded"):
            code = first[0].get("code") if first is not None else None
            returncode = await _end(process, STOP_SECONDS)
            # Killed without an answer while loading: on Linux that is the memory limit of the container.
            raise ModelProcessError(code or ("out_of_memory" if returncode == -9 else "model_load_failed"))
        return cls(process, str(first[0].get("device", "")))

    @property
    def alive(self) -> bool:
        return self._process.returncode is None and not self._closed

    async def _read(self) -> None:
        assert self._process.stdout is not None  # noqa: S101 (PIPE)
        try:
            while (frame := await protocol.read_async(self._process.stdout)) is not None:
                future = self._pending.pop(int(frame[0]["id"]), None)
                if future is not None and not future.done():
                    future.set_result(frame)
        except (protocol.ProtocolError, ValueError, KeyError):
            logger.error("the model process sent an invalid message")
        finally:
            self._closed = True
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ModelProcessError("runtime_crashed"))
            self._pending.clear()

    async def embed(self, texts: Sequence[str], max_tokens: int) -> tuple[bytes, int]:
        if not self.alive:
            raise ModelProcessError("runtime_crashed")
        assert self._process.stdin is not None  # noqa: S101 (PIPE)
        self._next += 1
        number = self._next
        future: asyncio.Future[protocol.Frame] = asyncio.get_running_loop().create_future()
        self._pending[number] = future
        header: dict[str, Any] = {"id": number, "texts": list(texts), "max_tokens": max_tokens}
        try:
            self._process.stdin.write(protocol.encode(header))
            await self._process.stdin.drain()
            answer, vectors = await future
        except ConnectionError:
            raise ModelProcessError("runtime_crashed") from None
        finally:
            self._pending.pop(number, None)
        if not answer["ok"]:
            raise ModelProcessError("inference_failed")
        return vectors, int(answer["tokens"])

    def memory_bytes(self) -> int | None:
        """Resident memory of the process; ``None`` where the platform does not tell."""
        try:
            status = Path(f"/proc/{self._process.pid}/status").read_text(encoding="ascii", errors="ignore")
        except OSError:
            return None
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
        return None

    def kill(self) -> None:
        with contextlib.suppress(ProcessLookupError):
            self._process.kill()

    async def stop(self) -> None:
        await _end(self._process, STOP_SECONDS)
        await asyncio.wait([self._reader])


async def _end(process: Process, wait_seconds: float) -> int | None:
    """Closes the input, which ends the process, and kills it if that takes too long."""
    if process.stdin is not None:
        process.stdin.close()
    if process.returncode is None:
        try:
            async with asyncio.timeout(wait_seconds):
                await process.wait()
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    return process.returncode
