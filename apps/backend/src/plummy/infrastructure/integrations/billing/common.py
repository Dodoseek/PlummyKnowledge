"""The HTTP side shared by the billing adapters (ADR-031 §6).

- Only the provider's fixed official host, through ``SafeHttpClient`` with the ``billing`` purpose; redirects
  are not followed, so the admin key never leaves that host.
- Answers are untrusted input: size-limited, parsed strictly, numbers as ``Decimal`` (never float), and
  never logged, stored or returned as they are: only normalized lines and typed error codes leave.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import httpx

from plummy.application.usage.billing import BillingError
from plummy.core.network.errors import EgressDeniedError, ResponseTooLargeError
from plummy.core.network.policy import EgressPurpose
from plummy.domain.billing import BillingCost, BillingErrorCode
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.ai.common import parse_retry_after

MAX_JSON_BYTES: Final = 8 * 1024 * 1024
TIMEOUT: Final = httpx.Timeout(30.0, connect=10.0)
MAX_PAGES: Final = 200
MAX_AMOUNT: Final = Decimal("1e12")
"""A larger amount for one day and line is not a real bill but a broken answer."""

Params = Sequence[tuple[str, str]]


def error_for(response: httpx.Response) -> BillingError:
    status = response.status_code
    if status == 401:
        return BillingError(BillingErrorCode.KEY_INVALID)
    if status == 403:
        return BillingError(BillingErrorCode.FORBIDDEN)
    if status == 429:
        return BillingError(
            BillingErrorCode.RATE_LIMITED, parse_retry_after(response.headers.get("retry-after"))
        )
    if status >= 500 or status in (408, 409):
        return BillingError(BillingErrorCode.UNAVAILABLE)
    return BillingError(BillingErrorCode.INVALID_RESPONSE)


async def get_json(
    http: SafeHttpClient,
    url: str,
    *,
    provider_type: str,
    headers: Mapping[str, str],
    params: Params,
) -> tuple[int, dict[str, Any]]:
    """``(status, object)`` of ``GET url``; the object is empty for an error status other than the ones
    the caller handles (it maps 410 itself)."""
    try:
        response = await http.request(
            "GET",
            str(httpx.URL(url, params=list(params))),
            purpose=EgressPurpose.BILLING,
            provider_type=provider_type,
            headers={**headers, "Accept": "application/json"},
            timeout=TIMEOUT,
            max_response_bytes=MAX_JSON_BYTES,
        )
    except EgressDeniedError:
        raise BillingError(BillingErrorCode.EGRESS_DENIED) from None
    except ResponseTooLargeError:
        raise BillingError(BillingErrorCode.INVALID_RESPONSE) from None
    except httpx.HTTPError:
        raise BillingError(BillingErrorCode.UNAVAILABLE) from None
    if response.status_code == 410:
        return 410, {}
    if response.status_code != 200:
        raise error_for(response)
    try:
        data = json.loads(response.content, parse_float=Decimal, parse_int=Decimal)
    except (ValueError, UnicodeDecodeError):
        raise BillingError(BillingErrorCode.INVALID_RESPONSE) from None
    if not isinstance(data, dict):
        raise BillingError(BillingErrorCode.INVALID_RESPONSE)
    return 200, data


def invalid() -> BillingError:
    return BillingError(BillingErrorCode.INVALID_RESPONSE)


def as_list(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise invalid()
    return value


def as_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise invalid()
    return value


def optional_text(value: Any, *, max_length: int = 200) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > max_length:
        raise invalid()
    return value or None


def amount(value: Any) -> Decimal:
    """A finite, plausible amount (credits may be negative); strings or ``Decimal`` JSON numbers."""
    if isinstance(value, str):
        try:
            value = Decimal(value.strip())
        except InvalidOperation:
            raise invalid() from None
    if not isinstance(value, Decimal) or not value.is_finite() or abs(value) > MAX_AMOUNT:
        raise invalid()
    return value


def next_page(data: Mapping[str, Any]) -> str | None:
    if data.get("has_more") is not True:
        return None
    cursor = data.get("next_page")
    if not isinstance(cursor, str) or not cursor or len(cursor) > 2048:
        raise invalid()
    return cursor


def merged(costs: Sequence[BillingCost]) -> tuple[BillingCost, ...]:
    """One line per (day, line item, token type, scope): the unique key of the stored lines."""
    totals: dict[tuple[object, ...], BillingCost] = {}
    for cost in costs:
        key = (cost.day, cost.line_item, cost.token_type, cost.scope, cost.currency)
        previous = totals.get(key)
        totals[key] = cost if previous is None else replace(previous, amount=previous.amount + cost.amount)
    return tuple(totals.values())
