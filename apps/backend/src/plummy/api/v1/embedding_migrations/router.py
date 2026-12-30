"""``/api/v1/embedding-migrations`` (API_CONTRACTS.md §2.9, ADR-042). The use cases check permissions too."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import client_info, require_permission
from plummy.api.v1.common import allow_query, no_store, page_request
from plummy.api.v1.embedding_migrations.schemas import (
    EmbeddingMigrationListResponse,
    EmbeddingMigrationResponse,
    StartEmbeddingMigrationRequest,
)
from plummy.application.pagination import SortSpec
from plummy.application.security import SecurityContext
from plummy.domain.embedding_migrations import EmbeddingMigrationStatus
from plummy.domain.identity import Permission

router = APIRouter(
    prefix="/embedding-migrations", tags=["embedding-migrations"], dependencies=[Depends(no_store)]
)

SORTS = (
    SortSpec("-created_at", "created_at", True, datetime),
    SortSpec("created_at", "created_at", False, datetime),
)

Manager = Annotated[SecurityContext, Depends(require_permission(Permission.KNOWLEDGE_BASES_MANAGE))]


@router.get(
    "",
    response_model=EmbeddingMigrationListResponse,
    dependencies=[Depends(allow_query("status", "sort", "limit", "cursor"))],
)
async def list_embedding_migrations(
    context: Manager,
    resources: ResourcesDep,
    status: EmbeddingMigrationStatus | None = None,
    sort: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> EmbeddingMigrationListResponse:
    page = page_request(sort, limit, cursor, SORTS, SORTS[0])
    return EmbeddingMigrationListResponse.from_page(
        await resources.knowledge.migrations.list.execute(context, page, status=status)
    )


@router.post("", response_model=EmbeddingMigrationResponse, status_code=status.HTTP_202_ACCEPTED)
async def start_embedding_migration(
    body: StartEmbeddingMigrationRequest, request: Request, context: Manager, resources: ResourcesDep
) -> EmbeddingMigrationResponse:
    """Search keeps the current profile until every document has vectors of the new one."""
    view = await resources.knowledge.migrations.start.execute(
        context, client_info(request), body.target_profile_id, body.knowledge_base_ids
    )
    return EmbeddingMigrationResponse.build(view)


@router.get("/{migration_id}", response_model=EmbeddingMigrationResponse)
async def get_embedding_migration(
    migration_id: UUID, context: Manager, resources: ResourcesDep
) -> EmbeddingMigrationResponse:
    return EmbeddingMigrationResponse.build(
        await resources.knowledge.migrations.get.execute(context, migration_id)
    )


@router.post(
    "/{migration_id}/retry", response_model=EmbeddingMigrationResponse, status_code=status.HTTP_202_ACCEPTED
)
async def retry_embedding_migration(
    migration_id: UUID, context: Manager, resources: ResourcesDep
) -> EmbeddingMigrationResponse:
    """New jobs for the documents that could not be embedded."""
    return EmbeddingMigrationResponse.build(
        await resources.knowledge.migrations.retry.execute(context, migration_id)
    )


@router.post("/{migration_id}/cancel", response_model=EmbeddingMigrationResponse)
async def cancel_embedding_migration(
    migration_id: UUID, request: Request, context: Manager, resources: ResourcesDep
) -> EmbeddingMigrationResponse:
    return EmbeddingMigrationResponse.build(
        await resources.knowledge.migrations.cancel.execute(context, client_info(request), migration_id)
    )
