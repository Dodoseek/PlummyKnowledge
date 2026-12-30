"""The backend's client against the real service (with a stand-in model process) over a real socket."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from ipaddress import ip_network

import pytest
import uvicorn

from plummy.application.local_models.ports import LocalRuntimeError, LocalRuntimeUnavailableError
from plummy.core.network.policy import AllowlistEntry, EgressPolicy, EgressPurpose
from plummy.core.network.urls import parse_egress_url
from plummy.domain.local_models import RuntimeStatus
from plummy.embedding_service.app import create_app
from plummy.embedding_service.settings import EmbeddingServiceSettings
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.local_models.service import EmbeddingServiceClient
from tests.embedding_service.conftest import FAKE_COMMAND, SPEC, Fake
from tests.fake_http import Reply, serve


def policy(url: str) -> EgressPolicy:
    entry = AllowlistEntry(
        name="embedding-service",
        url=parse_egress_url(url),
        purposes=frozenset({EgressPurpose.EMBEDDING}),
        provider_types=frozenset({"local_bge_m3"}),
        allowed_cidrs=(ip_network("127.0.0.0/8"),),
    )
    return EgressPolicy(allowlist=(entry,))


@asynccontextmanager
async def service(fake: Fake, **settings: object) -> AsyncIterator[EmbeddingServiceClient]:
    app = create_app(
        EmbeddingServiceSettings(embedding_models_path=fake.models, **settings),  # type: ignore[arg-type]
        spec=SPEC,
        command=FAKE_COMMAND,
    )
    listener = socket.create_server(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_config=None))
    running = asyncio.create_task(server.serve(sockets=[listener]))
    http = SafeHttpClient(policy(url))
    try:
        while not server.started:  # noqa: ASYNC110 - uvicorn has no event for it
            await asyncio.sleep(0.01)
        yield EmbeddingServiceClient(http, url + "/", SPEC)
    finally:
        await http.aclose()
        server.should_exit = True
        await running


async def test_the_life_of_a_model(fake: Fake) -> None:
    async with service(fake) as client:
        before = await client.info()
        assert (before.status, before.installed, before.memory_bytes) == (RuntimeStatus.UNLOADED, True, None)
        assert (before.auto_unload_seconds, before.auto_unload_managed) == (600, False)

        answer = await client.embed(
            ["вопрос", "answer"], max_tokens=1024, batch_size=8, auto_unload_seconds=120, interactive=True
        )
        assert [len(vector) for vector in answer.dense] == [16, 16]
        assert answer.dense[0] != answer.dense[1]
        assert answer.tokens > 0
        after = await client.info()
        assert (after.status, after.device, after.auto_unload_seconds) == (RuntimeStatus.READY, "cpu", 120)
        assert after.last_used_at is not None
        assert after.last_used_at.tzinfo is not None

        assert (await client.set_auto_unload(0)).auto_unload_seconds == 0
        assert (await client.unload()).status is RuntimeStatus.UNLOADED
        assert (await client.load()).status is RuntimeStatus.LOADING


async def test_the_server_can_fix_the_timeout(fake: Fake) -> None:
    async with service(fake, model_auto_unload_timeout=45) as client:
        await client.set_auto_unload(900)
        info = await client.info()
        assert (info.auto_unload_seconds, info.auto_unload_managed) == (45, True)


async def test_a_refusal_keeps_its_code(fake: Fake) -> None:
    async with service(fake) as client:
        (fake.models / "bge-m3" / SPEC.revision / "manifest.json").unlink()
        with pytest.raises(LocalRuntimeError) as refused:
            await client.load()
        assert refused.value.code == "model_not_installed"


async def test_no_service() -> None:
    http = SafeHttpClient(policy("http://127.0.0.1:9"))
    try:
        with pytest.raises(LocalRuntimeUnavailableError):
            await EmbeddingServiceClient(http, "http://127.0.0.1:9", SPEC).info()
        with pytest.raises(LocalRuntimeUnavailableError):  # not configured
            await EmbeddingServiceClient(http, None, SPEC).info()
        with pytest.raises(LocalRuntimeUnavailableError):  # another address is outside the policy
            await EmbeddingServiceClient(http, "http://127.0.0.1:10", SPEC).info()
    finally:
        await http.aclose()


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (Reply(200, body=b"<html>"), "invalid_response"),
        (Reply.json({"dense": ["AAAA"], "tokens": 1}), "invalid_response"),
        (Reply.json({"dense": [], "tokens": 1}), "invalid_response"),
        (Reply.json({"code": "out_of_memory"}, status=503), "out_of_memory"),
        (Reply.json({"code": "/var/lib/secret path"}, status=500), "failed"),
    ],
)
async def test_strange_answers(reply: Reply, code: str) -> None:
    async with serve(lambda request: reply) as server:
        url = f"http://127.0.0.1:{server.port}"
        http = SafeHttpClient(policy(url))
        try:
            with pytest.raises(LocalRuntimeError) as error:
                await EmbeddingServiceClient(http, url, SPEC).embed(
                    ["a"], max_tokens=512, batch_size=1, auto_unload_seconds=0, interactive=False
                )
            assert error.value.code == code
        finally:
            await http.aclose()
