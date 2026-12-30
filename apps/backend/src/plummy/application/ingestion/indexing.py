"""Index phase of the pipeline (ADR-008 §3, stages 8-12), on the ``embeddings`` queue.

- chunk (8): the stored ``NormalizedDocument`` is chunked into a new, inactive ``chunk_set``;
- embed (9): vectors for every embedding profile of the knowledge bases that include the source,
  through the configured provider (``SafeHttpClient``, ADR-007), written batch by batch so a retry
  resumes;
- persist (10): every chunk has a vector for every profile;
- finalize (11): one transaction makes the version ``ready`` with the new set active and the document's
  current version, the previous version ``outdated`` and the job ``succeeded``: retrieval switches
  atomically.

While the knowledge bases move to another embedding profile (ADR-042) new versions get its vectors too, as far
as its provider answers; the migration builds the missing ones with ``embed`` jobs, which only run stages 9-10
for the active chunk set. The profiles the knowledge bases use are read again, under a lock, when a version is
activated: a version never becomes searchable without their vectors.

A large document at a slow local model may need longer than one task may run: the job then returns to the
queue and goes on with the chunks that have no vector yet, without using up an attempt.

Retrieval never sees a set before step 11. Rows are inserted with ``ON CONFLICT DO NOTHING``, so a retried or
concurrent run of the job never duplicates chunks or vectors (SC-09).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from plummy.application.ai.embedding import (
    EmbeddingAccess,
    EmbeddingSetupError,
    InvalidVectorError,
    checked_vector,
    embedding_access_for,
)
from plummy.application.ai.ports import (
    CancellationToken,
    ProviderError,
    ProviderGateway,
    ProviderTimeoutError,
    UsageMeter,
)
from plummy.application.errors import UsageLimitReachedError
from plummy.application.ingestion.chunking import ChunkingError, ChunkingSettings, ChunkingStrategy
from plummy.application.ingestion.dispatch import publish
from plummy.application.ingestion.parsing import NormalizedDocument
from plummy.application.ingestion.pipeline import (
    JobRunner,
    PermanentIngestionError,
    Phase,
    RunOutcome,
    TransientIngestionError,
    Work,
)
from plummy.application.knowledge.embedding_migrations import LOW_WATER
from plummy.application.ports import (
    ChunkToEmbed,
    Clock,
    JobQueue,
    JobQueueUnavailableError,
    NewEmbedding,
    UnitOfWorkFactory,
    VectorIndexManager,
)
from plummy.application.secret_storage.vault import SecretVault
from plummy.application.storage import StorageArea, StorageKey, StorageObjectNotFoundError, StorageProvider
from plummy.application.usage.limits import UsageLimitGuard, guard
from plummy.application.usage.model import UsageAttribution, UsageEvent
from plummy.application.usage.recording import NullUsageRecorder, UsageRecorder, record_usage, status_of
from plummy.domain.ai import EmbeddingProfile, EmbeddingProfileStatus
from plummy.domain.documents import DocumentVersion, JobKind, JobResult, JobStage, JobStatus
from plummy.domain.knowledge import KnowledgeBase
from plummy.domain.usage import UsageOperation

logger = logging.getLogger(__name__)

MAX_EMBEDDING_BATCH: Final = 64
MAX_EXTRACTED_BYTES: Final = 256 * 1024 * 1024
MAX_PROFILE_CHANGES: Final = 3  # knowledge bases switched while one run was embedding
# Of embedding in one run; the last call may go on a little longer. Celery stops the task after 30 minutes,
# and a job stopped that way would stay ``running``: a call with its retries is cut off before that.
RUN_BUDGET_SECONDS: Final = 20 * 60
LAST_CALL_SECONDS: Final = 8 * 60
# For the vectors of a running migration, before a new version becomes searchable.
AHEAD_BUDGET_SECONDS: Final = 60


class _OutOfTimeError(Exception):
    """The run has embedded for as long as it may; what it wrote stays."""


class RunIndexingJob(JobRunner):
    phase = Phase.INDEX

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        storage: StorageProvider,
        clock: Clock,
        *,
        chunker: ChunkingStrategy,
        gateway: ProviderGateway,
        vault: SecretVault,
        indexes: VectorIndexManager,
        jobs: JobQueue,
        usage: UsageRecorder | None = None,
        limits: UsageLimitGuard | None = None,
        budget: float = RUN_BUDGET_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(uow, storage, clock)
        self._limits = limits
        self._budget, self._monotonic = budget, monotonic
        self._deadline = monotonic() + budget
        self._chunker, self._gateway, self._vault = chunker, gateway, vault
        self._indexes, self._jobs = indexes, jobs
        self._usage = usage or NullUsageRecorder()

    def _ready_for_phase(self, version: DocumentVersion) -> bool:
        # Only after the extract phase stored the normalized document (a stray message is ignored).
        return version.extracted_storage_key is not None

    async def execute(self, job_id: UUID) -> RunOutcome:
        self._deadline = self._monotonic() + self._budget
        outcome = await super().execute(job_id)
        if outcome is not RunOutcome.RETRY:
            await self._continue_migrations(job_id)
        return outcome

    async def _continue_migrations(self, job_id: UUID) -> None:
        """A running migration of the document's knowledge bases goes on when few of its jobs are left:
        more documents to embed, or the switch. The periodic task covers a message lost here."""
        async with self._uow() as uow:
            job = await uow.ingestion_jobs.get(job_id)
            document = await uow.documents.get(job.document_id) if job is not None else None
            if document is None:
                return
            linked = await uow.knowledge_bases.linked_to_source(document.data_source_id)
            waiting = [
                migration.id
                for migration in await uow.embedding_migrations.running_for([kb.id for kb in linked])
                if await uow.embedding_migrations.unfinished_jobs(migration.id) <= LOW_WATER
            ]
        for migration_id in waiting:
            try:
                await self._jobs.enqueue_embedding_migration(migration_id)
            except JobQueueUnavailableError:
                logger.warning("embedding migration not published", extra={"migration_id": str(migration_id)})

    async def _run(self, work: Work) -> RunOutcome:
        try:
            return await self._index(work)
        except _OutOfTimeError:
            return await self._pause(work)

    async def _pause(self, work: Work) -> RunOutcome:
        async with self._uow() as uow:
            job = await self._guard(uow, work)
            job.status = JobStatus.QUEUED  # without an error: the next run is the same attempt
            await uow.ingestion_jobs.save(job)
            await uow.ingestion_jobs.set_task_id(job.id, None)
            await uow.commit()
        await publish(self._uow, self._jobs, job)
        return RunOutcome.PAUSED

    async def _index(self, work: Work) -> RunOutcome:
        if work.job.kind is JobKind.EMBED:
            return await self._add_vectors(work)
        document = await self._load_document(work.version)
        for _ in range(MAX_PROFILE_CHANGES):
            knowledge_bases = await self._linked_knowledge_bases(work)
            profiles = await self._profiles({kb.embedding_profile_id for kb in knowledge_bases})
            targets = await self._targets(knowledge_bases)
            settings = ChunkingSettings().limited_to(
                min((p.max_input_tokens for p in [*profiles, *targets] if p.max_input_tokens), default=None)
            )
            await self._set_stage(work, JobStage.CHUNK)
            chunk_set = await self._chunk(work, document, settings)
            await self._set_stage(work, JobStage.EMBED)
            for profile in profiles:
                await self._embed(work, chunk_set, profile)
            for profile in targets:
                await self._embed_ahead(work, chunk_set, profile)
            await self._set_stage(work, JobStage.PERSIST)
            await self._verify(work, chunk_set, profiles)
            await self._set_stage(work, JobStage.FINALIZE)
            outcome = await self._activate(
                work, chunk_set, document.extraction_revision, {profile.id for profile in profiles}
            )
            if outcome is not None:
                return outcome
        raise TransientIngestionError("the embedding profiles keep changing")

    async def _add_vectors(self, work: Work) -> RunOutcome:
        """An ``embed`` job: the active chunk set for the profiles its knowledge bases are moving to."""
        chunk_set = work.version.active_chunk_set
        async with self._uow() as uow:
            linked = await uow.knowledge_bases.linked_to_source(work.document.data_source_id)
            running = await uow.embedding_migrations.running_for([kb.id for kb in linked])
        profiles = await self._profiles({migration.target_profile_id for migration in running})
        if chunk_set is None or not profiles:
            return await self._finish(work, JobStatus.SUCCEEDED, result=JobResult.SKIPPED_ALREADY_PROCESSED)
        await self._set_stage(work, JobStage.EMBED)
        for profile in profiles:
            await self._embed(work, chunk_set, profile)
        await self._set_stage(work, JobStage.PERSIST)
        await self._verify(work, chunk_set, profiles)
        return await self._finish(work, JobStatus.SUCCEEDED, result=JobResult.PROCESSED)

    async def _targets(self, knowledge_bases: Sequence[KnowledgeBase]) -> list[EmbeddingProfile]:
        """Profiles the knowledge bases are moving to; a retired one is left to the migration to report."""
        used = {kb.embedding_profile_id for kb in knowledge_bases}
        async with self._uow() as uow:
            running = await uow.embedding_migrations.running_for([kb.id for kb in knowledge_bases])
            targets = sorted({migration.target_profile_id for migration in running} - used)
            found = [await uow.embedding_profiles.get(profile_id) for profile_id in targets]
        return [p for p in found if p is not None and p.status is not EmbeddingProfileStatus.RETIRED]

    async def _embed_ahead(self, work: Work, chunk_set: int, profile: EmbeddingProfile) -> None:
        """Vectors for a migration in progress. Its provider must not hold up the document: search does not
        use this profile yet, and the migration builds whatever is missing (its own job shows the error). A
        slow model gets a minute; what it managed by then stays."""
        try:
            await self._embed(work, chunk_set, profile, budget=AHEAD_BUDGET_SECONDS)
        except (PermanentIngestionError, TransientIngestionError, _OutOfTimeError) as exc:
            logger.warning(
                "document indexed without the vectors of a running migration",
                extra={"embedding_profile_id": str(profile.id), "error_type": type(exc).__name__},
            )

    async def _profiles(self, profile_ids: Collection[UUID]) -> list[EmbeddingProfile]:
        """The distinct profiles, in a stable order."""
        profiles: list[EmbeddingProfile] = []
        async with self._uow() as uow:
            for profile_id in sorted(profile_ids):
                profile = await uow.embedding_profiles.get(profile_id)
                if profile is None or profile.status is EmbeddingProfileStatus.RETIRED:
                    raise PermanentIngestionError(
                        "embedding_profile_unavailable",
                        "The embedding profile of the knowledge base is retired.",
                    )
                profiles.append(profile)
        return profiles

    async def _chunk(self, work: Work, document: NormalizedDocument, settings: ChunkingSettings) -> int:
        """Stage 8: the unfinished set of an earlier attempt, or a new one after the active set."""
        version = work.version
        async with self._uow() as uow:
            sets = await uow.chunks.chunk_sets(version.id)
        last = sets[-1] if sets else 0
        if last and last != version.active_chunk_set:
            return last  # chunks are inserted in one transaction: an existing set is complete
        chunk_set = last + 1
        try:
            drafts = self._chunker.chunk(document, settings)
        except ChunkingError as exc:
            raise PermanentIngestionError(exc.code, exc.message) from None
        if not drafts:
            raise PermanentIngestionError("no_text", "The document contains no extractable text.")
        async with self._uow() as uow:
            await self._guard(uow, work)
            await uow.chunks.add_chunks(
                document_id=work.document.id,
                version_id=version.id,
                data_source_id=work.document.data_source_id,
                chunk_set=chunk_set,
                drafts=drafts,
            )
            await uow.commit()
        return chunk_set

    async def _load_document(self, version: DocumentVersion) -> NormalizedDocument:
        key = StorageKey(version.extracted_storage_key or "")
        try:
            async with self._storage.local_path(StorageArea.DOCUMENTS, key) as path:
                data = await asyncio.to_thread(_read_json, path)
            return NormalizedDocument.from_json(data)
        except StorageObjectNotFoundError:
            raise PermanentIngestionError(
                "extraction_missing", "The extracted text is no longer available."
            ) from None
        except (ValueError, KeyError, TypeError):
            raise PermanentIngestionError(
                "extraction_invalid", "The extracted text could not be read."
            ) from None

    async def _embed(
        self, work: Work, chunk_set: int, profile: EmbeddingProfile, *, budget: float | None = None
    ) -> None:
        """Stage 9 for one profile: the chunks without a vector, batch by batch (a retry resumes).
        ``budget``: less time than the rest of the run, the last call included."""
        end, cut_off = self._deadline, self._deadline + LAST_CALL_SECONDS
        if budget is not None:
            end = cut_off = min(end, self._monotonic() + budget)
        await self._request_index(profile)
        access = await self._provider(profile)
        provider = access.provider
        batch_size = max(1, min(MAX_EMBEDDING_BATCH, provider.embedding_capabilities().max_batch))
        while True:
            async with self._uow() as uow:
                batch = await uow.chunks.without_embedding(
                    work.version.id, chunk_set, profile.id, limit=batch_size
                )
            if not batch:
                return
            now = self._monotonic()
            if now >= end:
                raise _OutOfTimeError
            try:
                await guard(self._limits, provider_ids=(profile.provider_id,))
            except UsageLimitReachedError as exc:
                # ADR-031 §9: failed without retries; an administrator restarts it after raising the limit.
                raise PermanentIngestionError(exc.code, str(exc)) from None
            try:
                vectors = await self._embed_batch(work, profile, access, batch, seconds=cut_off - now)
            except ProviderError as exc:
                if exc.retryable:
                    raise TransientIngestionError(exc.code.value) from None
                raise PermanentIngestionError(exc.code.value, exc.message) from None
            if len(vectors) != len(batch):
                raise TransientIngestionError("provider returned a different number of vectors")
            rows = [
                NewEmbedding(chunk.id, _checked(vector, profile))
                for chunk, vector in zip(batch, vectors, strict=True)
            ]
            async with self._uow() as uow:
                await self._guard(uow, work)
                await uow.chunks.add_embeddings(
                    profile_id=profile.id,
                    version_id=work.version.id,
                    data_source_id=work.document.data_source_id,
                    dimensions=profile.dimensions,
                    embeddings=rows,
                )
                await uow.commit()

    async def _request_index(self, profile: EmbeddingProfile) -> None:
        """The HNSW index should exist before vectors arrive (ADR-017 §2); it is built off this job."""
        if await self._indexes.is_ready(profile):
            return
        try:
            await self._jobs.enqueue_vector_index(profile.id)
        except JobQueueUnavailableError:
            logger.warning("vector index request not sent", extra={"embedding_profile_id": str(profile.id)})

    async def _embed_batch(
        self,
        work: Work,
        profile: EmbeddingProfile,
        access: EmbeddingAccess,
        batch: Sequence[ChunkToEmbed],
        *,
        seconds: float,
    ) -> list[list[float]]:
        """One provider call, recorded whatever its outcome (ADR-031 §2). The key makes a repeated write of
        the same attempt harmless, while a new attempt that calls the provider again is a new event."""
        meter = UsageMeter()
        failure: BaseException | None = None
        try:
            try:
                async with asyncio.timeout(seconds):
                    result = await access.provider.embed(
                        [chunk.content for chunk in batch],
                        model_id=profile.model_id,
                        cancel=CancellationToken(),
                        usage=meter,
                    )
            except TimeoutError:
                raise ProviderTimeoutError() from None
        except BaseException as exc:
            failure = exc
            raise
        finally:
            status, error_code = status_of(failure)
            await record_usage(
                self._usage,
                UsageEvent(
                    operation=UsageOperation.DOCUMENT_EMBEDDING,
                    status=status,
                    provider_id=profile.provider_id,
                    provider_type=access.provider_type,
                    model_id=profile.model_id,
                    usage=meter.report,
                    attribution=UsageAttribution(
                        document_id=work.document.id, job_id=work.job.id, embedding_profile_id=profile.id
                    ),
                    error_code=error_code,
                    idempotency_key=(
                        f"document_embedding:{work.job.id}:{work.job.attempt}:{profile.id}:{batch[0].id}"
                    ),
                ),
            )
        return result.vectors

    async def _provider(self, profile: EmbeddingProfile) -> EmbeddingAccess:
        async with self._uow() as uow:
            try:
                return await embedding_access_for(uow, self._vault, self._gateway, profile)
            except EmbeddingSetupError as exc:
                raise PermanentIngestionError(exc.code, exc.message) from None

    async def _verify(self, work: Work, chunk_set: int, profiles: Sequence[EmbeddingProfile]) -> None:
        """Stage 10: every chunk of the set has a vector for every profile."""
        async with self._uow() as uow:
            chunks = await uow.chunks.count(work.version.id, chunk_set)
            for profile in profiles:
                if await uow.chunks.embedding_count(work.version.id, chunk_set, profile.id) != chunks:
                    raise TransientIngestionError("vectors are missing")

    async def _activate(
        self, work: Work, chunk_set: int, extraction_revision: int, embedded: set[UUID]
    ) -> RunOutcome | None:
        """Stages 11-12 in one transaction: the new set becomes visible together with the finished job.

        ``None``: a knowledge base switched to a profile that is not in ``embedded``; nothing was changed.
        The knowledge bases are locked before the document, the order of their deletion."""
        now = self._clock.now()
        async with self._uow() as uow:
            linked = await uow.knowledge_bases.linked_to_source(work.document.data_source_id, lock=True)
            if not {kb.embedding_profile_id for kb in linked} <= embedded:
                return None
            document = await uow.documents.get_for_update(work.document.id)
            job = await uow.ingestion_jobs.get_for_update(work.job.id)
            if job is None or job.status.finished:
                return RunOutcome.SKIPPED  # a concurrent run finished it
            if document is None or document.deleted_at is not None:
                job.status, job.error_code, job.finished_at = JobStatus.CANCELLED, "resource_unavailable", now
                await uow.ingestion_jobs.save(job)
                await uow.commit()
                return RunOutcome.CANCELLED
            await uow.documents.activate_version(
                work.document.id,
                work.version.id,
                chunk_set=chunk_set,
                extraction_revision=extraction_revision,
                at=now,
            )
            job.status, job.result = JobStatus.SUCCEEDED, JobResult.PROCESSED
            job.error_code = job.error_message = None
            job.finished_at = now
            await uow.ingestion_jobs.save(job)
            await uow.commit()
        return RunOutcome.SUCCEEDED


def _read_json(path: Path) -> Any:
    if path.stat().st_size > MAX_EXTRACTED_BYTES:
        raise PermanentIngestionError("extraction_invalid", "The extracted text is too large.")
    return json.loads(path.read_bytes())


def _checked(vector: Sequence[float], profile: EmbeddingProfile) -> tuple[float, ...]:
    try:
        return checked_vector(vector, profile)
    except InvalidVectorError as exc:
        raise PermanentIngestionError(exc.code, exc.message) from None
