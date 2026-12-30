"""The adapter of the local model behind ``EmbeddingProvider`` (ADR-043 §6)."""

from __future__ import annotations

import asyncio

import pytest

from plummy.application.ai.ports import (
    CancellationToken,
    LocalInference,
    ProviderCancelledError,
    ProviderConnection,
    ProviderErrorCode,
    ProviderInvalidResponseError,
    ProviderModelNotFoundError,
    ProviderUnavailableError,
    UnsupportedCapability,
    UsageMeter,
)
from plummy.application.local_models.ports import (
    LocalRuntimeError,
    LocalRuntimeUnavailableError,
    LocalVectors,
)
from plummy.core.network.policy import EgressPolicy, EgressPurpose
from plummy.domain.ai import CHAT_CAPABLE, EMBEDDING_CAPABLE, LOCAL_BASE_URL, ProviderType
from plummy.domain.local_models import BGE_M3
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.ai.common import RetryPolicy
from plummy.infrastructure.integrations.ai.factory import HttpProviderGateway
from plummy.infrastructure.integrations.ai.local import LocalEmbeddingProvider
from tests.fake_local_model import FakeLocalRuntime

CONNECTION = ProviderConnection(
    ProviderType.LOCAL_BGE_M3,
    LOCAL_BASE_URL,
    local=LocalInference(batch_size=2, max_tokens=2048, auto_unload_seconds=90),
)


def provider(runtime: FakeLocalRuntime, delays: list[float] | None = None) -> LocalEmbeddingProvider:
    async def sleep(seconds: float) -> None:
        if delays is not None:
            delays.append(seconds)

    return LocalEmbeddingProvider(runtime, CONNECTION, retry=RetryPolicy(sleep=sleep, jitter=lambda: 1.0))


async def test_vectors_in_order_with_the_settings_of_the_model() -> None:
    runtime, meter = FakeLocalRuntime(), UsageMeter()
    adapter = provider(runtime)
    assert adapter.embedding_capabilities().max_batch == 2
    texts = ["первый текст", "second text", "third"]
    result = await adapter.embed(texts, model_id=BGE_M3.model_id, cancel=CancellationToken(), usage=meter)
    assert [len(vector) for vector in result.vectors] == [1024] * 3
    assert (
        result.vectors[2]
        == (
            await runtime.embed(
                ["third"], max_tokens=1, batch_size=1, auto_unload_seconds=0, interactive=True
            )
        ).dense[0]
    )
    assert runtime.calls[:2] == [("embed", (2, 2048, 2, 90, False)), ("embed", (1, 2048, 2, 90, False))]
    assert result.usage.input_tokens == meter.report.input_tokens == 5


async def test_a_question_goes_first() -> None:
    runtime = FakeLocalRuntime()
    await provider(runtime).embed(["вопрос"], model_id=BGE_M3.model_id, cancel=CancellationToken())
    [(_, (*_rest, interactive))] = runtime.calls
    assert interactive


async def test_another_revision_does_not_answer() -> None:
    """Vectors of two revisions must never meet in one index."""
    runtime = FakeLocalRuntime()
    with pytest.raises(ProviderModelNotFoundError):
        await provider(runtime).embed(["a"], model_id="BAAI/bge-m3@000000000000", cancel=CancellationToken())
    assert runtime.calls == []


@pytest.mark.parametrize(
    ("failure", "code", "attempts"),
    [
        (LocalRuntimeUnavailableError(), ProviderErrorCode.UNAVAILABLE, 3),
        (LocalRuntimeError("queue_full"), ProviderErrorCode.RATE_LIMITED, 3),
        (LocalRuntimeError("out_of_memory"), ProviderErrorCode.UNAVAILABLE, 3),
        (LocalRuntimeError("runtime_crashed"), ProviderErrorCode.UNAVAILABLE, 3),
        (LocalRuntimeError("model_not_installed"), ProviderErrorCode.MODEL_NOT_FOUND, 1),
        (LocalRuntimeError("model_files_invalid"), ProviderErrorCode.MODEL_NOT_FOUND, 1),
        (LocalRuntimeError("invalid_request"), ProviderErrorCode.BAD_REQUEST, 1),
        (LocalRuntimeError("invalid_response"), ProviderErrorCode.INVALID_RESPONSE, 1),
    ],
)
async def test_failures(failure: LocalRuntimeError, code: ProviderErrorCode, attempts: int) -> None:
    runtime, delays = FakeLocalRuntime(errors=[failure] * 5), list[float]()
    with pytest.raises(Exception) as raised:  # noqa: PT011 - the code is compared
        await provider(runtime, delays).embed(["a"], model_id=BGE_M3.model_id, cancel=CancellationToken())
    assert getattr(raised.value, "code", None) is code
    assert (len(runtime.calls), len(delays)) == (attempts, attempts - 1)


async def test_a_short_outage_is_waited_out() -> None:
    runtime = FakeLocalRuntime(errors=[LocalRuntimeUnavailableError(), LocalRuntimeError("queue_full")])
    result = await provider(runtime).embed(["a"], model_id=BGE_M3.model_id, cancel=CancellationToken())
    assert len(result.vectors) == 1


async def test_cancel_does_not_wait_for_the_model() -> None:
    class Slow(FakeLocalRuntime):
        async def embed(self, texts: object, **options: object) -> LocalVectors:  # type: ignore[override]
            await asyncio.sleep(60)
            raise AssertionError

    cancel = CancellationToken()
    work = asyncio.create_task(provider(Slow()).embed(["a"], model_id=BGE_M3.model_id, cancel=cancel))
    await asyncio.sleep(0)
    cancel.cancel()
    with pytest.raises(ProviderCancelledError):
        await asyncio.wait_for(work, 1)


async def test_the_connection_test_does_not_load_the_model() -> None:
    runtime = FakeLocalRuntime()
    ok = await provider(runtime).test_connection(timeout=1)
    assert (ok.ok, ok.models, runtime.loaded, runtime.calls) == (True, (BGE_M3.model_id,), False, [])
    missing = await provider(FakeLocalRuntime(installed=False)).test_connection(timeout=1)
    assert isinstance(missing.error, ProviderModelNotFoundError)
    down = await provider(FakeLocalRuntime(down=True)).test_connection(timeout=1)
    assert isinstance(down.error, ProviderUnavailableError)

    class Strange(FakeLocalRuntime):
        async def info(self) -> object:  # type: ignore[override]
            raise LocalRuntimeError("invalid_response")

    strange = await provider(Strange()).test_connection(timeout=1)
    assert isinstance(strange.error, ProviderInvalidResponseError)


async def test_the_gateway_registers_the_type() -> None:
    http = SafeHttpClient(EgressPolicy())
    try:
        gateway = HttpProviderGateway(http, local=FakeLocalRuntime())
        assert isinstance(gateway.embedding(CONNECTION), LocalEmbeddingProvider)
        assert await gateway.check_endpoint(LOCAL_BASE_URL, ProviderType.LOCAL_BGE_M3) == {
            EgressPurpose.EMBEDDING
        }
        with pytest.raises(UnsupportedCapability):
            gateway.llm(CONNECTION)
        with pytest.raises(UnsupportedCapability):
            HttpProviderGateway(http).embedding(CONNECTION)
    finally:
        await http.aclose()
    assert ProviderType.LOCAL_BGE_M3 in EMBEDDING_CAPABLE
    assert ProviderType.LOCAL_BGE_M3 not in CHAT_CAPABLE
