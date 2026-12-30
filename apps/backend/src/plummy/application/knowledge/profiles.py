"""Which embedding profiles a knowledge base may start using, and the vectors nobody uses any more."""

from __future__ import annotations

import logging
from typing import Final
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.errors import (
    EmbeddingProfileInUseError,
    InvalidInputError,
    NotFoundError,
    ServiceUnavailableError,
)
from plummy.application.ports import (
    JobQueue,
    JobQueueUnavailableError,
    ProfileVectors,
    UnitOfWork,
    UnitOfWorkFactory,
    VectorIndexManager,
)
from plummy.application.security import ClientInfo, SecurityContext
from plummy.domain.ai import MAX_DIMENSIONS, EmbeddingProfile, EmbeddingProfileStatus
from plummy.domain.audit import AuditAction
from plummy.domain.identity import Permission

logger = logging.getLogger(__name__)

PROFILE_NOT_FOUND: Final = "Embedding profile not found."
DELETE_BATCH: Final = 5000


async def require_usable_profile(uow: UnitOfWork, profile_id: UUID, field: str) -> EmbeddingProfile:
    profile = await uow.embedding_profiles.get(profile_id)
    if profile is None:
        raise InvalidInputError(field, "unknown_embedding_profile", "The embedding profile does not exist.")
    if profile.status is not EmbeddingProfileStatus.ACTIVE:
        raise InvalidInputError(field, "embedding_profile_not_active", "The embedding profile is not active.")
    if profile.dimensions > MAX_DIMENSIONS:
        # Profiles created before ADR-017 may be larger than an HNSW index allows.
        raise InvalidInputError(
            field,
            "dimensions_not_indexable",
            f"Vectors of more than {MAX_DIMENSIONS} dimensions cannot be indexed.",
        )
    if await uow.providers.get(profile.provider_id) is None:
        raise InvalidInputError(
            field, "provider_unavailable", "The provider of the embedding profile was deleted."
        )
    return profile


class GetProfileVectors:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, profile_id: UUID) -> ProfileVectors:
        context.require(Permission.PROVIDERS_READ)
        async with self._uow() as uow:
            if await uow.embedding_profiles.get(profile_id) is None:
                raise NotFoundError(PROFILE_NOT_FOUND)
            return await uow.embedding_profiles.vectors(profile_id)


class RequestVectorDeletion:
    """Vectors left after a migration are deleted only on request (ADR-042 §4), in the background. The
    profile itself, documents and chunks stay; a later migration to the profile builds the vectors again."""

    def __init__(self, uow: UnitOfWorkFactory, queue: JobQueue) -> None:
        self._uow, self._queue = uow, queue

    async def execute(self, context: SecurityContext, client: ClientInfo, profile_id: UUID) -> ProfileVectors:
        context.require(Permission.PROVIDERS_MANAGE)
        async with self._uow() as uow:
            if not await uow.embedding_profiles.lock(profile_id):
                raise NotFoundError(PROFILE_NOT_FOUND)
            stored = await uow.embedding_profiles.vectors(profile_id)
            if stored.in_use:
                raise EmbeddingProfileInUseError()
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.EMBEDDING_PROFILE_VECTORS_DELETED,
                    target_type="embedding_profile",
                    target_id=profile_id,
                    details={"vectors": stored.vectors},
                )
            )
            try:
                await self._queue.enqueue_vector_deletion(profile_id)
            except JobQueueUnavailableError:
                raise ServiceUnavailableError() from None
            await uow.commit()
        return stored


class DeleteProfileVectors:
    """The background part. Every batch checks again that nothing started using the profile."""

    def __init__(self, uow: UnitOfWorkFactory, indexes: VectorIndexManager) -> None:
        self._uow, self._indexes = uow, indexes

    async def execute(self, profile_id: UUID) -> int:
        async with self._uow() as uow:
            if not await uow.embedding_profiles.lock(profile_id) or await uow.embedding_profiles.in_use(
                profile_id
            ):
                return 0
        # Without the index the deletion is cheaper. Whoever uses the profile next asks for it again.
        await self._indexes.drop(profile_id)
        deleted = 0
        while True:
            async with self._uow() as uow:
                if not await uow.embedding_profiles.lock(profile_id) or await uow.embedding_profiles.in_use(
                    profile_id
                ):
                    break
                batch = await uow.embedding_profiles.delete_vectors(profile_id, limit=DELETE_BATCH)
                await uow.commit()
            deleted += batch
            if batch < DELETE_BATCH:
                break
        logger.info(
            "vectors of an unused embedding profile deleted",
            extra={"embedding_profile_id": str(profile_id), "vectors": deleted},
        )
        return deleted
