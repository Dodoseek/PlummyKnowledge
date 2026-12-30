"""Installing and deleting the local embedding model (ADR-043 §4) on the ``models`` queue, in the ``worker``.

The message is ``[operation_id]`` of a committed row; the use case re-checks it. ``requeue_jobs`` sends an
operation again when its message was lost.
"""

from __future__ import annotations

import asyncio
from typing import Any, Final
from uuid import UUID

from celery import shared_task

from plummy.application.local_models.operation import OperationOutcome
from plummy.composition import model_operation_runner
from plummy.core.config import get_settings
from plummy.workers.app import MODEL_OPERATION_TASK

RETRY_SECONDS: Final = 30


async def run_operation(operation_id: UUID) -> OperationOutcome:
    async with model_operation_runner(get_settings()) as runner:
        return await runner.execute(operation_id)


def _run_operation(task: Any, operation_id: str) -> str:
    try:
        outcome = asyncio.run(run_operation(UUID(operation_id)))
    except OSError as exc:  # database or volume briefly unavailable
        raise task.retry(countdown=RETRY_SECONDS, exc=exc) from None
    if outcome is OperationOutcome.RETRY:  # the model is answering; it is unloaded afterwards
        raise task.retry(countdown=RETRY_SECONDS)
    return outcome.value


# A run downloads for 20 minutes at most and returns to the queue; the rest is checksums and one model load.
run_model_operation = shared_task(
    name=MODEL_OPERATION_TASK, bind=True, max_retries=20, soft_time_limit=40 * 60, time_limit=41 * 60
)(_run_operation)
