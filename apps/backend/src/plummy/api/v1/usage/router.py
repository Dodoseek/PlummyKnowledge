"""``/api/v1/usage`` (ADR-031 §8, API_CONTRACTS.md §2.19): AI usage and costs of the whole installation.

Reading needs ``usage.read`` (Administrator); the price list is changed and costs are recalculated with
``providers.manage``. The use cases check the permissions again.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import client_info, require_permission
from plummy.api.v1.common import allow_query, no_store
from plummy.api.v1.usage.schemas import (
    CreatePriceRequest,
    ModelPriceResponse,
    PriceListResponse,
    PricePartsRequest,
    RecalculateRequest,
    UsageJobResponse,
)
from plummy.application.security import SecurityContext
from plummy.application.usage.prices import NewPrice, PriceParts
from plummy.domain.identity import Permission

router = APIRouter(prefix="/usage", tags=["usage"], dependencies=[Depends(no_store)])

Reader = Annotated[SecurityContext, Depends(require_permission(Permission.USAGE_READ))]
PriceManager = Annotated[SecurityContext, Depends(require_permission(Permission.PROVIDERS_MANAGE))]


def _parts(body: PricePartsRequest) -> PriceParts:
    return PriceParts(
        input_per_mtok=body.input_per_mtok,
        cached_input_per_mtok=body.cached_input_per_mtok,
        cache_write_per_mtok=body.cache_write_per_mtok,
        output_per_mtok=body.output_per_mtok,
    )


@router.get(
    "/prices",
    response_model=PriceListResponse,
    dependencies=[Depends(allow_query("include_closed"))],
)
async def list_prices(
    context: Reader, resources: ResourcesDep, include_closed: bool = False
) -> PriceListResponse:
    return PriceListResponse.build(
        await resources.usage.list_prices.execute(context, include_closed=include_closed)
    )


@router.post("/prices", response_model=ModelPriceResponse, status_code=status.HTTP_201_CREATED)
async def create_price(
    body: CreatePriceRequest, request: Request, context: PriceManager, resources: ResourcesDep
) -> ModelPriceResponse:
    command = NewPrice(
        provider_type=body.provider_type,
        model_id=body.model_id,
        match=body.match,
        min_prompt_tokens=body.min_prompt_tokens,
        parts=_parts(body),
        effective_from=body.effective_from,
    )
    return ModelPriceResponse.build(
        await resources.usage.create_price.execute(context, client_info(request), command)
    )


@router.patch("/prices/{price_id}", response_model=ModelPriceResponse)
async def update_price(
    price_id: UUID, body: PricePartsRequest, request: Request, context: PriceManager, resources: ResourcesDep
) -> ModelPriceResponse:
    """Ends the current price at ``effective_from`` (now by default) and returns the new row."""
    price = await resources.usage.update_price.execute(
        context, client_info(request), price_id, _parts(body), body.effective_from
    )
    return ModelPriceResponse.build(price)


@router.post("/prices/recalculate", response_model=UsageJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def recalculate(
    body: RecalculateRequest, request: Request, context: PriceManager, resources: ResourcesDep
) -> UsageJobResponse:
    job = await resources.usage.recalculate.execute(context, client_info(request), body.from_, body.to)
    return UsageJobResponse.build(job)
