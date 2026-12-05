"""Anthropic Messages API on raw HTTP: ``/v1/models``, ``/v1/messages`` with SSE streaming.

Pinned to ``anthropic-version: 2026-10-21``. With this version sampling parameters (``temperature``,
``top_p``, ``top_k``) are rejected, so none are sent. Anthropic has no embeddings endpoint.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Final

from plummy.application.ai.ports import (
    CancellationToken,
    ChatRequest,
    ChatStreamEvent,
    ConnectionTestResult,
    Finished,
    FinishReason,
    LLMCapabilities,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderConnection,
    ProviderError,
    ProviderInvalidResponseError,
    ProviderModelNotFoundError,
    ProviderRateLimitedError,
    ProviderUnavailableError,
    TextDelta,
    UsageMeter,
    UsageReport,
)
from plummy.core.network.policy import EgressPurpose
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.ai.common import (
    NO_RETRY,
    ProviderHttp,
    RetryPolicy,
    check_chat_request,
    iter_sse,
    measure_connection,
    model_ids,
    optional_int,
    parse_json_object,
    render_context,
    request_id,
)

ANTHROPIC_BASE_URL: Final = "https://api.anthropic.com"
ANTHROPIC_VERSION: Final = "2026-10-21"
DEFAULT_MAX_OUTPUT_TOKENS: Final = 4096  # required by the API

_STOP_REASONS: Final = {
    "end_turn": FinishReason.STOP,
    "stop_sequence": FinishReason.STOP,
    "max_tokens": FinishReason.LENGTH,
    "refusal": FinishReason.CONTENT_FILTER,
}


_USAGE_FIELDS: Final = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
)


class _MessageUsage:
    """Anthropic's counters as they arrive: ``message_start`` first, then cumulative ``message_delta`` values.

    ``input_tokens`` excludes the cache; the report adds cache reads and writes back in (ADR-031 §1).
    """

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def update(self, usage: Any) -> UsageReport | None:
        if not isinstance(usage, dict):
            return None
        for name in _USAGE_FIELDS:
            value = optional_int(usage.get(name))
            if value is not None:
                self.counts[name] = value  # cumulative: the latest value wins
        return self.report()

    def report(self) -> UsageReport:
        counts = self.counts
        input_parts = [counts[name] for name in _USAGE_FIELDS[:3] if name in counts]
        return UsageReport(
            input_tokens=sum(input_parts) if "input_tokens" in counts else None,
            output_tokens=counts.get("output_tokens"),
            cached_input_tokens=counts.get("cache_read_input_tokens"),
            cache_write_tokens=counts.get("cache_creation_input_tokens"),
        )


def _stream_error(payload: dict[str, Any]) -> ProviderError:
    error = payload.get("error")
    match error.get("type") if isinstance(error, dict) else None:
        case "authentication_error" | "permission_error":
            return ProviderAuthError()
        case "rate_limit_error":
            return ProviderRateLimitedError()
        case "not_found_error":
            return ProviderModelNotFoundError()
        case "invalid_request_error" | "request_too_large":
            return ProviderBadRequestError()
        case _:  # overloaded_error, api_error, unknown
            return ProviderUnavailableError()


class AnthropicProvider:
    def __init__(
        self,
        client: SafeHttpClient,
        connection: ProviderConnection,
        *,
        retry: RetryPolicy | None = None,
    ) -> None:
        headers = {"Accept": "application/json", "anthropic-version": ANTHROPIC_VERSION}
        if connection.api_key is not None:
            headers["x-api-key"] = connection.api_key.reveal()
        self._http = ProviderHttp(client, connection, headers, retry or RetryPolicy())

    def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(streaming=True)

    async def test_connection(self, *, timeout: float) -> ConnectionTestResult:  # noqa: ASYNC109
        async def probe() -> tuple[str, ...]:
            body = await self._http.json(
                "GET", "/v1/models?limit=1000", purpose=EgressPurpose.LLM, timeout=timeout, retry=NO_RETRY
            )
            if not isinstance(body, dict):
                raise ProviderInvalidResponseError
            return model_ids(body.get("data"), "id")

        return await measure_connection(probe, timeout=timeout, provider_type=self._http.provider_type)

    @staticmethod
    def _body(request: ChatRequest) -> dict[str, Any]:
        check_chat_request(request)
        messages: list[dict[str, Any]] = [
            {"role": message.role, "content": message.content} for message in request.messages
        ]
        if request.context:  # its own content block, ahead of the question
            question = request.messages[-1].content
            messages[-1]["content"] = [
                {"type": "text", "text": render_context(request.context)},
                {"type": "text", "text": question},
            ]
        return {
            "model": request.model_id,
            "max_tokens": request.max_output_tokens or DEFAULT_MAX_OUTPUT_TOKENS,
            "system": request.instructions,
            "messages": messages,
            "stream": True,
        }

    async def stream_chat(
        self,
        request: ChatRequest,
        *,
        cancel: CancellationToken,
        timeout: float,  # noqa: ASYNC109
        usage: UsageMeter | None = None,
    ) -> AsyncIterator[ChatStreamEvent]:
        body = self._body(request)
        meter = usage or UsageMeter()
        counters = _MessageUsage()
        reason: FinishReason | None = None
        stopped = False
        async with self._http.stream(
            "/v1/messages",
            purpose=EgressPurpose.LLM,
            timeout=timeout,
            body=body,
            cancel=cancel,
            on_headers=lambda headers: meter.set_request_id(request_id(headers)),
        ) as lines:
            async for event in iter_sse(lines):
                if event.event == "ping":
                    continue
                payload = parse_json_object(event.data)
                kind = payload.get("type", event.event)
                if kind == "error":
                    raise _stream_error(payload)
                if kind == "message_start":
                    message = payload.get("message")
                    report = counters.update(message.get("usage") if isinstance(message, dict) else None)
                    if report is not None:
                        meter.replace(report)
                elif kind == "content_block_delta":
                    delta = payload.get("delta")
                    if isinstance(delta, dict) and delta.get("type") == "text_delta":
                        text = delta.get("text")
                        if isinstance(text, str) and text:
                            yield TextDelta(text)
                elif kind == "message_delta":
                    delta = payload.get("delta")
                    stop = delta.get("stop_reason") if isinstance(delta, dict) else None
                    if isinstance(stop, str):
                        reason = _STOP_REASONS.get(stop, FinishReason.OTHER)
                    report = counters.update(payload.get("usage"))
                    if report is not None:
                        meter.replace(report)
                elif kind == "message_stop":
                    stopped = True
                    break
        if not stopped:
            raise ProviderInvalidResponseError("The provider stream ended unexpectedly.")
        yield Finished(reason or FinishReason.OTHER, meter.report)
