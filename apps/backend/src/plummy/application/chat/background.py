"""Answers generated apart from the connection that asked for them (ADR-039).

:class:`BackgroundGenerations` runs each prepared :class:`~plummy.application.chat.send.Generation` as a task
of the API process and appends its events to the :class:`~plummy.application.ports.ChatEventLog`. The client
only reads that log (:class:`FollowGeneration`): leaving the page ends the reading, never the answer. Only the
stop request, the hard timeout or the end of the process end a generation early; the process ending saves
the answer as ``failed`` (``interrupted``).

A reader that sees nothing new for a while checks the run in the database: one no longer ``running`` while its
log has no end mark finished without the log (the reader ends; the client reads the messages). Nothing new for
longer than the hard timeout means the process that ran it is gone: the reader ends with ``interrupted``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, Final
from uuid import UUID

from plummy.application.chat.runs import RUN_NOT_FOUND
from plummy.application.chat.send import INTERRUPTED, ChatEvent, Generation
from plummy.application.errors import GenerationFinishedError, NotFoundError, ServiceUnavailableError
from plummy.application.ports import (
    END_OF_EVENTS,
    ChatEventLog,
    ChatEventLogUnavailableError,
    LoggedChatEvent,
    UnitOfWorkFactory,
)
from plummy.application.security import SecurityContext
from plummy.domain.chat import RunStatus
from plummy.domain.identity import Permission

logger = logging.getLogger(__name__)

FINISHED_TTL_SECONDS: Final = 600  # a client coming back within 10 minutes still gets the whole stream
READ_BLOCK_MS: Final = 1000  # below the Redis client's socket timeout
QUIET_CHECK_SECONDS: Final = 30.0  # longer than the title step after the answer (ADR-037: 15 s)
INTERRUPTED_MESSAGE: Final = "The answer was interrupted. The partial answer is kept."
START: Final = "0"

type Serializer = Callable[[ChatEvent], tuple[str, dict[str, Any]]]


def interrupted_event() -> tuple[str, dict[str, Any]]:
    return "error", {
        "code": INTERRUPTED,
        "message": INTERRUPTED_MESSAGE,
        "retryable": True,
        "correlation_id": None,
    }


class BackgroundGenerations:
    """The generations running in this process; :meth:`shutdown` interrupts those still running."""

    def __init__(self, log: ChatEventLog, *, finished_ttl_seconds: int = FINISHED_TTL_SECONDS) -> None:
        self._log = log
        self._ttl = finished_ttl_seconds
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def running(self) -> int:
        return len(self._tasks)

    def start(self, generation: Generation, serialize: Serializer) -> asyncio.Task[None]:
        task = asyncio.ensure_future(self._run(generation, serialize))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _append(self, run_id: UUID, name: str, data: dict[str, Any], state: dict[str, bool]) -> None:
        """A log that fails does not stop the answer: it is still saved; readers fall back to the messages."""
        if state["log_failed"]:
            return
        try:
            await self._log.append(run_id, name, data)
        except ChatEventLogUnavailableError:
            state["log_failed"] = True
            logger.warning("chat events not logged", extra={"generation_run_id": str(run_id)})

    async def _run(self, generation: Generation, serialize: Serializer) -> None:
        run_id = generation.run_id
        state = {"log_failed": False}
        try:
            async for event in generation.events():
                name, data = serialize(event)
                await self._append(run_id, name, data, state)
        except asyncio.CancelledError:
            # The process is stopping: the generation saved its answer as interrupted; readers learn it too.
            name, data = interrupted_event()
            await asyncio.shield(self._append(run_id, name, data, state))
            await asyncio.shield(self._finish(run_id))
            raise
        except Exception as exc:  # a defect after the answer was saved; the readers must not wait forever
            logger.error("background generation failed", extra={"error_type": type(exc).__name__})
            name, data = interrupted_event()
            await self._append(run_id, name, data, state)
        await self._finish(run_id)

    async def _finish(self, run_id: UUID) -> None:
        try:
            await self._log.finish(run_id, ttl_seconds=self._ttl)
        except ChatEventLogUnavailableError:
            logger.warning("chat events not closed", extra={"generation_run_id": str(run_id)})

    async def shutdown(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
            logger.info("generations interrupted at shutdown", extra={"count": len(tasks)})


class FollowGeneration:
    """Reads the events of a generation: right after sending (``POST /chat/stream``) or again later
    (``GET /chat/runs/{id}/stream``, owner only)."""

    def __init__(self, uow: UnitOfWorkFactory, log: ChatEventLog, *, timeout_seconds: int) -> None:
        self._uow, self._log = uow, log
        # No event for longer than any generation may run: its process died (ADR-039 §5).
        self.stale_after_seconds = float(timeout_seconds + 60)

    async def open(self, context: SecurityContext, run_id: UUID) -> UUID:
        """Before the response: ``404`` for a run of someone else or none, ``409 generation_finished`` when
        the answer is done and its events expired (the messages hold it)."""
        context.require(Permission.CHAT_USE)
        async with self._uow() as uow:
            run = await uow.generation_runs.get_owned(run_id, context.user_id)
        if run is None:
            raise NotFoundError(RUN_NOT_FOUND)
        try:
            logged = await self._log.exists(run.id)
        except ChatEventLogUnavailableError:
            raise ServiceUnavailableError() from None
        # A running one with nothing logged yet (just started, or the log failed) is followed: the reader
        # checks the run itself.
        if not logged and run.status is not RunStatus.RUNNING:
            raise GenerationFinishedError("The answer is finished; read the conversation's messages.")
        return run.id

    async def events(
        self, run_id: UUID, *, after: str = START, quiet_check_seconds: float = QUIET_CHECK_SECONDS
    ) -> AsyncIterator[LoggedChatEvent | None]:
        """The events after ``after``; ``None`` about every second without one (for heartbeats). Ends at the
        end mark; without one, when the run is no longer running, or with an ``interrupted`` error when
        nothing came for longer than a generation may run."""
        quiet_since = checked = time.monotonic()
        while True:
            try:
                found = await self._log.read(run_id, after=after, block_ms=READ_BLOCK_MS)
            except ChatEventLogUnavailableError:
                logger.warning("chat events unavailable", extra={"generation_run_id": str(run_id)})
                return
            if found:
                quiet_since = checked = time.monotonic()
                for event in found:
                    if event.name == END_OF_EVENTS:
                        return
                    after = event.id
                    yield event
                continue
            yield None
            now = time.monotonic()
            if now - quiet_since >= self.stale_after_seconds:
                name, data = interrupted_event()
                yield LoggedChatEvent("", name, data)
                return
            if now - checked >= quiet_check_seconds:
                checked = now
                if not await self._still_running(run_id):
                    return

    async def _still_running(self, run_id: UUID) -> bool:
        async with self._uow() as uow:
            run = await uow.generation_runs.get(run_id)
        return run is not None and run.status is RunStatus.RUNNING
