"""The price list and recalculation jobs inside the unit of work (ADR-031 §3, §4)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from plummy.application.pagination import Page, PageRequest
from plummy.application.usage.ports import UnpricedModel
from plummy.domain.usage import (
    ModelPrice,
    PriceMatch,
    PriceSource,
    RecalculationJob,
    RecalculationStatus,
)
from plummy.infrastructure.db.models import AIUsageRollupModel, ModelPriceModel, UsageRecalculationJobModel
from plummy.infrastructure.db.paging import paginate


def _price(row: ModelPriceModel) -> ModelPrice:
    return ModelPrice(
        id=row.id,
        provider_type=row.provider_type,
        model_id=row.model_id,
        match=PriceMatch(row.match),
        min_prompt_tokens=row.min_prompt_tokens,
        input_per_mtok=row.input_per_mtok,
        cached_input_per_mtok=row.cached_input_per_mtok,
        cache_write_per_mtok=row.cache_write_per_mtok,
        output_per_mtok=row.output_per_mtok,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        source=PriceSource(row.source),
        updated_by=row.updated_by,
        currency=row.currency,
    )


def _job(row: UsageRecalculationJobModel) -> RecalculationJob:
    return RecalculationJob(
        id=row.id,
        status=RecalculationStatus(row.status),
        period_from=row.period_from,
        period_to=row.period_to,
        requested_by=row.requested_by,
        events_updated=row.events_updated,
        error_code=row.error_code,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


class SqlUsageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- prices ---------------------------------------------------------------------------------------

    async def list_prices(self, *, include_closed: bool) -> list[ModelPrice]:
        statement = select(ModelPriceModel).order_by(
            ModelPriceModel.provider_type,
            ModelPriceModel.model_id,
            ModelPriceModel.min_prompt_tokens,
            ModelPriceModel.effective_from.desc(),
        )
        if not include_closed:
            statement = statement.where(ModelPriceModel.effective_to.is_(None))
        return [_price(row) for row in (await self._session.scalars(statement)).all()]

    async def get_price(self, price_id: UUID, *, for_update: bool = False) -> ModelPrice | None:
        statement = select(ModelPriceModel).where(ModelPriceModel.id == price_id)
        if for_update:
            statement = statement.with_for_update()
        row = (await self._session.scalars(statement)).one_or_none()
        return _price(row) if row is not None else None

    async def open_price(
        self, provider_type: str, model_id: str, match: PriceMatch, min_prompt_tokens: int
    ) -> ModelPrice | None:
        statement = (
            select(ModelPriceModel)
            .where(
                ModelPriceModel.provider_type == provider_type,
                ModelPriceModel.model_id == model_id,
                ModelPriceModel.match == match.value,
                ModelPriceModel.min_prompt_tokens == min_prompt_tokens,
                ModelPriceModel.effective_to.is_(None),
            )
            .order_by(ModelPriceModel.effective_from.desc())
            .limit(1)
            .with_for_update()
        )
        row = (await self._session.scalars(statement)).one_or_none()
        return _price(row) if row is not None else None

    async def add_price(self, price: ModelPrice) -> None:
        self._session.add(
            ModelPriceModel(
                id=price.id,
                provider_type=price.provider_type,
                model_id=price.model_id,
                match=price.match.value,
                min_prompt_tokens=price.min_prompt_tokens,
                input_per_mtok=price.input_per_mtok,
                cached_input_per_mtok=price.cached_input_per_mtok,
                cache_write_per_mtok=price.cache_write_per_mtok,
                output_per_mtok=price.output_per_mtok,
                currency=price.currency,
                effective_from=price.effective_from,
                effective_to=price.effective_to,
                source=price.source.value,
                updated_by=price.updated_by,
            )
        )
        await self._session.flush()

    async def close_price(self, price_id: UUID, at: datetime) -> None:
        await self._session.execute(
            update(ModelPriceModel)
            .where(ModelPriceModel.id == price_id)
            .values(effective_to=at, updated_at=func.now())
        )

    async def unpriced_models(self, since: datetime) -> list[UnpricedModel]:
        rollup = AIUsageRollupModel
        statement = (
            select(
                rollup.provider_type,
                rollup.model_id,
                func.sum(rollup.event_count),
                func.sum(rollup.unpriced_input_tokens),
                func.sum(rollup.unpriced_output_tokens),
                func.max(rollup.bucket_start),
            )
            .where(
                rollup.granularity == "day",
                rollup.bucket_start >= since,
                (rollup.unpriced_input_tokens + rollup.unpriced_output_tokens) > 0,
            )
            .group_by(rollup.provider_type, rollup.model_id)
            .order_by(rollup.provider_type, rollup.model_id)
        )
        return [
            UnpricedModel(
                provider_type=row[0],
                model_id=row[1],
                events=int(row[2]),
                input_tokens=int(row[3]),
                output_tokens=int(row[4]),
                last_seen_at=row[5],
            )
            for row in (await self._session.execute(statement)).all()
        ]

    # --- recalculation jobs ---------------------------------------------------------------------------

    async def add_recalculation(self, job: RecalculationJob) -> bool:
        statement = (
            insert(UsageRecalculationJobModel)
            .values(
                id=job.id,
                status=job.status.value,
                period_from=job.period_from,
                period_to=job.period_to,
                requested_by=job.requested_by,
                events_updated=job.events_updated,
                created_at=job.created_at,
            )
            .on_conflict_do_nothing()
            .returning(UsageRecalculationJobModel.id)
        )
        return (await self._session.execute(statement)).scalar_one_or_none() is not None

    async def get_recalculation(self, job_id: UUID, *, for_update: bool = False) -> RecalculationJob | None:
        statement = select(UsageRecalculationJobModel).where(UsageRecalculationJobModel.id == job_id)
        if for_update:
            statement = statement.with_for_update()
        row = (await self._session.scalars(statement)).one_or_none()
        return _job(row) if row is not None else None

    async def list_recalculations(
        self, page: PageRequest, status: RecalculationStatus | None
    ) -> Page[RecalculationJob]:
        statement = select(UsageRecalculationJobModel)
        if status is not None:
            statement = statement.where(UsageRecalculationJobModel.status == status.value)
        return await paginate(self._session, statement, UsageRecalculationJobModel, page, _job)

    async def save_recalculation(self, job: RecalculationJob) -> None:
        values: dict[str, Any] = {
            "status": job.status.value,
            "events_updated": job.events_updated,
            "error_code": job.error_code,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
        }
        await self._session.execute(
            update(UsageRecalculationJobModel).where(UsageRecalculationJobModel.id == job.id).values(**values)
        )

    async def stale_recalculations(
        self, *, queued_before: datetime, running_before: datetime
    ) -> tuple[list[RecalculationJob], list[RecalculationJob]]:
        model = UsageRecalculationJobModel
        queued = await self._session.scalars(
            select(model).where(model.status == "queued", model.created_at < queued_before)
        )
        running = await self._session.scalars(
            select(model)
            .where(model.status == "running", model.started_at < running_before)
            .with_for_update()
        )
        return [_job(row) for row in queued.all()], [_job(row) for row in running.all()]
