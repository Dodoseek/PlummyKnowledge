"""Anthropic Usage and Cost Analytics API (ADR-031 §6): ``GET /v1/organizations/analytics/cost`` (beta)
with an Admin API key (``sk-ant-admin…``) or a key with ``read:analytics``.

Daily buckets grouped by model, token type, cost type and workspace; ``cost.amount`` is a decimal string in
cents. ``data_refreshed_at`` is the completeness boundary. An expired page cursor (``410``) restarts the
listing once. The beta header is pinned here; a new beta version is a change of this adapter and its
contract test.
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
from plummy.infrastructure.integrations.ai.anthropic import ANTHROPIC_VERSION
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

COST_URL: Final = "https://api.anthropic.com/v1/organizations/analytics/cost"
BETA: Final = "analytics-usage-cost-2026-08-24"
PAGE_SIZE: Final = 1000
CENTS: Final = Decimal(100)


def _rfc3339(day: date) -> str:
    return f"{day.isoformat()}T00:00:00Z"


def _moment(value: Any) -> datetime | None:
    text = optional_text(value, max_length=64)
    if text is None:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise invalid() from None
    if moment.tzinfo is None:
        raise invalid()
    return moment.astimezone(UTC)


def _cost(row: dict[str, Any]) -> BillingCost:
    start = _moment(row.get("starting_at"))
    if start is None:
        raise invalid()
    cost = as_object(row.get("cost"))
    group = as_object(row.get("group") or {})
    model = optional_text(group.get("model"))
    cost_type = optional_text(group.get("cost_type"), max_length=64)
    token_type = optional_text(group.get("token_type"), max_length=64)
    if model is None:
        line_item = cost_type or "other"
    elif cost_type in (None, "tokens"):
        line_item = model
    else:
        line_item = f"{model}, {cost_type}"
    return BillingCost(
        day=start.date(),
        line_item=line_item,
        amount=amount(cost.get("amount")) / CENTS,
        model_id=model,
        token_type=token_type,
        scope=optional_text(group.get("workspace_id")) or "",
        currency=(optional_text(cost.get("currency"), max_length=8) or "USD").upper(),
    )


class AnthropicBilling:
    def __init__(self, http: SafeHttpClient, url: str = COST_URL) -> None:
        """``url`` is fixed in production (the admin key goes nowhere else); tests point it at a fake."""
        self._http, self._url = http, url

    async def fetch_costs(
        self, key: SecretValue, day_from: date, day_to: date, scope_filter: str | None
    ) -> BillingReport:
        base: list[tuple[str, str]] = [
            ("starting_at", _rfc3339(day_from)),
            ("ending_at", _rfc3339(day_to)),
            ("time_bucket_width", "1d"),
            ("group_by[]", "model"),
            ("group_by[]", "token_type"),
            ("group_by[]", "cost_type"),
            ("group_by[]", "workspace_id"),
            ("limit", str(PAGE_SIZE)),
        ]
        if scope_filter:
            base.append(("workspace_ids[]", scope_filter))
        headers = {
            "x-api-key": key.reveal(),
            "anthropic-version": ANTHROPIC_VERSION,
            "anthropic-beta": BETA,
        }
        restarted = False
        costs: list[BillingCost] = []
        refreshed: datetime | None = None
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            params = base + ([("page", cursor)] if cursor else [])
            status, data = await get_json(
                self._http,
                self._url,
                provider_type=ProviderType.ANTHROPIC.value,
                headers=headers,
                params=params,
            )
            if status == 410:  # the data was refreshed under the cursor: start again, once
                if restarted:
                    raise invalid()
                restarted, costs, cursor = True, [], None
                continue
            refreshed = _moment(data.get("data_refreshed_at"))
            costs.extend(_cost(as_object(row)) for row in as_list(data.get("data")))
            cursor = next_page(data)
            if cursor is None:
                break
        else:
            raise invalid()
        complete = None
        if refreshed is not None:  # only whole days are complete
            complete = datetime.combine(refreshed.date(), time(), tzinfo=UTC)
        return BillingReport(merged(costs), complete)
