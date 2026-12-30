"""The background operation of the local model: install it or delete it (ADR-043 §4).

The database row says what is wanted (``status``, ``operation_id``); the message carries only the ID. One run
at a time holds the lease and renews it every few seconds together with the progress. A cancel replaces
``operation_id``: the renewal then changes nothing and the run stops, and the cleanup waits until it has.

A long download returns to the queue from time to time, so it never reaches the time limit of the task and
other work gets its turn. Interrupted runs go on where they stopped.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from plummy.application.local_models.ports import (
    MODEL_BUSY,
    LocalModelRuntime,
    LocalRuntimeError,
    LocalRuntimeUnavailableError,
    ModelFiles,
    ModelInstallError,
)
from plummy.application.ports import Clock, JobQueue, JobQueueUnavailableError, UnitOfWorkFactory
from plummy.core.ids import new_id
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.local_models import InstallationStatus, InstallStage, LocalModel, LocalModelSpec

logger = logging.getLogger(__name__)

LEASE: Final = timedelta(minutes=2)
HEARTBEAT_SECONDS: Final = 2.0
DOWNLOAD_BUDGET_SECONDS: Final = 20 * 60.0
RESEND_IDLE: Final = timedelta(minutes=2)
TRIAL_TEXT: Final = "PlummyKnowledge: проверка модели / model check"
TRIAL_ATTEMPTS: Final = 6
TRIAL_PAUSE_SECONDS: Final = 10.0


class OperationOutcome(StrEnum):
    DONE = "done"
    FAILED = "failed"  # stored with its code; the user decides
    SKIPPED = "skipped"  # another run is doing it, or it is over
    SUPERSEDED = "superseded"  # cancelled
    CONTINUES = "continues"  # returned to the queue
    RETRY = "retry"  # the model is in use; the caller tries again later


class _SupersededError(Exception):
    pass


@dataclass(slots=True)
class _Run:
    operation_id: UUID
    lease_id: UUID
    model: LocalModel
    stage: InstallStage | None
    downloaded_bytes: int = 0
    finishing: bool = False  # the result is being written: a renewal has nothing left to renew

    @property
    def status(self) -> InstallationStatus:
        if self.stage is None:
            return InstallationStatus.DELETING
        downloading = self.stage is InstallStage.DOWNLOAD
        return InstallationStatus.DOWNLOADING if downloading else InstallationStatus.VERIFYING

    def received(self, size: int) -> None:
        self.downloaded_bytes = max(0, self.downloaded_bytes + size)


class RunModelOperation:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        files: ModelFiles,
        runtime: LocalModelRuntime,
        queue: JobQueue,
        clock: Clock,
        spec: LocalModelSpec,
        *,
        heartbeat: float = HEARTBEAT_SECONDS,
        budget: float = DOWNLOAD_BUDGET_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._uow, self._files, self._runtime, self._queue = uow, files, runtime, queue
        self._clock, self._spec = clock, spec
        self._heartbeat, self._budget, self._sleep = heartbeat, budget, sleep

    async def execute(self, operation_id: UUID) -> OperationOutcome:
        run = await self._take(operation_id)
        if run is None:
            return OperationOutcome.SKIPPED
        work = asyncio.create_task(self._delete(run) if run.stage is None else self._install(run))
        try:
            outcome = await self._watch(run, work)
        except _SupersededError:
            outcome = OperationOutcome.SUPERSEDED
        finally:
            if not work.done():
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
            await self._release(run)
        logger.info("model operation", extra={"operation_id": str(operation_id), "outcome": outcome.value})
        if outcome is OperationOutcome.CONTINUES:
            try:
                await self._queue.enqueue_model_operation(operation_id)
            except JobQueueUnavailableError:
                logger.warning("model operation not published")  # the periodic task sends it again
        return outcome

    async def _take(self, operation_id: UUID) -> _Run | None:
        """The lease. A cleanup waits for the cancelled run to let go of the files."""
        give_up = time.monotonic() + LEASE.total_seconds() + 5
        while True:
            async with self._uow() as uow:
                model = await uow.local_models.get_for_update(self._spec.key)
                if model is None or model.operation_id != operation_id:
                    return None
                now = self._clock.now()
                if model.lease_expires_at is None or model.lease_expires_at <= now:
                    lease_id = model.lease_id = new_id()
                    model.lease_expires_at = now + LEASE
                    await uow.local_models.save(model)
                    await uow.commit()
                    stage = None if model.status is InstallationStatus.DELETING else InstallStage.DOWNLOAD
                    return _Run(operation_id, lease_id, model, stage, model.downloaded_bytes)
            if model.status is not InstallationStatus.DELETING or time.monotonic() >= give_up:
                return None
            await self._sleep(0.5)

    async def _watch(self, run: _Run, work: asyncio.Task[OperationOutcome]) -> OperationOutcome:
        deadline = time.monotonic() + self._budget
        while True:
            done, _ = await asyncio.wait({work}, timeout=self._heartbeat)
            if done:
                return work.result()
            try:
                await self._renew(run)
            except _SupersededError:
                if run.finishing:
                    return await work
                raise
            if run.stage is InstallStage.DOWNLOAD and time.monotonic() >= deadline:
                return OperationOutcome.CONTINUES

    async def _renew(self, run: _Run) -> None:
        async with self._uow() as uow:
            renewed = await uow.local_models.renew(
                self._spec.key,
                run.operation_id,
                run.lease_id,
                status=run.status,
                stage=run.stage,
                downloaded_bytes=min(run.downloaded_bytes, self._spec.size),
                expires_at=self._clock.now() + LEASE,
            )
            await uow.commit()
        if not renewed:
            raise _SupersededError

    async def _release(self, run: _Run) -> None:
        async with self._uow() as uow:
            await uow.local_models.release(self._spec.key, run.lease_id)
            await uow.commit()

    # --- install -----------------------------------------------------------------------------------------

    async def _install(self, run: _Run) -> OperationOutcome:
        try:
            run.downloaded_bytes = await self._files.prepare()
            for file in self._spec.files:
                await self._files.download(file, run.received)
            run.stage = InstallStage.CHECKSUM
            await self._renew(run)
            await self._files.verify()
            await self._files.install()
        except ModelInstallError as exc:
            with suppress(OSError):
                await self._files.remove()
            return await self._finish(run, InstallationStatus.ERROR, exc.code)
        run.stage = InstallStage.TRIAL
        await self._renew(run)
        try:
            await self._trial(run.model)
        except ModelInstallError as exc:
            # The files are the right ones: another attempt checks them again instead of downloading.
            return await self._finish(run, InstallationStatus.ERROR, exc.code)
        return await self._finish(run, InstallationStatus.INSTALLED)

    async def _trial(self, model: LocalModel) -> None:
        """The inference service loads these files and embeds a text; then the memory is free again."""
        attempt = 1
        while True:
            try:
                await self._runtime.unload()  # a copy loaded earlier would say nothing about the files
                result = await self._runtime.embed(
                    [TRIAL_TEXT],
                    max_tokens=model.max_tokens,
                    batch_size=1,
                    auto_unload_seconds=model.auto_unload_seconds,
                    interactive=True,
                )
                break
            except LocalRuntimeUnavailableError as exc:
                if attempt >= TRIAL_ATTEMPTS:
                    raise ModelInstallError(exc.code) from None
                attempt += 1
                await self._sleep(TRIAL_PAUSE_SECONDS)
            except LocalRuntimeError as exc:
                raise ModelInstallError(exc.code) from None
        [vector] = result.dense if len(result.dense) == 1 else [[]]
        length = math.sqrt(sum(value * value for value in vector))
        if len(vector) != self._spec.dimensions or not math.isclose(length, 1.0, abs_tol=0.01):
            raise ModelInstallError("invalid_vectors")
        try:
            await self._runtime.unload()
        except LocalRuntimeError as exc:
            logger.warning("model not unloaded after the trial", extra={"code": exc.code})

    # --- delete ------------------------------------------------------------------------------------------

    async def _delete(self, run: _Run) -> OperationOutcome:
        await self._files.withdraw()  # nothing can load the model any more
        try:
            await self._runtime.unload()
        except LocalRuntimeUnavailableError:
            pass  # the service is off, and so is the model
        except LocalRuntimeError as exc:
            if exc.code == MODEL_BUSY:
                return OperationOutcome.RETRY
            raise
        await self._files.remove()
        return await self._finish(run, InstallationStatus.NOT_DOWNLOADED)

    async def _finish(
        self, run: _Run, status: InstallationStatus, error_code: str | None = None
    ) -> OperationOutcome:
        run.finishing = True
        async with self._uow() as uow:
            model = await uow.local_models.get_for_update(self._spec.key)
            if model is None or model.operation_id != run.operation_id or model.lease_id != run.lease_id:
                return OperationOutcome.SUPERSEDED
            model.end(status, error_code=error_code)
            if status is InstallationStatus.INSTALLED:
                model.installed_at = self._clock.now()
                model.revision, model.downloaded_bytes = self._spec.revision, self._spec.size
            await uow.local_models.save(model)
            if status is not InstallationStatus.NOT_DOWNLOADED:  # a deletion was recorded with its request
                await uow.audit.record(self._audit(model, status, error_code))
            await uow.commit()
        if error_code is not None:
            logger.error("the model was not installed", extra={"code": error_code})
            return OperationOutcome.FAILED
        return OperationOutcome.DONE

    def _audit(self, model: LocalModel, status: InstallationStatus, error_code: str | None) -> AuditEntry:
        installed = status is InstallationStatus.INSTALLED
        details: dict[str, str | int | bool] = {"model": self._spec.model_id}
        if error_code is not None:
            details["error_code"] = error_code
        return AuditEntry(
            action=AuditAction.LOCAL_MODEL_INSTALLED
            if installed
            else AuditAction.LOCAL_MODEL_DOWNLOAD_FAILED,
            outcome=AuditOutcome.SUCCESS if installed else AuditOutcome.FAILURE,
            actor_type=ActorType.WORKER,
            actor_user_id=model.requested_by,
            target_type="local_model",
            details=details,
        )


class ResendModelOperation:
    """Periodic: an operation whose message was lost or whose worker died goes on."""

    def __init__(self, uow: UnitOfWorkFactory, queue: JobQueue, clock: Clock, spec: LocalModelSpec) -> None:
        self._uow, self._queue, self._clock, self._spec = uow, queue, clock, spec

    async def execute(self) -> bool:
        now = self._clock.now()
        async with self._uow() as uow:
            model = await uow.local_models.get(self._spec.key)
        if model is None or model.operation_id is None or model.updated_at > now - RESEND_IDLE:
            return False
        if model.lease_expires_at is not None and model.lease_expires_at > now:
            return False
        try:
            await self._queue.enqueue_model_operation(model.operation_id)
        except JobQueueUnavailableError:
            return False
        logger.info("model operation published again")
        return True
