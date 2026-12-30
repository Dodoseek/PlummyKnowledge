"""Moving knowledge bases to another embedding profile (ADR-042).

- ``StartEmbeddingMigration`` records the move; nothing changes for search yet.
- ``AdvanceEmbeddingMigration`` runs on the ``maintenance`` queue: it creates ``embed`` jobs for the documents
  that lack vectors of the target profile, a limited number at a time, so new uploads are not stuck behind
  them; when no vector is missing it switches the knowledge bases and their assistants in one transaction.
- Documents that could not be embedded hold the switch until they are retried or deleted.

Locks. A switch takes the migration, then the assistants, then the knowledge bases. The index phase takes the
knowledge bases (shared) before the document it activates, so a document cannot become searchable without the
vectors of the profile its knowledge bases use. A change of an assistant takes its knowledge bases (shared)
before it looks for a running migration, so an assistant never joins one half-way.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.errors import (
    EmbeddingMigrationGroupError,
    EmbeddingMigrationRunningError,
    InvalidInputError,
    InvalidStateError,
    NotFoundError,
)
from plummy.application.ingestion.dispatch import enforce_expensive_limit, publish
from plummy.application.knowledge.profiles import require_usable_profile
from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import (
    Clock,
    JobQueue,
    JobQueueUnavailableError,
    RateLimiter,
    UniqueViolationError,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.security import ClientInfo, SecurityContext
from plummy.core.ids import new_id
from plummy.domain.ai import EmbeddingProfileStatus
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.documents import IngestionJob, JobKind, JobStage, JobStatus
from plummy.domain.embedding_migrations import (
    MAX_MIGRATION_KNOWLEDGE_BASES,
    EmbeddingMigration,
    EmbeddingMigrationItem,
    EmbeddingMigrationStatus,
    MigrationProgress,
    closed_group,
    embed_job_key,
)
from plummy.domain.identity import Permission
from plummy.domain.knowledge import KnowledgeBase

logger = logging.getLogger(__name__)

MIGRATION_NOT_FOUND: Final = "Embedding migration not found."
TARGET_FIELD: Final = "target_profile_id"
KNOWLEDGE_BASES_FIELD: Final = "knowledge_base_ids"
EMBED_ATTEMPTS: Final = 5
# Jobs of one migration on the ``embeddings`` queue; more are added when few are left.
MAX_IN_FLIGHT: Final = 100
LOW_WATER: Final = 20
# With this many refused documents the cause is not the documents (a wrong key, a stopped model): wait.
PAUSE_AFTER_BLOCKED: Final = 25
BLOCKED_SHOWN: Final = 20
CANCELLED_CODE: Final = "embedding_migration_cancelled"


@dataclass(frozen=True, slots=True)
class EmbeddingMigrationView:
    migration: EmbeddingMigration
    progress: MigrationProgress | None  # only while it runs


async def _view(uow: UnitOfWork, migration: EmbeddingMigration) -> EmbeddingMigrationView:
    progress = None
    if migration.status is EmbeddingMigrationStatus.RUNNING:
        progress = await uow.embedding_migrations.progress(migration, limit=BLOCKED_SHOWN)
    return EmbeddingMigrationView(migration, progress)


async def forbid_during_migration(uow: UnitOfWork, kb_ids: Collection[UUID]) -> None:
    """For changes that would alter which knowledge bases must switch together: ``409`` while one of them is
    being moved. Keeps their profiles fixed until the caller's transaction ends."""
    ids = sorted(kb_ids)
    await uow.knowledge_bases.lock_shared(ids)
    if await uow.embedding_migrations.running_for(ids):
        raise EmbeddingMigrationRunningError()


