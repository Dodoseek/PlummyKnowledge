"""``JobQueue`` on Celery (Redis broker). The message body is the job ID only (ADR-008)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from kombu.exceptions import OperationalError

from plummy.application.ports import JobQueueUnavailableError
from plummy.core.config import Settings
from plummy.domain.mail import MailTemplate
from plummy.workers.app import (
    BILLING_SYNC_TASK,
    CONNECTORS_QUEUE,
    DEFAULT_NAMESPACE,
    DELETE_VECTORS_TASK,
    EMBEDDING_MIGRATION_TASK,
    EMBEDDINGS_QUEUE,
    INDEXING_TASK,
    INGESTION_QUEUE,
    INGESTION_TASK,
    MAIL_QUEUE,
    MAIL_TASK,
    MAINTENANCE_QUEUE,
    MODEL_OPERATION_TASK,
    MODELS_QUEUE,
    PURGE_TASK,
    SYNC_TASK,
    USAGE_RECALCULATE_TASK,
    VECTOR_INDEX_TASK,
    close_celery_app,
    create_celery_app,
)


class CeleryJobQueue:
    def __init__(self, settings: Settings, *, namespace: str = DEFAULT_NAMESPACE) -> None:
        self._app: Any = create_celery_app(settings, namespace=namespace)

    async def enqueue_ingestion(self, job_id: UUID) -> str:
        return await self._send(INGESTION_TASK, job_id, INGESTION_QUEUE)

    async def enqueue_indexing(self, job_id: UUID) -> str:
        return await self._send(INDEXING_TASK, job_id, EMBEDDINGS_QUEUE)

    async def enqueue_vector_index(self, profile_id: UUID) -> str:
        return await self._send(VECTOR_INDEX_TASK, profile_id, MAINTENANCE_QUEUE)

    async def enqueue_embedding_migration(self, migration_id: UUID) -> str:
        return await self._send(EMBEDDING_MIGRATION_TASK, migration_id, MAINTENANCE_QUEUE)

    async def enqueue_model_operation(self, operation_id: UUID) -> str:
        return await self._send(MODEL_OPERATION_TASK, operation_id, MODELS_QUEUE)

    async def enqueue_vector_deletion(self, profile_id: UUID) -> str:
        return await self._send(DELETE_VECTORS_TASK, profile_id, MAINTENANCE_QUEUE)

    async def enqueue_purge(self, document_id: UUID) -> str:
        return await self._send(PURGE_TASK, document_id, MAINTENANCE_QUEUE)

    async def enqueue_sync(self, job_id: UUID) -> str:
        return await self._send(SYNC_TASK, job_id, CONNECTORS_QUEUE)

    async def enqueue_usage_recalculation(self, job_id: UUID) -> str:
        return await self._send(USAGE_RECALCULATE_TASK, job_id, MAINTENANCE_QUEUE)

    async def enqueue_billing_sync(self, provider_id: UUID, *, requested_by: UUID | None) -> str:
        args = [str(provider_id), str(requested_by) if requested_by else None]
        try:
            result = await asyncio.to_thread(
                self._app.send_task, BILLING_SYNC_TASK, args=args, queue=CONNECTORS_QUEUE
            )
        except (OperationalError, OSError) as exc:
            raise JobQueueUnavailableError(str(type(exc).__name__)) from None
        return str(result.id)

    async def enqueue_mail(self, template: MailTemplate, params: Mapping[str, str]) -> None:
        """The only messages with something other than an ID (ADR-028 §4): the parameters (addresses) are
        masked in the task's ``argsrepr``, so worker logs and monitoring never show them."""
        try:
            await asyncio.to_thread(
                self._app.send_task,
                MAIL_TASK,
                args=[template.value, dict(params)],
                queue=MAIL_QUEUE,
                argsrepr=f"[{template.value!r}, '***']",
            )
        except (OperationalError, OSError) as exc:
            raise JobQueueUnavailableError(str(type(exc).__name__)) from None

    async def _send(self, task: str, object_id: UUID, queue: str) -> str:
        try:
            # ``send_task`` blocks on the broker connection; keep it off the event loop.
            result = await asyncio.to_thread(self._app.send_task, task, args=[str(object_id)], queue=queue)
        except (OperationalError, OSError) as exc:
            raise JobQueueUnavailableError(str(type(exc).__name__)) from None
        return str(result.id)

    def close(self) -> None:
        close_celery_app(self._app)
