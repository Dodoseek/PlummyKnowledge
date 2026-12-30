"""``LLMProvider`` / ``EmbeddingProvider`` ports: requests, events and typed errors (ARCHITECTURE.md §8).

Cloud and local models use the same interfaces; the only difference is the network policy (ADR-007). Adapters
never put provider response bodies, API keys or prompts into error messages.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol

from plummy.core.network.policy import EgressPurpose
from plummy.domain.ai import ProviderType
from plummy.domain.local_models import (
    DEFAULT_AUTO_UNLOAD_SECONDS,
    DEFAULT_BATCH_SIZE,
    DEFAULT_MAX_TOKENS,
)
from plummy.domain.secrets import SecretValue

# --- cancellation ---------------------------------------------------------------------------------------


class CancellationToken:
    """Stops a generation or an embedding batch (§5). Shared between the caller and the adapter."""

    def __init__(self) -> None:
        self._event = asyncio.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    async def wait(self) -> None:
        await self._event.wait()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise ProviderCancelledError


# --- errors ---------------------------------------------------------------------------------------------


class ProviderErrorCode(StrEnum):
    AUTH_FAILED = "provider_auth_failed"
    EGRESS_DENIED = "egress_denied"
    RATE_LIMITED = "provider_rate_limited"
    TIMEOUT = "provider_timeout"
    UNAVAILABLE = "provider_unavailable"
    BAD_REQUEST = "provider_bad_request"
    MODEL_NOT_FOUND = "provider_model_not_found"
    CONTENT_FILTERED = "provider_content_filtered"
    INVALID_RESPONSE = "provider_invalid_response"
    CANCELLED = "provider_cancelled"


class ProviderError(Exception):
    """Base of typed provider errors. ``message`` is safe to show and never contains provider output."""

    code: ProviderErrorCode = ProviderErrorCode.UNAVAILABLE
    default_message = "The provider is unavailable."
    retryable = False

    def __init__(self, message: str | None = None, *, retry_after: float | None = None) -> None:
        super().__init__(message or self.default_message)
        self.message = message or self.default_message
        self.retry_after = retry_after


class ProviderAuthError(ProviderError):
    code = ProviderErrorCode.AUTH_FAILED
    default_message = "The provider rejected the credentials."


class ProviderEgressDeniedError(ProviderError):
    code = ProviderErrorCode.EGRESS_DENIED
    default_message = "Endpoint is not allowed by instance network policy."


class ProviderRateLimitedError(ProviderError):
    code = ProviderErrorCode.RATE_LIMITED
    default_message = "The provider is rate limiting requests."
    retryable = True


class ProviderTimeoutError(ProviderError):
    code = ProviderErrorCode.TIMEOUT
    default_message = "The provider did not respond in time."
    retryable = True


class ProviderUnavailableError(ProviderError):
    code = ProviderErrorCode.UNAVAILABLE
    default_message = "The provider is unavailable."
    retryable = True


class ProviderBadRequestError(ProviderError):
    code = ProviderErrorCode.BAD_REQUEST
    default_message = "The provider rejected the request."


class ProviderModelNotFoundError(ProviderError):
    code = ProviderErrorCode.MODEL_NOT_FOUND
    default_message = "The model is not available at this provider."


class ProviderContentFilteredError(ProviderError):
    code = ProviderErrorCode.CONTENT_FILTERED
    default_message = "The provider declined to generate a response."


class ProviderInvalidResponseError(ProviderError):
    code = ProviderErrorCode.INVALID_RESPONSE
    default_message = "The provider returned an unexpected response."


class ProviderCancelledError(ProviderError):
    code = ProviderErrorCode.CANCELLED
    default_message = "The operation was cancelled."


# --- capabilities and connection tests ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LLMCapabilities:
    streaming: bool = True
    tools: bool = False  # tools are not used in the MVP (§8)
    max_context_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class EmbeddingCapabilities:
    max_batch: int
    dimensions: int | None = None  # model dependent; checked by the embedding profile test


@dataclass(frozen=True, slots=True)
class ConnectionTestResult:
    ok: bool
    latency_ms: int
    models: tuple[str, ...] = ()  # model ids the provider reports, when it lists them
    error: ProviderError | None = None


# --- chat -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class ContextDocument:
    """A retrieved fragment. Untrusted data: adapters keep it apart from the instructions (§8)."""

    id: str  # citation id issued by the backend
    text: str
    title: str | None = None


@dataclass(frozen=True, slots=True)
class ChatRequest:
    model_id: str
    instructions: str
    messages: tuple[ChatMessage, ...]
    context: tuple[ContextDocument, ...] = ()
    max_output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


def _sum(left: int | None, right: int | None) -> int | None:
    if left is None:
        return right
    if right is None:
        return left
    return left + right


@dataclass(frozen=True, slots=True)
class UsageReport:
    """What the provider reported for one call (ADR-031 §1). ``None`` = not reported; never estimated by us.

    ``input_tokens`` counts every input token, cached ones included (Anthropic's separate cache counters are
    added in); ``cached_input_tokens`` and ``cache_write_tokens`` are parts of it. ``reasoning_tokens`` is a
    part of ``output_tokens``. ``compute_ms`` is the local server's own processing time (Ollama).
    """

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    compute_ms: int | None = None
    provider_request_id: str | None = None

    @property
    def tokens_unknown(self) -> bool:
        return self.input_tokens is None and self.output_tokens is None

    def plus(self, other: UsageReport) -> UsageReport:
        """Usage of two calls together (embedding sub-batches). The first request id is kept."""
        return UsageReport(
            input_tokens=_sum(self.input_tokens, other.input_tokens),
            output_tokens=_sum(self.output_tokens, other.output_tokens),
            cached_input_tokens=_sum(self.cached_input_tokens, other.cached_input_tokens),
            cache_write_tokens=_sum(self.cache_write_tokens, other.cache_write_tokens),
            reasoning_tokens=_sum(self.reasoning_tokens, other.reasoning_tokens),
            compute_ms=_sum(self.compute_ms, other.compute_ms),
            provider_request_id=self.provider_request_id or other.provider_request_id,
        )


class UsageMeter:
    """Usage received so far from one call. The adapter updates it as data arrives, so a caller that stops,
    times out or fails still sees what the provider has already reported (ADR-031 §1)."""

    def __init__(self) -> None:
        self.report = UsageReport()

    def replace(self, report: UsageReport) -> None:
        """Takes the latest cumulative report (a stream's counters); the request id survives."""
        self.report = dataclasses.replace(
            report, provider_request_id=report.provider_request_id or self.report.provider_request_id
        )

    def add(self, report: UsageReport) -> None:
        """Adds a finished part of the call (one embedding sub-batch)."""
        self.report = self.report.plus(report)

    def set_request_id(self, request_id: str | None) -> None:
        if request_id and self.report.provider_request_id is None:
            self.report = dataclasses.replace(self.report, provider_request_id=request_id)


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    usage: UsageReport = field(default_factory=UsageReport)


class FinishReason(StrEnum):
    STOP = "stop"
    LENGTH = "length"
    CONTENT_FILTER = "content_filter"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Finished:
    reason: FinishReason
    usage: UsageReport = field(default_factory=UsageReport)


type ChatStreamEvent = TextDelta | Finished


class LLMProvider(Protocol):
    def capabilities(self) -> LLMCapabilities: ...

    async def test_connection(self, *, timeout: float) -> ConnectionTestResult:  # noqa: ASYNC109
        """Never raises: failures come back as ``ok=False`` with a typed error."""
        ...

    def stream_chat(
        self,
        request: ChatRequest,
        *,
        cancel: CancellationToken,
        timeout: float,
        usage: UsageMeter | None = None,
    ) -> AsyncIterator[ChatStreamEvent]:
        """Text deltas, then exactly one :class:`Finished`. Raises :class:`ProviderError`.

        ``usage`` is kept up to date while the stream runs; ``Finished.usage`` is its final value.
        """
        ...


class EmbeddingProvider(Protocol):
    def embedding_capabilities(self) -> EmbeddingCapabilities: ...

    async def test_connection(self, *, timeout: float) -> ConnectionTestResult: ...  # noqa: ASYNC109

    async def embed(
        self,
        texts: Sequence[str],
        *,
        model_id: str,
        cancel: CancellationToken,
        usage: UsageMeter | None = None,
    ) -> EmbeddingResult:
        """One vector per text, in order, and the usage of all requests. Raises :class:`ProviderError`.

        ``usage`` receives each finished sub-batch, so a failure later in the call keeps what was charged.
        """
        ...


# --- configured providers -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LocalInference:
    """How the local model works on a request (ADR-043 §5); set on its settings page."""

    batch_size: int = DEFAULT_BATCH_SIZE
    max_tokens: int = DEFAULT_MAX_TOKENS
    auto_unload_seconds: int = DEFAULT_AUTO_UNLOAD_SECONDS


@dataclass(frozen=True, slots=True)
class ProviderConnection:
    """Where and how to reach one configured provider. ``base_url`` has no trailing slash."""

    provider_type: ProviderType
    base_url: str
    api_key: SecretValue | None = None
    timeout_seconds: float = 60.0
    local: LocalInference | None = None  # only for the local model

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", self.base_url.rstrip("/"))


class EndpointNotAllowed(Exception):  # noqa: N818 - a verdict, not a failure of the checker
    """The base URL does not pass the instance network policy for any purpose. ``reason`` is a fixed code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class InvalidEndpoint(Exception):  # noqa: N818
    """The base URL is not a valid endpoint (syntax, userinfo, query...)."""


class ProviderGateway(Protocol):
    """Builds adapters for configured providers and checks endpoints against the network policy (ADR-007)."""

    def default_base_url(self, provider_type: ProviderType) -> str | None: ...

    async def check_endpoint(self, base_url: str, provider_type: ProviderType) -> frozenset[EgressPurpose]:
        """Purposes (``llm``/``embedding``) the endpoint is allowed for.

        Raises :class:`InvalidEndpoint`, or :class:`EndpointNotAllowed` when it is allowed for none. Resolves
        the name once, so a public-looking host that points inside the network is refused early; the real
        enforcement is still per connection (``SafeHttpClient``).
        """
        ...

    def llm(self, connection: ProviderConnection) -> LLMProvider: ...

    def embedding(self, connection: ProviderConnection) -> EmbeddingProvider:
        """Raises :class:`UnsupportedCapability` for providers without an embeddings API."""
        ...

    async def test_connection(
        self,
        connection: ProviderConnection,
        *,
        purpose: EgressPurpose,
        timeout: float,  # noqa: ASYNC109 - overall budget of the test
    ) -> ConnectionTestResult: ...


class UnsupportedCapability(Exception):  # noqa: N818
    """The provider type has no API for this (e.g. Anthropic has no embeddings)."""
