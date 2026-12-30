"""The local BGE-M3 model behind the ``EmbeddingProvider`` port (ADR-043 §6).

Vectors come from the embedding service of this installation; the first call loads the model there. A profile
names the revision of the model its vectors were made with, so another revision never answers for it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from plummy.application.ai.ports import (
    CancellationToken,
    ConnectionTestResult,
    EmbeddingCapabilities,
    EmbeddingResult,
    LocalInference,
    ProviderBadRequestError,
    ProviderConnection,
    ProviderError,
    ProviderInvalidResponseError,
    ProviderModelNotFoundError,
    ProviderRateLimitedError,
    ProviderUnavailableError,
    UsageMeter,
    UsageReport,
)
from plummy.application.local_models.ports import (
    MODEL_NOT_INSTALLED,
    LocalModelRuntime,
    LocalRuntimeError,
    LocalRuntimeUnavailableError,
)
from plummy.domain.ai import ProviderType
from plummy.infrastructure.integrations.ai.common import RetryPolicy, measure_connection, race

_NOT_INSTALLED: Final = "The local embedding model is not installed."


def _provider_error(exc: LocalRuntimeError) -> ProviderError:
    if isinstance(exc, LocalRuntimeUnavailableError):
        return ProviderUnavailableError("The embedding service of the local model does not answer.")
    match exc.code:
        case str(code) if code == MODEL_NOT_INSTALLED:
            return ProviderModelNotFoundError(_NOT_INSTALLED)
        case "model_files_invalid":
            return ProviderModelNotFoundError("The files of the local embedding model are damaged.")
        case "queue_full":
            return ProviderRateLimitedError("The local embedding model has too many requests waiting.")
        case "invalid_request":
            return ProviderBadRequestError()
        case "invalid_response":
            return ProviderInvalidResponseError()
        case _:  # out of memory, a crash, a load that took too long: worth another attempt later
            return ProviderUnavailableError("The local embedding model failed.")


class LocalEmbeddingProvider:
    def __init__(
        self, runtime: LocalModelRuntime, connection: ProviderConnection, *, retry: RetryPolicy | None = None
    ) -> None:
        self._runtime, self._retry = runtime, retry or RetryPolicy()
        self._options = connection.local or LocalInference()

    def embedding_capabilities(self) -> EmbeddingCapabilities:
        # One inference batch per request: a question waits for one batch of the indexing, not for many.
        return EmbeddingCapabilities(max_batch=self._options.batch_size)

    async def test_connection(self, *, timeout: float) -> ConnectionTestResult:  # noqa: ASYNC109
        """Looks at the state only: a test must not bring the model into memory."""

        async def probe() -> tuple[str, ...]:
            try:
                info = await self._runtime.info()
            except LocalRuntimeError as exc:
                raise _provider_error(exc) from None
            if not info.installed:
                raise ProviderModelNotFoundError(_NOT_INSTALLED)
            return (self._runtime.model_id,)

        return await measure_connection(probe, timeout=timeout, provider_type=ProviderType.LOCAL_BGE_M3)

    async def embed(
        self,
        texts: Sequence[str],
        *,
        model_id: str,
        cancel: CancellationToken,
        usage: UsageMeter | None = None,
    ) -> EmbeddingResult:
        if model_id != self._runtime.model_id:
            raise ProviderModelNotFoundError(_NOT_INSTALLED)
        meter = usage or UsageMeter()
        size = self._options.batch_size
        vectors: list[list[float]] = []
        for start in range(0, len(texts), size):
            answer = await self._call(texts[start : start + size], cancel, interactive=len(texts) == 1)
            vectors += answer[0]
            meter.add(UsageReport(input_tokens=answer[1]))
        return EmbeddingResult(vectors, meter.report)

    async def _call(
        self, texts: Sequence[str], cancel: CancellationToken, *, interactive: bool
    ) -> tuple[list[list[float]], int]:
        attempt = 1
        while True:
            try:
                answer = await race(
                    cancel,
                    self._runtime.embed(
                        texts,
                        max_tokens=self._options.max_tokens,
                        batch_size=self._options.batch_size,
                        auto_unload_seconds=self._options.auto_unload_seconds,
                        interactive=interactive,
                    ),
                )
                return answer.dense, answer.tokens
            except LocalRuntimeError as exc:
                error = _provider_error(exc)
                delay = self._retry.delay(attempt, error)
                if delay is None:
                    raise error from None
                await race(cancel, self._retry.sleep(delay))
                attempt += 1
