"""``/api/v1/settings/embedding-providers`` (API_CONTRACTS.md §2.22, ADR-043). The use cases check permissions
too. Nothing here takes the name, the address or the revision of a model from the request."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import client_info, require_permission
from plummy.api.v1.common import no_store
from plummy.api.v1.embedding_providers.schemas import (
    ActivateEmbeddingProviderRequest,
    EmbeddingProvidersResponse,
    LocalModelResponse,
    LocalModelTestResponse,
    UpdateLocalModelSettingsRequest,
)
from plummy.application.local_models.activation import LocalChoice
from plummy.application.local_models.use_cases import ModelSettingsPatch
from plummy.application.security import SecurityContext
from plummy.domain.identity import Permission

router = APIRouter(
    prefix="/settings/embedding-providers", tags=["embedding-providers"], dependencies=[Depends(no_store)]
)

Reader = Annotated[SecurityContext, Depends(require_permission(Permission.PROVIDERS_READ))]
Manager = Annotated[SecurityContext, Depends(require_permission(Permission.PROVIDERS_MANAGE))]


@router.get("", response_model=EmbeddingProvidersResponse)
async def list_embedding_providers(context: Reader, resources: ResourcesDep) -> EmbeddingProvidersResponse:
    return EmbeddingProvidersResponse.build(await resources.admin.local_model.providers.execute(context))


@router.put("/active", response_model=EmbeddingProvidersResponse)
async def activate_embedding_provider(
    body: ActivateEmbeddingProviderRequest, request: Request, context: Manager, resources: ResourcesDep
) -> EmbeddingProvidersResponse:
    """The model of new knowledge bases; existing ones move with ``/embedding-migrations``."""
    choice = LocalChoice() if body.provider is not None else body.embedding_profile_id
    return EmbeddingProvidersResponse.build(
        await resources.admin.local_model.choose.execute(context, client_info(request), choice)
    )


@router.get("/bge-m3/status", response_model=LocalModelResponse)
async def get_local_model(context: Reader, resources: ResourcesDep) -> LocalModelResponse:
    return LocalModelResponse.build(await resources.admin.local_model.get.execute(context))


@router.post("/bge-m3/download", response_model=LocalModelResponse, status_code=status.HTTP_202_ACCEPTED)
async def download_local_model(
    request: Request, context: Manager, resources: ResourcesDep
) -> LocalModelResponse:
    """In the background. Repeating it while a download runs changes nothing."""
    return LocalModelResponse.build(
        await resources.admin.local_model.download.execute(context, client_info(request))
    )


@router.post(
    "/bge-m3/download/cancel", response_model=LocalModelResponse, status_code=status.HTTP_202_ACCEPTED
)
async def cancel_local_model_download(
    request: Request, context: Manager, resources: ResourcesDep
) -> LocalModelResponse:
    return LocalModelResponse.build(
        await resources.admin.local_model.cancel.execute(context, client_info(request))
    )


@router.patch("/bge-m3/settings", response_model=LocalModelResponse)
async def update_local_model_settings(
    body: UpdateLocalModelSettingsRequest, request: Request, context: Manager, resources: ResourcesDep
) -> LocalModelResponse:
    patch = ModelSettingsPatch(
        batch_size=body.batch_size,
        max_tokens=body.max_tokens,
        auto_unload_seconds=body.auto_unload_timeout,
    )
    return LocalModelResponse.build(
        await resources.admin.local_model.update.execute(context, client_info(request), patch)
    )


@router.post("/bge-m3/load", response_model=LocalModelResponse, status_code=status.HTTP_202_ACCEPTED)
async def load_local_model(request: Request, context: Manager, resources: ResourcesDep) -> LocalModelResponse:
    """Starts loading; the status shows when the model is ready."""
    return LocalModelResponse.build(
        await resources.admin.local_model.load.execute(context, client_info(request))
    )


@router.post("/bge-m3/unload", response_model=LocalModelResponse)
async def unload_local_model(
    request: Request, context: Manager, resources: ResourcesDep
) -> LocalModelResponse:
    """Frees the memory after the current requests; the files stay."""
    return LocalModelResponse.build(
        await resources.admin.local_model.unload.execute(context, client_info(request))
    )


@router.post("/bge-m3/test", response_model=LocalModelTestResponse)
async def test_local_model(context: Manager, resources: ResourcesDep) -> LocalModelTestResponse:
    """Embeds a short text, loading the model if it is not in memory."""
    return LocalModelTestResponse.build(await resources.admin.local_model.test.execute(context))


@router.delete("/bge-m3", response_model=LocalModelResponse, status_code=status.HTTP_202_ACCEPTED)
async def delete_local_model(
    request: Request, context: Manager, resources: ResourcesDep
) -> LocalModelResponse:
    """The files only, in the background; documents, vectors and settings stay."""
    return LocalModelResponse.build(
        await resources.admin.local_model.delete.execute(context, client_info(request))
    )
