"""OpenAI Costs API (ADR-031 §6): ``GET /v1/organization/costs`` with an admin key (``sk-admin-…``).

Daily buckets grouped by ``line_item`` and ``project_id``; ``amount.value`` is a number in dollars, parsed as
``Decimal``. The model and token type come from the result, else from the line item ("gpt-5-mini, input").
OpenAI has no completeness marker: days before today (UTC) are taken as final.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any, Final

from plummy.application.usage.billing import BillingReport
from plummy.domain.ai import ProviderType
from plummy.domain.billing import BillingCost
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.billing.common import (
    MAX_PAGES,
    amount,
    as_list,
    as_object,
    get_json,
    invalid,
    merged,
    next_page,
    optional_text,
)

COSTS_URL: Final = "https://api.openai.com/v1/organization/costs"
MAX_BUCKETS: Final = 31


def _unix(day: date) -> str:
    return str(int(datetime.combine(day, time(), tzinfo=UTC).timestamp()))


def _day(value: Any) -> date:
    if not isinstance(value, Decimal) or value != value.to_integral_value() or value < 0:
        raise invalid()
    return datetime.fromtimestamp(int(value), tz=UTC).date()


def _split(line_item: str) -> tuple[str | None, str | None]:
    model, separator, token_type = line_item.rpartition(", ")
    if not separator or not model:
        return None, None
    return model, token_type or None


def _cost(day: date, result: dict[str, Any]) -> BillingCost:
    money = as_object(result.get("amount"))
    currency = optional_text(money.get("currency"), max_length=8) or "usd"
    line_item = optional_text(result.get("line_item")) or "unlabeled"
    parsed_model, parsed_type = _split(line_item)
    return BillingCost(
        day=day,
        line_item=line_item,
        amount=amount(money.get("value")),
        model_id=optional_text(result.get("model")) or parsed_model,
        token_type=optional_text(result.get("token_type"), max_length=64) or parsed_type,
        scope=optional_text(result.get("project_id")) or "",
        currency=currency.upper(),
    )


class OpenAIBilling:
    def __init__(self, http: SafeHttpClient, url: str = COSTS_URL) -> None:
        """``url`` is fixed in production (the admin key goes nowhere else); tests point it at a fake."""
        self._http, self._url = http, url

    async def fetch_costs(
        self, key: SecretValue, day_from: date, day_to: date, scope_filter: str | None
    ) -> BillingReport:
        base: list[tuple[str, str]] = [
            ("start_time", _unix(day_from)),
            ("end_time", _unix(day_to)),
            ("bucket_width", "1d"),
            ("group_by", "line_item"),
            ("group_by", "project_id"),
            ("limit", str(MAX_BUCKETS)),
        ]
        if scope_filter:
            base.append(("project_ids", scope_filter))
        headers = {"Authorization": f"Bearer {key.reveal()}"}
        costs: list[BillingCost] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            params = base + ([("page", cursor)] if cursor else [])
            status, data = await get_json(
                self._http, self._url, provider_type=ProviderType.OPENAI.value, headers=headers, params=params
            )
            if status != 200:
                raise invalid()
            for bucket in as_list(data.get("data")):
                bucket = as_object(bucket)
                day = _day(bucket.get("start_time"))
                costs.extend(_cost(day, as_object(result)) for result in as_list(bucket.get("results")))
            cursor = next_page(data)
            if cursor is None:
                break
        else:
            raise invalid()
        today = datetime.now(UTC).date()
        complete = datetime.combine(today, time(), tzinfo=UTC)
        return BillingReport(merged(costs), complete)
