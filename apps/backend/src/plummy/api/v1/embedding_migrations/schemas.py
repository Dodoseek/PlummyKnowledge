"""DTOs for ``/api/v1/embedding-migrations`` (API_CONTRACTS.md §2.9, ADR-042)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from plummy.application.knowledge.embedding_migrations import EmbeddingMigrationView
from plummy.application.pagination import Page
from plummy.domain.embedding_migrations import MAX_MIGRATION_KNOWLEDGE_BASES, EmbeddingMigrationStatus


class StartEmbeddingMigrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_profile_id: UUID
    knowledge_base_ids: list[UUID] = Field(min_length=1, max_length=MAX_MIGRATION_KNOWLEDGE_BASES)


class MigrationKnowledgeBase(BaseModel):
    id: UUID
    name: str
    previous_profile_id: UUID


class MigrationFailedDocument(BaseModel):
    document_id: UUID
    filename: str
    job_id: UUID
    error_code: str | None


class EmbeddingMigrationProgress(BaseModel):
    documents_total: int
    documents_ready: int
    documents_failed: int
    failed_documents: list[MigrationFailedDocument]  # the first ones


class EmbeddingMigrationResponse(BaseModel):
    id: UUID
    status: EmbeddingMigrationStatus
    target_profile_id: UUID
    knowledge_bases: list[MigrationKnowledgeBase]
    progress: EmbeddingMigrationProgress | None  # only while it runs
    error_code: str | None
    created_at: datetime
    finished_at: datetime | None

    @classmethod
    def build(cls, view: EmbeddingMigrationView) -> EmbeddingMigrationResponse:
        migration, progress = view.migration, view.progress
        return cls(
            id=migration.id,
            status=migration.status,
            target_profile_id=migration.target_profile_id,
            knowledge_bases=[
                MigrationKnowledgeBase(
                    id=item.knowledge_base_id,
                    name=item.knowledge_base_name,
                    previous_profile_id=item.previous_profile_id,
                )
                for item in migration.items
            ],
            progress=EmbeddingMigrationProgress(
                documents_total=progress.documents_total,
                documents_ready=progress.documents_ready,
                documents_failed=progress.documents_blocked,
                failed_documents=[
                    MigrationFailedDocument(
                        document_id=item.document_id,
                        filename=item.filename,
                        job_id=item.job_id,
                        error_code=item.error_code,
                    )
                    for item in progress.blocked
                ],
            )
            if progress is not None
            else None,
            error_code=migration.error_code,
            created_at=migration.created_at,
            finished_at=migration.finished_at,
        )


class EmbeddingMigrationListResponse(BaseModel):
    items: list[EmbeddingMigrationResponse]
    next_cursor: str | None
    has_more: bool

    @classmethod
    def from_page(cls, page: Page[EmbeddingMigrationView]) -> EmbeddingMigrationListResponse:
        return cls(
            items=[EmbeddingMigrationResponse.build(item) for item in page.items],
            next_cursor=page.next_cursor,
            has_more=page.has_more,
        )