class StartEmbeddingMigration:
    def __init__(self, uow: UnitOfWorkFactory, queue: JobQueue, limiter: RateLimiter, clock: Clock) -> None:
        self._uow, self._queue, self._limiter, self._clock = uow, queue, limiter, clock

    async def execute(
        self,
        context: SecurityContext,
        client: ClientInfo,
        target_profile_id: UUID,
        knowledge_base_ids: Sequence[UUID],
    ) -> EmbeddingMigrationView:
        context.require(Permission.KNOWLEDGE_BASES_MANAGE)
        ids = sorted(set(knowledge_base_ids))
        if not ids:
            raise InvalidInputError(KNOWLEDGE_BASES_FIELD, "required", "Choose at least one knowledge base.")
        if len(ids) > MAX_MIGRATION_KNOWLEDGE_BASES:
            raise InvalidInputError(
                KNOWLEDGE_BASES_FIELD, "too_many", f"At most {MAX_MIGRATION_KNOWLEDGE_BASES} knowledge bases."
            )
        async with self._uow() as uow:  # a request that cannot start does not use up the limit
            await self._check(uow, target_profile_id, ids)
        await enforce_expensive_limit(self._limiter)
        now = self._clock.now()
        async with self._uow() as uow:
            knowledge_bases = await self._check(uow, target_profile_id, ids)
            migration = EmbeddingMigration(
                id=new_id(),
                target_profile_id=target_profile_id,
                status=EmbeddingMigrationStatus.RUNNING,
                items=tuple(
                    EmbeddingMigrationItem(kb.id, kb.embedding_profile_id, kb.name) for kb in knowledge_bases
                ),
                requested_by=context.user_id,
                created_at=now,
                updated_at=now,
            )
            try:
                await uow.embedding_migrations.add(migration)
            except UniqueViolationError:
                raise EmbeddingMigrationRunningError() from None
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.KB_EMBEDDING_MIGRATION_STARTED,
                    target_type="embedding_migration",
                    target_id=migration.id,
                    details=_details(migration),
                )
            )
            view = await _view(uow, migration)
            await uow.commit()
        # The index exists before the vectors arrive (ADR-017 §2). The periodic task repeats a lost message.
        try:
            await self._queue.enqueue_vector_index(target_profile_id)
            await self._queue.enqueue_embedding_migration(migration.id)
        except JobQueueUnavailableError:
            logger.warning("embedding migration not published", extra={"migration_id": str(migration.id)})
        return view

    @staticmethod
    async def _check(uow: UnitOfWork, target_profile_id: UUID, ids: Sequence[UUID]) -> list[KnowledgeBase]:
        """The locked knowledge bases, if they can move to the profile together."""
        profile = await require_usable_profile(uow, target_profile_id, TARGET_FIELD)
        provider = await uow.providers.get(profile.provider_id)
        if provider is None or not provider.enabled:
            raise InvalidInputError(
                TARGET_FIELD, "provider_disabled", "The provider of the embedding profile is disabled."
            )
        knowledge_bases = []
        for kb_id in ids:
            kb = await uow.knowledge_bases.get_for_update(kb_id)
            if kb is None:
                raise InvalidInputError(
                    KNOWLEDGE_BASES_FIELD, "unknown_knowledge_base", "A knowledge base does not exist."
                )
            knowledge_bases.append(kb)
        if await uow.embedding_migrations.running_for(ids):
            raise EmbeddingMigrationRunningError()
        if any(kb.embedding_profile_id == target_profile_id for kb in knowledge_bases):
            raise InvalidInputError(
                KNOWLEDGE_BASES_FIELD,
                "already_uses_profile",
                "A knowledge base already uses this embedding profile.",
            )
        group, assistants = await _group(uow, ids)
        missing = group - set(ids)
        if missing:
            raise EmbeddingMigrationGroupError(sorted(missing), assistants)
        if profile.max_input_tokens is not None:
            longest = await uow.embedding_migrations.longest_chunk(ids)
            if longest > profile.max_input_tokens:
                raise InvalidInputError(
                    TARGET_FIELD,
                    "chunks_exceed_model_input",
                    f"The stored text fragments are up to {longest} tokens long; "
                    f"this profile accepts {profile.max_input_tokens}.",
                )
        return knowledge_bases


async def _group(uow: UnitOfWork, ids: Sequence[UUID]) -> tuple[set[UUID], list[UUID]]:
    """Every knowledge base that has to switch together with ``ids``, and the assistants that tie them."""
    group = set(ids)
    while True:
        links = await uow.embedding_migrations.assistants_of(sorted(group))
        wider = closed_group(group, links.values())
        if wider == group:
            return group, sorted(links)
        group = wider


class ListEmbeddingMigrations:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(
        self, context: SecurityContext, page: PageRequest, *, status: EmbeddingMigrationStatus | None = None
    ) -> Page[EmbeddingMigrationView]:
        context.require(Permission.KNOWLEDGE_BASES_MANAGE)
        async with self._uow() as uow:
            result = await uow.embedding_migrations.page(page, status=status)
            views = [await _view(uow, migration) for migration in result.items]
        return Page(items=views, next_cursor=result.next_cursor)


