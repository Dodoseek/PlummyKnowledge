"""The local embedding model on PostgreSQL (DATABASE_SCHEMA.md §4.5, ADR-043)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final, cast
from uuid import UUID

from sqlalchemy import CursorResult, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from plummy.domain.embedding_migrations import EmbeddingMigrationStatus
from plummy.domain.local_models import InstallationStatus, InstallStage, LocalModel, ModelUsage
from plummy.infrastructure.db.models import (
    AIProviderModel,
    EmbeddingMigrationModel,
    EmbeddingProfileModel,
    InstanceStateModel,
    KnowledgeBaseModel,
    LocalModelModel,
)

LOCAL_PROVIDER: Final = "local_bge_m3"


def _model(row: LocalModelModel) -> LocalModel:
    return LocalModel(
        key=row.key,
        status=InstallationStatus(row.status),
        stage=InstallStage(row.stage) if row.stage is not None else None,
        revision=row.revision,
        downloaded_bytes=row.downloaded_bytes,
        error_code=row.error_code,
        operation_id=row.operation_id,
        lease_id=row.lease_id,
        lease_expires_at=row.lease_expires_at,
        requested_by=row.requested_by,
        installed_at=row.installed_at,
        batch_size=row.batch_size,
        max_tokens=row.max_tokens,
        auto_unload_seconds=row.auto_unload_seconds,
        updated_at=row.updated_at,
    )


class SqlLocalModelRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def _load(self, key: str, *, for_update: bool) -> LocalModel | None:
        statement = select(LocalModelModel).where(LocalModelModel.key == key)
        if for_update:
            statement = statement.with_for_update()
        row = await self._db.scalar(statement.execution_options(populate_existing=True))
        return _model(row) if row is not None else None

    async def get(self, key: str) -> LocalModel | None:
        return await self._load(key, for_update=False)

    async def get_for_update(self, key: str) -> LocalModel | None:
        return await self._load(key, for_update=True)

    async def save(self, model: LocalModel) -> None:
        await self._db.execute(
            update(LocalModelModel)
            .where(LocalModelModel.key == model.key)
            .values(
                status=str(model.status),
                stage=str(model.stage) if model.stage is not None else None,
                revision=model.revision,
                downloaded_bytes=model.downloaded_bytes,
                error_code=model.error_code,
                operation_id=model.operation_id,
                lease_id=model.lease_id,
                lease_expires_at=model.lease_expires_at,
                requested_by=model.requested_by,
                installed_at=model.installed_at,
                batch_size=model.batch_size,
                max_tokens=model.max_tokens,
                auto_unload_seconds=model.auto_unload_seconds,
                updated_at=func.now(),
            )
        )

    async def renew(
        self,
        key: str,
        operation_id: UUID,
        lease_id: UUID,
        *,
        status: InstallationStatus,
        stage: InstallStage | None,
        downloaded_bytes: int,
        expires_at: datetime,
    ) -> bool:
        result = await self._db.execute(
            update(LocalModelModel)
            .where(
                LocalModelModel.key == key,
                LocalModelModel.operation_id == operation_id,
                LocalModelModel.lease_id == lease_id,
            )
            .values(
                status=str(status),
                stage=str(stage) if stage is not None else None,
                downloaded_bytes=downloaded_bytes,
                lease_expires_at=expires_at,
                updated_at=func.now(),
            )
        )
        return cast(CursorResult[Any], result).rowcount == 1

    async def release(self, key: str, lease_id: UUID) -> None:
        await self._db.execute(
            update(LocalModelModel)
            .where(LocalModelModel.key == key, LocalModelModel.lease_id == lease_id)
            .values(lease_id=None, lease_expires_at=None)
        )

    async def usage(self, model_id: str) -> ModelUsage:
        profiles = (
            select(EmbeddingProfileModel.id)
            .join(AIProviderModel, AIProviderModel.id == EmbeddingProfileModel.provider_id)
            .where(
                AIProviderModel.provider_type == LOCAL_PROVIDER, EmbeddingProfileModel.model_id == model_id
            )
        )
        # Before the knowledge bases: one that switches meanwhile is then in at least one of the answers.
        migrating = await self._db.scalar(
            select(
                exists().where(
                    EmbeddingMigrationModel.status == str(EmbeddingMigrationStatus.RUNNING),
                    EmbeddingMigrationModel.target_config_id.in_(profiles),
                )
            )
        )
        active = await self._db.scalar(
            select(EmbeddingProfileModel.id)
            .where(EmbeddingProfileModel.id.in_(profiles), EmbeddingProfileModel.status == "active")
            .order_by(EmbeddingProfileModel.created_at.desc())
            .limit(1)
        )
        knowledge_bases = await self._db.scalars(
            select(KnowledgeBaseModel.id)
            .where(
                KnowledgeBaseModel.deleted_at.is_(None),
                KnowledgeBaseModel.embedding_config_id.in_(profiles),
            )
            .order_by(KnowledgeBaseModel.id)
        )
        is_default = await self._db.scalar(
            select(exists().where(InstanceStateModel.default_embedding_config_id.in_(profiles)))
        )
        return ModelUsage(
            profile_id=active,
            is_default=bool(is_default),
            knowledge_base_ids=tuple(knowledge_bases),
            migrating=bool(migrating),
        )
