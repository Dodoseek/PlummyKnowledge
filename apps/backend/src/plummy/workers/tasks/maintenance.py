"""Maintenance tasks (``maintenance`` queue). Idempotent: running one twice changes nothing.

The periodic ones are sent by the ``scheduler`` service (Celery beat, ``BEAT_SCHEDULE``); a run that misses
its slot expires instead of piling up behind an outage.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any
from uuid import UUID

from celery import shared_task

from plummy.composition import (
    MaintenanceServices,
    maintenance_runner,
    update_check_runner,
    vector_index_runner,
)
from plummy.core.config import get_settings
from plummy.workers.app import (
    BILLING_SCHEDULE_TASK,
    CHECK_UPDATES_TASK,
    CLEANUP_QUARANTINE_TASK,
    DELETE_VECTORS_TASK,
    EMBEDDING_MIGRATION_TASK,
    EMBEDDING_MIGRATIONS_TASK,
    PRUNE_VERSIONS_TASK,
    PURGE_TASK,
    REQUEUE_JOBS_TASK,
    SCHEDULE_SYNCS_TASK,
    SWEEP_CHAT_TASK,
    SWEEP_DELETED_TASK,
    USAGE_RECALCULATE_TASK,
    USAGE_ROLLUP_TASK,
    VECTOR_INDEX_TASK,
)


async def ensure_vector_index(profile_id: UUID) -> bool:
    async with vector_index_runner(get_settings()) as use_case:
        return await use_case.execute(profile_id)


async def _maintenance[T](run: Callable[[MaintenanceServices], Coroutine[Any, Any, T]]) -> T:
    async with maintenance_runner(get_settings()) as services:
        return await run(services)


def _retrying[T](task: Any, run: Callable[[], Coroutine[Any, Any, T]], *, countdown: int) -> T:
    try:
        return asyncio.run(run())
    except OSError as exc:  # database, broker or storage briefly unavailable
        raise task.retry(countdown=countdown, exc=exc) from None


def _ensure_vector_index(task: Any, profile_id: str) -> bool:
    """ADR-017 §2. The ID comes from the database (KB creation, the index phase), not from a request."""
    return _retrying(task, lambda: ensure_vector_index(UUID(profile_id)), countdown=60)


def _purge_document(task: Any, document_id: str) -> bool:
    """The ID comes from a committed deletion (the API or the sweep); the use case re-checks it."""
    target = UUID(document_id)
    return _retrying(task, lambda: _maintenance(lambda s: s.purge.execute(target)), countdown=60)


def _advance_embedding_migration(task: Any, migration_id: str) -> str | None:
    """ADR-042. The ID comes from a committed row; the use case re-checks its state."""
    target = UUID(migration_id)
    status = _retrying(
        task, lambda: _maintenance(lambda s: s.embedding_migrations.execute(target)), countdown=30
    )
    return status.value if status is not None else None


def _embedding_migrations(task: Any) -> int:
    return _retrying(task, lambda: _maintenance(lambda s: s.embedding_migrations.execute_all()), countdown=30)


def _delete_profile_vectors(task: Any, profile_id: str) -> int:
    """ADR-042 §4. Every batch re-checks that no knowledge base uses the profile."""
    target = UUID(profile_id)
    return _retrying(task, lambda: _maintenance(lambda s: s.delete_vectors.execute(target)), countdown=60)


def _cleanup_quarantine(task: Any) -> int:
    return _retrying(task, lambda: _maintenance(lambda s: s.cleanup_quarantine.execute()), countdown=300)


def _requeue_jobs(task: Any) -> int:
    return _retrying(task, lambda: _maintenance(_lost_work), countdown=60)


async def _lost_work(services: MaintenanceServices) -> int:
    resent = await services.resend_model_operation.execute()  # ADR-043 §4
    return await services.requeue.execute() + int(resent)


def _sweep_deleted(task: Any) -> int:
    return _retrying(task, lambda: _maintenance(lambda s: s.sweep_deleted.execute()), countdown=60)


def _sweep_chat(task: Any) -> int:
    return _retrying(task, lambda: _maintenance(lambda s: s.sweep_chat.execute()), countdown=60)


def _schedule_syncs(task: Any) -> int:
    """ADR-020 §8: sync jobs for sources whose time has come; lost and stalled jobs are sent again."""
    return _retrying(task, lambda: _maintenance(lambda s: s.schedule_syncs.execute()), countdown=30)


def _prune_versions(task: Any) -> int:
    """DATABASE_SCHEMA.md §8: old outdated versions and unused chunk sets; returns the versions removed."""
    return _retrying(task, lambda: _maintenance(lambda s: _versions(s)), countdown=300)


async def _versions(services: MaintenanceServices) -> int:
    return (await services.prune_versions.execute()).versions


def _usage_rollup(task: Any) -> int:
    """ADR-031 §3: the hourly and daily sums of the last hours rebuilt from the events; returns the rows."""
    return _retrying(task, lambda: _maintenance(lambda s: _rollups(s)), countdown=60)


async def _rollups(services: MaintenanceServices) -> int:
    report = await services.usage_rollups.refresh_recent()
    await services.usage_resend.execute()  # recalculation jobs the broker lost
    await services.usage_limits.execute()  # thresholds of spending limits (ADR-031 §9)
    return report.hourly_rows + report.daily_rows


def _usage_recalculate(task: Any, job_id: str) -> str | None:
    """ADR-031 §4. The ID comes from a committed job row; the use case re-checks its state."""
    target = UUID(job_id)
    status = _retrying(
        task, lambda: _maintenance(lambda s: s.usage_recalculate.execute(target)), countdown=60
    )
    return status.value if status is not None else None


def _billing_schedule(task: Any) -> int:
    """ADR-031 §6: a billing sync for every provider with billing on that was not synced this hour."""
    return _retrying(task, lambda: _maintenance(lambda s: s.billing_schedule.execute()), countdown=60)


def _check_updates(task: Any) -> str | None:
    """ADR-041 §7: the newest release on GitHub, only with UPDATE_CHECK_ENABLED (otherwise no request).
    Network errors are part of the result, not retries: the next run comes in a few hours."""
    return _retrying(task, _updates, countdown=300)


async def _updates() -> str | None:
    async with update_check_runner(get_settings()) as use_case:
        result = await use_case.execute()
    if result is None:
        return None
    return result.error.value if result.error is not None else "ok"


run_ensure_vector_index = shared_task(
    name=VECTOR_INDEX_TASK, bind=True, max_retries=10, soft_time_limit=60 * 60, time_limit=61 * 60
)(_ensure_vector_index)
run_purge_document = shared_task(name=PURGE_TASK, bind=True, max_retries=10)(_purge_document)
run_advance_embedding_migration = shared_task(name=EMBEDDING_MIGRATION_TASK, bind=True, max_retries=5)(
    _advance_embedding_migration
)
run_embedding_migrations = shared_task(name=EMBEDDING_MIGRATIONS_TASK, bind=True, max_retries=1)(
    _embedding_migrations
)
run_delete_profile_vectors = shared_task(
    name=DELETE_VECTORS_TASK, bind=True, max_retries=5, soft_time_limit=60 * 60, time_limit=61 * 60
)(_delete_profile_vectors)
run_cleanup_quarantine = shared_task(name=CLEANUP_QUARANTINE_TASK, bind=True, max_retries=2)(
    _cleanup_quarantine
)
run_requeue_jobs = shared_task(name=REQUEUE_JOBS_TASK, bind=True, max_retries=2)(_requeue_jobs)
run_sweep_deleted = shared_task(name=SWEEP_DELETED_TASK, bind=True, max_retries=2)(_sweep_deleted)
run_sweep_chat = shared_task(name=SWEEP_CHAT_TASK, bind=True, max_retries=2)(_sweep_chat)
run_schedule_syncs = shared_task(name=SCHEDULE_SYNCS_TASK, bind=True, max_retries=1)(_schedule_syncs)
run_prune_versions = shared_task(name=PRUNE_VERSIONS_TASK, bind=True, max_retries=2)(_prune_versions)
run_usage_rollup = shared_task(name=USAGE_ROLLUP_TASK, bind=True, max_retries=2)(_usage_rollup)
run_usage_recalculate = shared_task(
    name=USAGE_RECALCULATE_TASK, bind=True, max_retries=3, soft_time_limit=60 * 60, time_limit=61 * 60
)(_usage_recalculate)
run_billing_schedule = shared_task(name=BILLING_SCHEDULE_TASK, bind=True, max_retries=1)(_billing_schedule)
run_check_updates = shared_task(name=CHECK_UPDATES_TASK, bind=True, max_retries=1)(_check_updates)