class GetEmbeddingMigration:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, migration_id: UUID) -> EmbeddingMigrationView:
        context.require(Permission.KNOWLEDGE_BASES_MANAGE)
        async with self._uow() as uow:
            migration = await uow.embedding_migrations.get(migration_id)
            if migration is None:
                raise NotFoundError(MIGRATION_NOT_FOUND)
            return await _view(uow, migration)


async def _running(uow: UnitOfWork, migration_id: UUID) -> EmbeddingMigration:
    migration = await uow.embedding_migrations.get_for_update(migration_id)
    if migration is None:
        raise NotFoundError(MIGRATION_NOT_FOUND)
    if migration.status is not EmbeddingMigrationStatus.RUNNING:
        raise InvalidStateError("The embedding migration is already finished.")
    return migration


class CancelEmbeddingMigration:
    """Search stays on the current profile. Vectors already built are kept: a new migration to the same
    profile continues from them, or they are deleted with the profile's other unused vectors."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(
        self, context: SecurityContext, client: ClientInfo, migration_id: UUID
    ) -> EmbeddingMigrationView:
        context.require(Permission.KNOWLEDGE_BASES_MANAGE)
        now = self._clock.now()
        async with self._uow() as uow:
            migration = await _running(uow, migration_id)
            cancelled = await uow.embedding_migrations.cancel_jobs(migration.id, CANCELLED_CODE, at=now)
            await _finish(uow, migration, EmbeddingMigrationStatus.CANCELLED, None, now)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.KB_EMBEDDING_MIGRATION_CANCELLED,
                    target_type="embedding_migration",
                    target_id=migration.id,
                    details={**_details(migration), "jobs_cancelled": cancelled},
                )
            )
            await uow.commit()
        return EmbeddingMigrationView(migration, None)


class RetryEmbeddingMigration:
    """Documents that could not be embedded get new jobs, after the cause (a key, a limit) is fixed."""

    def __init__(self, uow: UnitOfWorkFactory, queue: JobQueue, limiter: RateLimiter) -> None:
        self._uow, self._queue, self._limiter = uow, queue, limiter

    async def execute(self, context: SecurityContext, migration_id: UUID) -> EmbeddingMigrationView:
        context.require(Permission.KNOWLEDGE_BASES_MANAGE)
        async with self._uow() as uow:
            await _running(uow, migration_id)
        await enforce_expensive_limit(self._limiter)
        async with self._uow() as uow:
            migration = await _running(uow, migration_id)
            await uow.embedding_migrations.forget_refused(migration.id)
            view = await _view(uow, migration)
            await uow.commit()
        try:
            await self._queue.enqueue_embedding_migration(migration_id)
        except JobQueueUnavailableError:
            logger.warning("embedding migration not published", extra={"migration_id": str(migration_id)})
        return view


class AdvanceEmbeddingMigration:
    """One step of a running migration; repeating it is harmless (the migration row is locked)."""

    def __init__(self, uow: UnitOfWorkFactory, queue: JobQueue, clock: Clock) -> None:
        self._uow, self._queue, self._clock = uow, queue, clock

    async def execute(self, migration_id: UUID) -> EmbeddingMigrationStatus | None:
        jobs: list[IngestionJob] = []
        async with self._uow() as uow:
            migration = await uow.embedding_migrations.get_for_update(migration_id)
            if migration is None:
                return None
            if migration.status is EmbeddingMigrationStatus.RUNNING:
                jobs = await self._step(uow, migration)
                await uow.commit()
        for job in jobs:
            if not await publish(self._uow, self._queue, job):
                break  # the sweep of unpublished jobs sends the rest
        return migration.status

    async def execute_all(self) -> int:
        """Every running migration: messages the broker lost, documents indexed meanwhile."""
        async with self._uow() as uow:
            running = await uow.embedding_migrations.running()
        for migration_id in running:
            await self.execute(migration_id)
        return len(running)

    async def _step(self, uow: UnitOfWork, migration: EmbeddingMigration) -> list[IngestionJob]:
        now = self._clock.now()
        profile = await uow.embedding_profiles.get(migration.target_profile_id)
        if profile is None or profile.status is EmbeddingProfileStatus.RETIRED:
            await self._stop(
                uow, migration, EmbeddingMigrationStatus.FAILED, "embedding_profile_unavailable", now
            )
            return []
        live = [kb_id for kb_id in migration.knowledge_base_ids if await uow.knowledge_bases.get(kb_id)]
        if not live:
            await self._stop(
                uow, migration, EmbeddingMigrationStatus.CANCELLED, "knowledge_bases_deleted", now
            )
            return []
        progress = await uow.embedding_migrations.progress(migration, limit=0)
        if progress.documents_ready == progress.documents_total:
            await self._switch(uow, migration, live, now)
            return []
        if progress.documents_blocked >= PAUSE_AFTER_BLOCKED:
            return []
        room = MAX_IN_FLIGHT - await uow.embedding_migrations.unfinished_jobs(migration.id)
        if room <= 0:
            return []
        documents = await uow.embedding_migrations.documents_to_embed(migration, limit=room)
        jobs = [_embed_job(migration, document_id, version_id, now) for document_id, version_id in documents]
        for job in jobs:
            await uow.ingestion_jobs.add(job)
        return jobs

    async def _switch(
        self, uow: UnitOfWork, migration: EmbeddingMigration, live: Sequence[UUID], now: datetime
    ) -> None:
        links = await uow.embedding_migrations.assistants_of(live)
        assistants = [a for a in sorted(links) if await uow.assistants.get_for_update(a) is not None]
        for kb_id in live:
            await uow.knowledge_bases.get_for_update(kb_id)
        # No document can be activated now: the index phase waits for these rows. Check again under the locks.
        if await uow.embedding_migrations.incomplete(migration):
            return
        links = await uow.embedding_migrations.assistants_of(live)
        if closed_group(live, links.values()) != set(live) or not set(links) <= set(assistants):
            # The group is fixed while a migration runs; only a change made around the application gets here.
            await self._stop(
                uow, migration, EmbeddingMigrationStatus.FAILED, "embedding_migration_incomplete_group", now
            )
            return
        await uow.embedding_migrations.switch(migration, assistants, at=now)
        await _finish(uow, migration, EmbeddingMigrationStatus.COMPLETED, None, now)
        await self._record(uow, migration, AuditAction.KB_EMBEDDING_MIGRATION_COMPLETED, AuditOutcome.SUCCESS)

    async def _stop(
        self,
        uow: UnitOfWork,
        migration: EmbeddingMigration,
        status: EmbeddingMigrationStatus,
        code: str,
        now: datetime,
    ) -> None:
        await uow.embedding_migrations.cancel_jobs(migration.id, CANCELLED_CODE, at=now)
        await _finish(uow, migration, status, code, now)
        failed = status is EmbeddingMigrationStatus.FAILED
        await self._record(
            uow,
            migration,
            AuditAction.KB_EMBEDDING_MIGRATION_FAILED
            if failed
            else AuditAction.KB_EMBEDDING_MIGRATION_CANCELLED,
            AuditOutcome.FAILURE if failed else AuditOutcome.SUCCESS,
        )

    @staticmethod
    async def _record(
        uow: UnitOfWork, migration: EmbeddingMigration, action: AuditAction, outcome: AuditOutcome
    ) -> None:
        details = _details(migration)
        if migration.error_code is not None:
            details["reason"] = migration.error_code
        await uow.audit.record(
            AuditEntry(
                action=action,
                outcome=outcome,
                actor_type=ActorType.WORKER,
                target_type="embedding_migration",
                target_id=migration.id,
                details=details,
            )
        )
        logger.info(
            "embedding migration finished",
            extra={"migration_id": str(migration.id), "status": str(migration.status)},
        )


async def _finish(
    uow: UnitOfWork,
    migration: EmbeddingMigration,
    status: EmbeddingMigrationStatus,
    code: str | None,
    now: datetime,
) -> None:
    migration.status, migration.error_code = status, code
    migration.finished_at = migration.updated_at = now
    await uow.embedding_migrations.finish(migration)


def _details(migration: EmbeddingMigration) -> dict[str, str | int | bool]:
    return {
        "target_profile_id": str(migration.target_profile_id),
        "knowledge_bases": len(migration.items),
    }


def _embed_job(
    migration: EmbeddingMigration, document_id: UUID, version_id: UUID, now: datetime
) -> IngestionJob:
    job_id = new_id()
    return IngestionJob(
        id=job_id,
        document_id=document_id,
        document_version_id=version_id,
        kind=JobKind.EMBED,
        status=JobStatus.QUEUED,
        stage=JobStage.EMBED,
        idempotency_key=embed_job_key(migration.id, version_id, job_id),
        attempt=0,
        max_attempts=EMBED_ATTEMPTS,
        requested_by=migration.requested_by,
        queued_at=now,
    )
