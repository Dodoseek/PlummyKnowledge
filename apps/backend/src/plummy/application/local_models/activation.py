"""Which embedding model new knowledge bases get, and turning the local one on (ADR-043 §6).

There is no single active provider: every knowledge base keeps the profile its vectors were made with, and
moves to another one only through a migration (ADR-042). Choosing a model here changes no stored vector.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.errors import LocalModelNotInstalledError
from plummy.application.knowledge.profiles import require_usable_profile
from plummy.application.local_models.use_cases import LocalModels, LocalModelView, local_model
from plummy.application.ports import Clock, EmbeddingOption, JobQueue, JobQueueUnavailableError, UnitOfWork
from plummy.application.security import ClientInfo, SecurityContext
from plummy.core.ids import new_id
from plummy.domain.ai import (
    DEFAULT_TIMEOUT_SECONDS,
    LOCAL_BASE_URL,
    AIProvider,
    DistanceMetric,
    EmbeddingProfile,
    EmbeddingProfileStatus,
    ProviderType,
)
from plummy.domain.audit import AuditAction
from plummy.domain.identity import Permission
from plummy.domain.local_models import InstallationStatus

logger = logging.getLogger(__name__)

LOCAL_NAME: Final = "BGE-M3 (Local)"
PROFILE_FIELD: Final = "embedding_profile_id"


@dataclass(frozen=True, slots=True)
class LocalChoice:
    """The local model; its provider and profile are created when they are missing."""


type EmbeddingChoice = LocalChoice | UUID | None


@dataclass(frozen=True, slots=True)
class EmbeddingProvidersView:
    options: list[EmbeddingOption]
    default_profile_id: UUID | None
    local: LocalModelView


class ListEmbeddingProviders:
    def __init__(self, models: LocalModels) -> None:
        self._models = models

    async def execute(self, context: SecurityContext) -> EmbeddingProvidersView:
        context.require(Permission.PROVIDERS_READ)
        return await providers_view(self._models)


async def providers_view(models: LocalModels) -> EmbeddingProvidersView:
    local = await models.view()
    async with models.uow() as uow:
        return EmbeddingProvidersView(
            options=await uow.embedding_profiles.options(),
            default_profile_id=await uow.instance.default_embedding_profile(),
            local=local,
        )


class ChooseEmbeddingProvider:
    def __init__(self, models: LocalModels, queue: JobQueue, clock: Clock) -> None:
        self._models, self._queue, self._clock = models, queue, clock

    async def execute(
        self, context: SecurityContext, client: ClientInfo, choice: EmbeddingChoice
    ) -> EmbeddingProvidersView:
        """``None``: new knowledge bases name their profile themselves. Existing ones are not touched, and the
        local model is not loaded into memory."""
        context.require(Permission.PROVIDERS_MANAGE)
        models = self._models
        runtime = await models.info() if isinstance(choice, LocalChoice) else None
        async with models.uow() as uow:
            await uow.instance.get_for_update()  # one change at a time, also against a deletion of the model
            profile: EmbeddingProfile | None = None
            if isinstance(choice, LocalChoice):
                model = await local_model(uow, models.spec, lock=True)
                if model.status is not InstallationStatus.INSTALLED or (runtime and not runtime.installed):
                    raise LocalModelNotInstalledError
                profile = await self._local_profile(uow, context, client)
            elif choice is not None:
                profile = await require_usable_profile(uow, choice, PROFILE_FIELD)
            chosen = profile.id if profile is not None else None
            previous = await uow.instance.default_embedding_profile()
            changed = chosen or previous
            if chosen != previous and changed is not None:
                await uow.instance.set_default_embedding_profile(chosen)
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.EMBEDDING_PROVIDER_ACTIVATED,
                        target_type="embedding_profile",
                        target_id=changed,
                        details={"model": profile.model_id} if profile is not None else {"cleared": True},
                    )
                )
            await uow.commit()
        if chosen is not None:
            try:
                await self._queue.enqueue_vector_index(chosen)
            except JobQueueUnavailableError:  # the first document asks again
                logger.warning("vector index request not sent", extra={"embedding_profile_id": str(chosen)})
        return await providers_view(models)

    async def _local_profile(
        self, uow: UnitOfWork, context: SecurityContext, client: ClientInfo
    ) -> EmbeddingProfile:
        spec, now = self._models.spec, self._clock.now()
        provider = await uow.providers.first_of_type(ProviderType.LOCAL_BGE_M3)
        if provider is None:
            provider = AIProvider(
                id=new_id(),
                name=await free_name(uow.providers.get_by_name),
                provider_type=ProviderType.LOCAL_BGE_M3,
                base_url=LOCAL_BASE_URL,
                secret_id=None,
                secret_hint=None,
                timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
            await uow.providers.add(provider)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.PROVIDER_CREATED,
                    target_type="ai_provider",
                    target_id=provider.id,
                    details={"provider_type": str(provider.provider_type), "has_secret": False},
                )
            )
        elif not provider.enabled:
            provider.enabled, provider.updated_at = True, now
            await uow.providers.update(provider, at=now)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.PROVIDER_UPDATED,
                    target_type="ai_provider",
                    target_id=provider.id,
                    details={"fields": "enabled"},
                )
            )
        profile = await uow.embedding_profiles.for_model(provider.id, spec.model_id)
        if profile is None:
            profile = EmbeddingProfile(
                id=new_id(),
                name=await free_name(uow.embedding_profiles.get_by_name),
                provider_id=provider.id,
                model_id=spec.model_id,
                dimensions=spec.dimensions,
                distance_metric=DistanceMetric.COSINE,
                normalize=True,
                max_input_tokens=spec.max_tokens,
                status=EmbeddingProfileStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
            await uow.embedding_profiles.add(profile)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.EMBEDDING_PROFILE_CREATED,
                    target_type="embedding_profile",
                    target_id=profile.id,
                    details={"provider_id": str(provider.id), "dimensions": profile.dimensions},
                )
            )
        elif profile.status is not EmbeddingProfileStatus.ACTIVE:
            profile.status, profile.updated_at = EmbeddingProfileStatus.ACTIVE, now
            await uow.embedding_profiles.update(profile, at=now)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.EMBEDDING_PROFILE_UPDATED,
                    target_type="embedding_profile",
                    target_id=profile.id,
                    details={"fields": "status", "status": str(profile.status)},
                )
            )
        return profile


async def free_name(find: Callable[[str], Awaitable[object | None]]) -> str:
    """An administrator may have given the name to something else, e.g. a profile at Ollama."""
    number, name = 1, LOCAL_NAME
    while await find(name) is not None:
        number += 1
        name = f"{LOCAL_NAME} {number}"
    return name
