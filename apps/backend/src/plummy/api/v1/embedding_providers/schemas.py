"""DTOs for ``/api/v1/settings/embedding-providers`` (API_CONTRACTS.md §2.22, ADR-043)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from plummy.application.local_models.activation import EmbeddingProvidersView
from plummy.application.local_models.use_cases import LocalModelView, ModelTestResult
from plummy.application.ports import EmbeddingOption
from plummy.domain.ai import ProviderType
from plummy.domain.local_models import InstallationStatus, InstallStage, RuntimeStatus

LOCAL_MODEL_NAME = "BGE-M3 (Local)"


class LocalModelResponse(BaseModel):
    """The files on the disk and the model in memory are two separate states."""

    name: str
    description: str
    repository: str
    revision: str
    license: str
    languages: str
    dimensions: int
    max_sequence_length: int

    installation_status: InstallationStatus
    stage: InstallStage | None
    downloaded_bytes: int
    download_size: int
    progress_percent: int
    disk_usage: int | None  # unknown while the service does not answer
    installed_at: datetime | None
    error: str | None  # a fixed code: why the last installation failed

    service_available: bool
    runtime_status: RuntimeStatus | None
    runtime_error: str | None
    is_loaded: bool
    device: str | None
    memory_usage: int | None  # measured; null where it cannot be
    last_used_at: datetime | None
    active_requests: int
    queued_requests: int

    is_active: bool  # the default of new knowledge bases, or used by at least one
    is_default: bool
    knowledge_bases: int
    migrating: bool
    embedding_profile_id: UUID | None

    batch_size: int
    max_tokens: int
    auto_unload_timeout: int
    auto_unload_managed: bool  # MODEL_AUTO_UNLOAD_TIMEOUT of the server decides

    @classmethod
    def build(cls, view: LocalModelView) -> LocalModelResponse:
        spec, model, runtime, usage = view.spec, view.model, view.runtime, view.usage
        status = view.installation_status
        installed = status is InstallationStatus.INSTALLED
        managed = runtime is not None and runtime.auto_unload_managed
        done = spec.size if installed else min(model.downloaded_bytes, spec.size)
        if status is InstallationStatus.NOT_DOWNLOADED:
            done = 0
        return cls(
            name=LOCAL_MODEL_NAME,
            description="Multilingual local embedding model",
            repository=spec.repository,
            revision=spec.revision,
            license="MIT",
            languages="100+",
            dimensions=spec.dimensions,
            max_sequence_length=spec.max_tokens,
            installation_status=status,
            stage=model.stage,
            downloaded_bytes=done,
            download_size=spec.size,
            progress_percent=done * 100 // spec.size,
            disk_usage=runtime.disk_bytes if runtime is not None else None,
            installed_at=model.installed_at if installed else None,
            error=model.error_code,
            service_available=runtime is not None,
            runtime_status=runtime.status if runtime is not None else None,
            runtime_error=runtime.error if runtime is not None else None,
            is_loaded=runtime is not None and runtime.status is RuntimeStatus.READY,
            device=runtime.device if runtime is not None else None,
            memory_usage=runtime.memory_bytes if runtime is not None else None,
            last_used_at=runtime.last_used_at if runtime is not None else None,
            active_requests=runtime.active if runtime is not None else 0,
            queued_requests=runtime.queued if runtime is not None else 0,
            is_active=usage.is_default or bool(usage.knowledge_base_ids),
            is_default=usage.is_default,
            knowledge_bases=len(usage.knowledge_base_ids),
            migrating=usage.migrating,
            embedding_profile_id=usage.profile_id,
            batch_size=model.batch_size,
            max_tokens=model.max_tokens,
            auto_unload_timeout=(
                runtime.auto_unload_seconds if runtime is not None and managed else model.auto_unload_seconds
            ),
            auto_unload_managed=managed,
        )


class EmbeddingProviderOption(BaseModel):
    """An active embedding profile with its provider."""

    embedding_profile_id: UUID
    name: str
    provider_id: UUID
    provider_name: str
    provider_type: ProviderType
    provider_enabled: bool
    model_id: str
    dimensions: int
    is_default: bool
    knowledge_bases: int

    @classmethod
    def build(cls, option: EmbeddingOption, default_profile_id: UUID | None) -> EmbeddingProviderOption:
        profile, provider = option.profile, option.provider
        return cls(
            embedding_profile_id=profile.id,
            name=profile.name,
            provider_id=provider.id,
            provider_name=provider.name,
            provider_type=provider.provider_type,
            provider_enabled=provider.enabled,
            model_id=profile.model_id,
            dimensions=profile.dimensions,
            is_default=profile.id == default_profile_id,
            knowledge_bases=option.knowledge_bases,
        )


class EmbeddingProvidersResponse(BaseModel):
    items: list[EmbeddingProviderOption]
    default_embedding_profile_id: UUID | None
    bge_m3: LocalModelResponse

    @classmethod
    def build(cls, view: EmbeddingProvidersView) -> EmbeddingProvidersResponse:
        return cls(
            items=[EmbeddingProviderOption.build(item, view.default_profile_id) for item in view.options],
            default_embedding_profile_id=view.default_profile_id,
            bge_m3=LocalModelResponse.build(view.local),
        )


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActivateEmbeddingProviderRequest(_Request):
    """Exactly one of the two; ``embedding_profile_id: null`` leaves new knowledge bases without a default."""

    provider: Literal["bge-m3"] | None = None
    embedding_profile_id: UUID | None = None

    @model_validator(mode="after")
    def _one_choice(self) -> Self:
        by_profile = "embedding_profile_id" in self.model_fields_set
        if (self.provider is not None) == by_profile:
            raise ValueError("Send either provider or embedding_profile_id.")
        return self


class UpdateLocalModelSettingsRequest(_Request):
    """Only the fields sent are changed. ``auto_unload_timeout: 0`` keeps the model in memory."""

    batch_size: int | None = None
    max_tokens: int | None = None
    auto_unload_timeout: int | None = None


class LocalModelTestResponse(BaseModel):
    status: Literal["ok", "failed"]
    latency_ms: int
    dimensions: int | None
    error: str | None  # a fixed code

    @classmethod
    def build(cls, result: ModelTestResult) -> LocalModelTestResponse:
        return cls(
            status="ok" if result.ok else "failed",
            latency_ms=result.latency_ms,
            dimensions=result.dimensions,
            error=result.error_code,
        )
