"""Moves of knowledge bases to another embedding profile on PostgreSQL (DATABASE_SCHEMA.md §5.12, ADR-042).

``_LIVE`` selects what retrieval searches (the filters of ``retrieval.py``): the current ``ready`` version of
every non-deleted document in the sources of the migration's live knowledge bases, with its active chunk set.
A migration switches only when each of those chunks has a vector of the target profile.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import bindparam, func, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import UniqueViolationError
from plummy.domain.documents import JobKind, JobStatus
from plummy.domain.embedding_migrations import (
    BlockedDocument,
    EmbeddingMigration,
    EmbeddingMigrationItem,
    EmbeddingMigrationStatus,
    MigrationProgress,
    embed_job_prefix,
)
from plummy.infrastructure.db.models import (
    AssistantKnowledgeBaseModel,
    AssistantModel,
    EmbeddingMigrationItemModel,
    EmbeddingMigrationModel,
    IngestionJobModel,
    KnowledgeBaseModel,
)
from plummy.infrastructure.db.paging import paginate

ACTIVE_ITEM_INDEX: Final = "uq_embedding_migration_items_active"
_UNFINISHED: Final = (str(JobStatus.QUEUED), str(JobStatus.RUNNING))
_REFUSED_STATUSES: Final = (str(JobStatus.FAILED), str(JobStatus.DEAD), str(JobStatus.CANCELLED))

_LIVE: Final = """
live AS (
  SELECT DISTINCT d.id AS document_id, d.filename, v.id AS version_id, v.active_chunk_set AS chunk_set
  FROM knowledge_base_sources l
  JOIN knowledge_bases kb ON kb.id = l.knowledge_base_id AND kb.deleted_at IS NULL
  JOIN data_sources s ON s.id = l.data_source_id AND s.deleted_at IS NULL
  JOIN documents d ON d.data_source_id = s.id AND d.deleted_at IS NULL
  JOIN document_versions v ON v.id = d.current_version_id AND v.status = 'ready'
    AND v.active_chunk_set IS NOT NULL
  WHERE l.knowledge_base_id = ANY(:knowledge_bases)
)
"""
_LACKS_VECTORS: Final = """
EXISTS (
  SELECT 1 FROM document_chunks c
  WHERE c.document_version_id = live.version_id AND c.chunk_set = live.chunk_set
    AND NOT EXISTS (
      SELECT 1 FROM embeddings e WHERE e.chunk_id = c.id AND e.embedding_config_id = :profile
    )
)
"""
# The newest job this migration created for the version: a finished one that left vectors missing blocks it.
_LAST_JOB: Final = """
LEFT JOIN LATERAL (
  SELECT j.id, j.status, j.error_code FROM ingestion_jobs j
  WHERE j.document_id = live.document_id AND j.document_version_id = live.version_id
    AND j.kind = 'embed' AND starts_with(j.idempotency_key, :prefix)
  ORDER BY j.queued_at DESC, j.id DESC LIMIT 1
) job ON true
"""
# Not when a sync cancelled it for a newer version: if that one fails, this version still needs its vectors.
_REFUSED: Final = (
    "(job.status IN ('failed', 'dead', 'cancelled') AND job.error_code IS DISTINCT FROM 'superseded_by_sync')"
)

_KNOWLEDGE_BASES = bindparam("knowledge_bases", type_=ARRAY(PG_UUID(as_uuid=True)))
_PROFILE = bindparam("profile", type_=PG_UUID(as_uuid=True))

# Constants only: every value is a bound parameter.
_INCOMPLETE = text(
    f"WITH {_LIVE} SELECT EXISTS (SELECT 1 FROM live WHERE {_LACKS_VECTORS})"  # noqa: S608
).bindparams(_KNOWLEDGE_BASES, _PROFILE)
_TO_EMBED = text(
    f"""
    WITH {_LIVE}
    SELECT live.document_id, live.version_id FROM live {_LAST_JOB}
    WHERE {_LACKS_VECTORS}
      AND (job.id IS NULL OR NOT {_REFUSED})
      AND NOT EXISTS (
        SELECT 1 FROM ingestion_jobs busy
        WHERE busy.document_id = live.document_id AND busy.status IN ('queued', 'running')
      )
    ORDER BY live.document_id LIMIT :limit
    """  # noqa: S608
).bindparams(_KNOWLEDGE_BASES, _PROFILE)
_COUNTS = text(
    f"""
    WITH {_LIVE}, state AS (
      SELECT {_LACKS_VECTORS} AS lacking, coalesce({_REFUSED}, false) AS refused FROM live {_LAST_JOB}
    )
    SELECT count(*) AS total, count(*) FILTER (WHERE NOT lacking) AS ready,
      count(*) FILTER (WHERE lacking AND refused) AS blocked
    FROM state
    """  # noqa: S608
).bindparams(_KNOWLEDGE_BASES, _PROFILE)
_BLOCKED = text(
    f"""
    WITH {_LIVE}
    SELECT live.document_id, live.filename, job.id AS job_id, job.error_code FROM live {_LAST_JOB}
    WHERE {_REFUSED} AND {_LACKS_VECTORS}
    ORDER BY live.filename, live.document_id LIMIT :limit
    """  # noqa: S608
).bindparams(_KNOWLEDGE_BASES, _PROFILE)
_LONGEST_CHUNK = text(
    f"""
    WITH {_LIVE}
    SELECT coalesce(max(c.token_count), 0) FROM live
    JOIN document_chunks c ON c.document_version_id = live.version_id AND c.chunk_set = live.chunk_set
    """  # noqa: S608
).bindparams(_KNOWLEDGE_BASES)


class SqlEmbeddingMigrationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def add(self, migration: EmbeddingMigration) -> None:
        self._db.add(
            EmbeddingMigrationModel(
                id=migration.id,
                target_config_id=migration.target_profile_id,
                status=str(migration.status),
                requested_by=migration.requested_by,
                created_at=migration.created_at,
                updated_at=migration.updated_at,
            )
        )
        await self._db.flush()
        self._db.add_all(
            EmbeddingMigrationItemModel(
                migration_id=migration.id,
                knowledge_base_id=item.knowledge_base_id,
                previous_config_id=item.previous_profile_id,
                active=True,
            )
            for item in migration.items
        )
        try:
            await self._db.flush()
        except IntegrityError as exc:
            if ACTIVE_ITEM_INDEX in str(exc.orig):
                raise UniqueViolationError(ACTIVE_ITEM_INDEX) from None
            raise

    async def _build(self, rows: Sequence[EmbeddingMigrationModel]) -> list[EmbeddingMigration]:
        items: dict[UUID, list[EmbeddingMigrationItem]] = {}
        if rows:
            found = await self._db.execute(
                select(
                    EmbeddingMigrationItemModel.migration_id,
                    EmbeddingMigrationItemModel.knowledge_base_id,
                    EmbeddingMigrationItemModel.previous_config_id,
                    KnowledgeBaseModel.name,
                )
                .join(
                    KnowledgeBaseModel, KnowledgeBaseModel.id == EmbeddingMigrationItemModel.knowledge_base_id
                )
                .where(EmbeddingMigrationItemModel.migration_id.in_([row.id for row in rows]))
                .order_by(KnowledgeBaseModel.name, KnowledgeBaseModel.id)
            )
            for migration_id, kb_id, previous_id, name in found.all():
                items.setdefault(migration_id, []).append(EmbeddingMigrationItem(kb_id, previous_id, name))
        return [
            EmbeddingMigration(
                id=row.id,
                target_profile_id=row.target_config_id,
                status=EmbeddingMigrationStatus(row.status),
                items=tuple(items.get(row.id, ())),
                requested_by=row.requested_by,
                created_at=row.created_at,
                updated_at=row.updated_at,
                error_code=row.error_code,
                finished_at=row.finished_at,
            )
            for row in rows
        ]

    async def _one(self, migration_id: UUID, *, lock: bool) -> EmbeddingMigration | None:
        statement = select(EmbeddingMigrationModel).where(EmbeddingMigrationModel.id == migration_id)
        if lock:
            statement = statement.with_for_update()
        row = await self._db.scalar(statement.execution_options(populate_existing=True))
        return (await self._build([row]))[0] if row is not None else None

    async def get(self, migration_id: UUID) -> EmbeddingMigration | None:
        return await self._one(migration_id, lock=False)

    async def get_for_update(self, migration_id: UUID) -> EmbeddingMigration | None:
        return await self._one(migration_id, lock=True)

    async def finish(self, migration: EmbeddingMigration) -> None:
        await self._db.execute(
            update(EmbeddingMigrationModel)
            .where(EmbeddingMigrationModel.id == migration.id)
            .values(
                status=str(migration.status),
                error_code=migration.error_code,
                finished_at=migration.finished_at,
                updated_at=migration.updated_at,
            )
        )
        await self._db.execute(
            update(EmbeddingMigrationItemModel)
            .where(EmbeddingMigrationItemModel.migration_id == migration.id)
            .values(active=False)
        )

    async def page(
        self, page: PageRequest, *, status: EmbeddingMigrationStatus | None = None
    ) -> Page[EmbeddingMigration]:
        statement = select(EmbeddingMigrationModel)
        if status is not None:
            statement = statement.where(EmbeddingMigrationModel.status == str(status))
        result = await paginate(self._db, statement, EmbeddingMigrationModel, page, lambda row: row)
        return Page(items=await self._build(result.items), next_cursor=result.next_cursor)

    async def running(self) -> list[UUID]:
        rows = await self._db.scalars(
            select(EmbeddingMigrationModel.id)
            .where(EmbeddingMigrationModel.status == str(EmbeddingMigrationStatus.RUNNING))
            .order_by(EmbeddingMigrationModel.created_at, EmbeddingMigrationModel.id)
        )
        return list(rows)

    async def running_for(self, kb_ids: Sequence[UUID]) -> list[EmbeddingMigration]:
        if not kb_ids:
            return []
        active = select(EmbeddingMigrationItemModel.migration_id).where(
            EmbeddingMigrationItemModel.knowledge_base_id.in_(kb_ids), EmbeddingMigrationItemModel.active
        )
        rows = await self._db.scalars(
            select(EmbeddingMigrationModel)
            .where(EmbeddingMigrationModel.id.in_(active))
            .order_by(EmbeddingMigrationModel.created_at, EmbeddingMigrationModel.id)
        )
        return await self._build(list(rows.all()))

    @staticmethod
    def _scope(migration: EmbeddingMigration) -> dict[str, Any]:
        return {
            "knowledge_bases": list(migration.knowledge_base_ids),
            "profile": migration.target_profile_id,
            "prefix": embed_job_prefix(migration.id),
        }

    async def progress(self, migration: EmbeddingMigration, *, limit: int) -> MigrationProgress:
        scope = self._scope(migration)
        counts = (await self._db.execute(_COUNTS, scope)).one()
        blocked = (
            (await self._db.execute(_BLOCKED, {**scope, "limit": limit})).all() if counts.blocked else ()
        )
        return MigrationProgress(
            documents_total=int(counts.total),
            documents_ready=int(counts.ready),
            documents_blocked=int(counts.blocked),
            blocked=tuple(
                BlockedDocument(row.document_id, row.filename, row.job_id, row.error_code) for row in blocked
            ),
        )

    async def documents_to_embed(
        self, migration: EmbeddingMigration, *, limit: int
    ) -> list[tuple[UUID, UUID]]:
        rows = await self._db.execute(_TO_EMBED, {**self._scope(migration), "limit": limit})
        return [(row.document_id, row.version_id) for row in rows]

    async def incomplete(self, migration: EmbeddingMigration) -> bool:
        scope = self._scope(migration)
        del scope["prefix"]
        return bool(await self._db.scalar(_INCOMPLETE, scope))

    def _jobs(self, migration_id: UUID) -> tuple[Any, ...]:
        return (
            IngestionJobModel.kind == str(JobKind.EMBED),
            IngestionJobModel.status.in_(_UNFINISHED),
            func.starts_with(IngestionJobModel.idempotency_key, embed_job_prefix(migration_id)),
        )

    async def unfinished_jobs(self, migration_id: UUID) -> int:
        count = await self._db.scalar(
            select(func.count()).select_from(IngestionJobModel).where(*self._jobs(migration_id))
        )
        return int(count or 0)

    async def cancel_jobs(self, migration_id: UUID, code: str, *, at: datetime) -> int:
        rows = await self._db.scalars(
            update(IngestionJobModel)
            .where(*self._jobs(migration_id))
            .values(
                status=str(JobStatus.CANCELLED),
                error_code=code,
                error_message=None,
                finished_at=at,
                updated_at=at,
            )
            .returning(IngestionJobModel.id)
        )
        return len(list(rows))

    async def forget_refused(self, migration_id: UUID) -> int:
        # The history keeps the jobs; without the prefix they no longer belong to the migration.
        rows = await self._db.scalars(
            update(IngestionJobModel)
            .where(
                IngestionJobModel.kind == str(JobKind.EMBED),
                IngestionJobModel.status.in_(_REFUSED_STATUSES),
                func.starts_with(IngestionJobModel.idempotency_key, embed_job_prefix(migration_id)),
            )
            .values(idempotency_key=func.concat("retried:", IngestionJobModel.idempotency_key))
            .returning(IngestionJobModel.id)
        )
        return len(list(rows))

    async def assistants_of(self, kb_ids: Sequence[UUID]) -> dict[UUID, tuple[UUID, ...]]:
        if not kb_ids:
            return {}
        searching = select(AssistantKnowledgeBaseModel.assistant_id).where(
            AssistantKnowledgeBaseModel.knowledge_base_id.in_(kb_ids)
        )
        rows = await self._db.execute(
            select(AssistantModel.id, KnowledgeBaseModel.id)
            .join(AssistantKnowledgeBaseModel, AssistantKnowledgeBaseModel.assistant_id == AssistantModel.id)
            .join(KnowledgeBaseModel, KnowledgeBaseModel.id == AssistantKnowledgeBaseModel.knowledge_base_id)
            .where(
                AssistantModel.id.in_(searching),
                AssistantModel.deleted_at.is_(None),
                KnowledgeBaseModel.deleted_at.is_(None),
            )
            .order_by(AssistantModel.id, KnowledgeBaseModel.id)
        )
        links: dict[UUID, list[UUID]] = {}
        for assistant_id, kb_id in rows.all():
            links.setdefault(assistant_id, []).append(kb_id)
        return {assistant_id: tuple(ids) for assistant_id, ids in links.items()}

    async def longest_chunk(self, kb_ids: Sequence[UUID]) -> int:
        return int(await self._db.scalar(_LONGEST_CHUNK, {"knowledge_bases": list(kb_ids)}) or 0)

    async def switch(
        self, migration: EmbeddingMigration, assistant_ids: Sequence[UUID], *, at: datetime
    ) -> None:
        await self._db.execute(
            update(KnowledgeBaseModel)
            .where(
                KnowledgeBaseModel.id.in_(migration.knowledge_base_ids),
                KnowledgeBaseModel.deleted_at.is_(None),
            )
            .values(embedding_config_id=migration.target_profile_id, updated_at=at)
        )
        if assistant_ids:
            await self._db.execute(
                update(AssistantModel)
                .where(AssistantModel.id.in_(assistant_ids), AssistantModel.deleted_at.is_(None))
                .values(embedding_config_id=migration.target_profile_id, updated_at=at)
            )
