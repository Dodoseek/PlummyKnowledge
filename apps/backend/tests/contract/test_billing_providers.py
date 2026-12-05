"""Contract tests of the billing adapters (ADR-031 §6) against a local fake server: real sockets through
``SafeHttpClient`` with the ``billing`` purpose, the wire formats of the OpenAI Costs API and the Anthropic
Usage and Cost Analytics API."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest

from plummy.application.usage.billing import BillingError
from plummy.core.instance_config import build_egress_policy, parse_instance_config
from plummy.domain.billing import BillingCost, BillingErrorCode
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.billing.anthropic import BETA, AnthropicBilling
from plummy.infrastructure.integrations.billing.openai import OpenAIBilling
from tests.fake_http import FakeHttpServer, Handler, ReceivedRequest, Reply, serve

KEY = SecretValue("sk-admin-0123456789abcdef")
DAY = date(2026, 12, 1)
LEAK = "provider-internal-detail sk-live-should-never-surface"


@dataclass
class Fixture:
    server: FakeHttpServer
    client: SafeHttpClient

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.port}/costs"


@asynccontextmanager
async def billing_server(handler: Handler, *, purposes: str = '["billing"]') -> AsyncIterator[Fixture]:
    async with serve(handler) as server:
        config = f"""
[[network.allowlist]]
name = "fake-billing"
url = "http://127.0.0.1:{server.port}"
purposes = {purposes}
allowed_cidrs = ["127.0.0.1/32"]
"""
        client = SafeHttpClient(build_egress_policy(parse_instance_config(config.encode())))
        try:
            yield Fixture(server, client)
        finally:
            await client.aclose()


def replies(*sequence: Reply) -> Handler:
    queue: Iterator[Reply] = iter(sequence)
    return lambda _: next(queue)


def query(request: ReceivedRequest) -> list[tuple[str, str]]:
    return parse_qsl(urlsplit(request.target).query)


def unix(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())


# --- OpenAI -------------------------------------------------------------------------------------------


def openai_page(results: list[dict[str, Any]], *, more: str | None = None, day: date = DAY) -> Reply:
    return Reply.json(
        {
            "object": "page",
            "data": [
                {
                    "object": "bucket",
                    "start_time": unix(day),
                    "end_time": unix(day) + 86400,
                    "results": results,
                }
            ],
            "has_more": more is not None,
            "next_page": more,
        }
    )


def openai_result(
    value: Any, line_item: str | None, project: str | None = "proj_1", **extra: Any
) -> dict[str, Any]:
    return {
        "object": "organization.costs.result",
        "amount": {"value": value, "currency": "usd"},
        "line_item": line_item,
        "project_id": project,
        **extra,
    }


async def test_openai_reads_pages_as_decimal_lines() -> None:
    handler = replies(
        openai_page([openai_result(0.000000140000, "text-embedding-3-small, input")], more="page-2"),
        openai_page([openai_result(1.25, "gpt-5-mini, output"), openai_result(0.5, "gpt-5-mini, output")]),
    )
    async with billing_server(handler) as fx:
        report = await OpenAIBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 4), "proj_1")
        first, second = fx.server.requests
    assert first.headers["authorization"] == f"Bearer {KEY.reveal()}"
    params = query(first)
    assert ("start_time", str(unix(DAY))) in params
    assert ("end_time", str(unix(date(2026, 12, 4)))) in params
    assert ("bucket_width", "1d") in params
    assert [v for k, v in params if k == "group_by"] == ["line_item", "project_id"]
    assert ("project_ids", "proj_1") in params
    assert ("page", "page-2") in query(second)
    assert report.costs == (
        BillingCost(
            DAY,
            "text-embedding-3-small, input",
            Decimal("1.4E-7"),
            "text-embedding-3-small",
            "input",
            "proj_1",
        ),
        # two results of one line are summed (the unique key of the stored lines)
        BillingCost(DAY, "gpt-5-mini, output", Decimal("1.75"), "gpt-5-mini", "output", "proj_1"),
    )
    assert isinstance(report.costs[0].amount, Decimal)
    today = datetime.now(UTC).date()
    assert report.data_complete_until == datetime(today.year, today.month, today.day, tzinfo=UTC)


async def test_openai_prefers_the_model_of_the_result_and_keeps_other_lines() -> None:
    handler = replies(
        openai_page(
            [
                openai_result(2, "gpt-5, cached input", model="gpt-5", token_type="input_cached"),
                openai_result("0.30", None, project=None),
            ]
        )
    )
    async with billing_server(handler) as fx:
        report = await OpenAIBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
        assert all(k != "project_ids" for k, _ in query(fx.server.requests[0]))
    assert report.costs == (
        BillingCost(DAY, "gpt-5, cached input", Decimal(2), "gpt-5", "input_cached", "proj_1"),
        BillingCost(DAY, "unlabeled", Decimal("0.30"), None, None, ""),
    )


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, BillingErrorCode.KEY_INVALID),
        (403, BillingErrorCode.FORBIDDEN),
        (429, BillingErrorCode.RATE_LIMITED),
        (500, BillingErrorCode.UNAVAILABLE),
        (503, BillingErrorCode.UNAVAILABLE),
        (400, BillingErrorCode.INVALID_RESPONSE),
        (410, BillingErrorCode.INVALID_RESPONSE),
    ],
)
async def test_openai_maps_errors_to_typed_codes(status: int, code: BillingErrorCode) -> None:
    handler = replies(Reply.json({"error": {"message": LEAK}}, status=status, **{"Retry-After": "7"}))
    async with billing_server(handler) as fx:
        with pytest.raises(BillingError) as caught:
            await OpenAIBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
    assert caught.value.code is code
    assert LEAK not in str(caught.value)
    if code is BillingErrorCode.RATE_LIMITED:
        assert caught.value.retry_after_seconds == 7


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b'{"data": {}}',
        b'{"data": [{"start_time": "yesterday", "results": []}]}',
        b'{"data": [{"start_time": 1796256000, "results": [{"amount": {"value": "lots"}}]}]}',
        b'{"data": [{"start_time": 1796256000, "results": [{"amount": {"value": 1e30}}]}]}',
        b'{"data": [{"start_time": 1796256000, "results": [{"amount": {"value": NaN}}]}]}',
        b'{"data": [], "has_more": true}',
    ],
)
async def test_openai_rejects_malformed_answers(body: bytes) -> None:
    handler = replies(Reply(200, {"Content-Type": "application/json"}, body))
    async with billing_server(handler) as fx:
        with pytest.raises(BillingError) as caught:
            await OpenAIBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
    assert caught.value.code is BillingErrorCode.INVALID_RESPONSE


async def test_redirects_are_not_followed() -> None:
    handler = replies(Reply(302, {"Location": "https://evil.example/steal"}))
    async with billing_server(handler) as fx:
        with pytest.raises(BillingError) as caught:
            await OpenAIBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
        assert len(fx.server.requests) == 1
    assert caught.value.code is BillingErrorCode.INVALID_RESPONSE


async def test_the_billing_purpose_is_required() -> None:
    """An allowlist entry for model calls does not let the admin key through."""
    async with billing_server(replies(), purposes='["llm"]') as fx:
        with pytest.raises(BillingError) as caught:
            await OpenAIBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
        assert fx.server.requests == []
    assert caught.value.code is BillingErrorCode.EGRESS_DENIED


# --- Anthropic ----------------------------------------------------------------------------------------


def anthropic_row(
    cents: str, model: str | None, token_type: str | None, *, cost_type: str = "tokens", day: date = DAY
) -> dict[str, Any]:
    return {
        "starting_at": f"{day.isoformat()}T00:00:00Z",
        "ending_at": f"{day.isoformat()}T23:59:59Z",
        "cost": {"amount": cents, "list_amount": cents, "currency": "USD", "requests": None},
        "group": {
            "model": model,
            "token_type": token_type,
            "cost_type": cost_type,
            "workspace_id": "wrkspc_1",
        },
    }


def anthropic_page(
    rows: list[dict[str, Any]], *, more: str | None = None, refreshed: str | None = None
) -> Reply:
    return Reply.json(
        {"data": rows, "has_more": more is not None, "next_page": more, "data_refreshed_at": refreshed}
    )


async def test_anthropic_reads_cents_and_the_completeness_boundary() -> None:
    handler = replies(
        anthropic_page([anthropic_row("41280.000000", "claude-opus-5-5", "output_tokens")], more="p2"),
        anthropic_page(
            [
                anthropic_row("0.000014", "claude-haiku-5-5", "cache_read_input_tokens"),
                anthropic_row("150.5", "claude-haiku-5-5", None, cost_type="web_search"),
            ],
            refreshed="2026-12-03T04:02:11Z",
        ),
    )
    async with billing_server(handler) as fx:
        report = await AnthropicBilling(fx.client, fx.url).fetch_costs(
            KEY, DAY, date(2026, 12, 4), "wrkspc_1"
        )
        first, second = fx.server.requests
    assert first.headers["x-api-key"] == KEY.reveal()
    assert first.headers["anthropic-beta"] == BETA
    assert "anthropic-version" in first.headers
    params = query(first)
    assert ("starting_at", "2026-12-01T00:00:00Z") in params
    assert ("ending_at", "2026-12-04T00:00:00Z") in params
    assert ("time_bucket_width", "1d") in params
    assert {v for k, v in params if k == "group_by[]"} == {"model", "token_type", "cost_type", "workspace_id"}
    assert ("workspace_ids[]", "wrkspc_1") in params
    assert ("page", "p2") in query(second)
    assert report.costs == (
        BillingCost(DAY, "claude-opus-5-5", Decimal("412.8"), "claude-opus-5-5", "output_tokens", "wrkspc_1"),
        BillingCost(
            DAY,
            "claude-haiku-5-5",
            Decimal("0.00000014"),
            "claude-haiku-5-5",
            "cache_read_input_tokens",
            "wrkspc_1",
        ),
        BillingCost(
            DAY, "claude-haiku-5-5, web_search", Decimal("1.505"), "claude-haiku-5-5", None, "wrkspc_1"
        ),
    )
    # only whole days before the refresh are complete
    assert report.data_complete_until == datetime(2026, 12, 3, tzinfo=UTC)


async def test_anthropic_restarts_once_on_an_expired_cursor() -> None:
    handler = replies(
        anthropic_page([anthropic_row("100", "claude-sonnet-5-5", "output_tokens")], more="stale"),
        Reply.json({"error": {"type": "gone"}}, status=410),
        anthropic_page([anthropic_row("200", "claude-sonnet-5-5", "output_tokens")]),
    )
    async with billing_server(handler) as fx:
        report = await AnthropicBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
        assert all(k != "page" for k, _ in query(fx.server.requests[2]))
    assert [cost.amount for cost in report.costs] == [Decimal(2)]  # the first pass is discarded
    assert report.data_complete_until is None


async def test_anthropic_gives_up_after_a_second_expired_cursor() -> None:
    gone = Reply.json({}, status=410)
    handler = replies(gone, gone)
    async with billing_server(handler) as fx:
        with pytest.raises(BillingError) as caught:
            await AnthropicBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
    assert caught.value.code is BillingErrorCode.INVALID_RESPONSE


@pytest.mark.parametrize(
    "row",
    [
        {"starting_at": "2026-12-01", "cost": {"amount": "1"}, "group": {}},  # no time zone
        {"starting_at": "2026-12-01T00:00:00Z", "cost": {"amount": "one"}, "group": {}},
        {"starting_at": "2026-12-01T00:00:00Z", "cost": "1", "group": {}},
        {"cost": {"amount": "1"}, "group": {}},
    ],
)
async def test_anthropic_rejects_malformed_rows(row: dict[str, Any]) -> None:
    async with billing_server(replies(anthropic_page([row]))) as fx:
        with pytest.raises(BillingError) as caught:
            await AnthropicBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
    assert caught.value.code is BillingErrorCode.INVALID_RESPONSE


async def test_anthropic_forbidden_key() -> None:
    handler = replies(Reply.json({"error": {"message": LEAK}}, status=403))
    async with billing_server(handler) as fx:
        with pytest.raises(BillingError) as caught:
            await AnthropicBilling(fx.client, fx.url).fetch_costs(KEY, DAY, date(2026, 12, 2), None)
    assert caught.value.code is BillingErrorCode.FORBIDDEN
