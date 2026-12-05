"""DTOs for ``/api/v1/usage`` and ``/api/v1/me/usage`` (ADR-031 §8, API_CONTRACTS.md §2.19).

Money and prices are decimal strings (``"0.000000140000"``): no float anywhere, so a JavaScript client never
loses precision. Token counts are integers.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PlainSerializer

from plummy.application.pagination import Page
from plummy.application.usage.ports import UnpricedModel
from plummy.application.usage.prices import PriceList
from plummy.domain.ai import ProviderType
from plummy.domain.usage import ModelPrice, PriceMatch, RecalculationJob, RecalculationStatus

Money = Annotated[
    Decimal, PlainSerializer(lambda value: format(value, "f"), return_type=str, when_used="json")
]
PriceInput = Annotated[Decimal, Field(ge=0, le=1_000_000, max_digits=13, decimal_places=6)]


class ModelPriceResponse(BaseModel):
    id: UUID
    provider_type: str
    model_id: str
    match: PriceMatch
    min_prompt_tokens: int
    input_per_mtok: Money
    cached_input_per_mtok: Money | None
    cache_write_per_mtok: Money | None
    output_per_mtok: Money | None
    currency: str
    effective_from: datetime
    effective_to: datetime | None
    source: str

    @classmethod
    def build(cls, price: ModelPrice) -> ModelPriceResponse:
        return cls(
            id=price.id,
            provider_type=price.provider_type,
            model_id=price.model_id,
            match=price.match,
            min_prompt_tokens=price.min_prompt_tokens,
            input_per_mtok=price.input_per_mtok,
            cached_input_per_mtok=price.cached_input_per_mtok,
            cache_write_per_mtok=price.cache_write_per_mtok,
            output_per_mtok=price.output_per_mtok,
            currency=price.currency,
            effective_from=price.effective_from,
            effective_to=price.effective_to,
            source=price.source.value,
        )


class UnpricedModelResponse(BaseModel):
    provider_type: str
    model_id: str
    events: int
    input_tokens: int
    output_tokens: int
    last_seen_at: datetime

    @classmethod
    def build(cls, model: UnpricedModel) -> UnpricedModelResponse:
        return cls(
            provider_type=model.provider_type,
            model_id=model.model_id,
            events=model.events,
            input_tokens=model.input_tokens,
            output_tokens=model.output_tokens,
            last_seen_at=model.last_seen_at,
        )


class PriceListResponse(BaseModel):
    """``unpriced``: models with events of the last 90 days that no price covers ("Data quality")."""

    items: list[ModelPriceResponse]
    unpriced: list[UnpricedModelResponse]

    @classmethod
    def build(cls, prices: PriceList) -> PriceListResponse:
        return cls(
            items=[ModelPriceResponse.build(price) for price in prices.prices],
            unpriced=[UnpricedModelResponse.build(model) for model in prices.unpriced],
        )


class PricePartsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_per_mtok: PriceInput
    cached_input_per_mtok: PriceInput | None = None
    cache_write_per_mtok: PriceInput | None = None
    output_per_mtok: PriceInput | None = None
    effective_from: AwareDatetime | None = None


class CreatePriceRequest(PricePartsRequest):
    provider_type: ProviderType
    model_id: str = Field(default="", max_length=200)
    match: PriceMatch = PriceMatch.EXACT
    min_prompt_tokens: int = Field(default=0, ge=0, le=10_000_000)


class RecalculateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_: date = Field(alias="from")
    to: date


class UsageJobResponse(BaseModel):
    """A cost recalculation in ``/jobs?type=usage`` (ADR-031 §4)."""

    id: UUID
    type: Literal["usage"] = "usage"
    kind: Literal["cost_recalculation"] = "cost_recalculation"
    status: RecalculationStatus
    period_from: date
    period_to: date
    events_updated: int
    error_code: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def build(cls, job: RecalculationJob) -> UsageJobResponse:
        return cls(
            id=job.id,
            status=job.status,
            period_from=job.period_from,
            period_to=job.period_to,
            events_updated=job.events_updated,
            error_code=job.error_code,
            queued_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
        )


class UsageJobListResponse(BaseModel):
    items: list[UsageJobResponse]
    next_cursor: str | None
    has_more: bool

    @classmethod
    def from_page(cls, page: Page[RecalculationJob]) -> UsageJobListResponse:
        return cls(
            items=[UsageJobResponse.build(job) for job in page.items],
            next_cursor=page.next_cursor,
            has_more=page.has_more,
        )
