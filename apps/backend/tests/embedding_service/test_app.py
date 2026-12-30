"""The internal HTTP API of the embedding service."""

from __future__ import annotations

import base64
import logging
from collections.abc import AsyncIterator

import httpx
import pytest

from plummy.embedding_service.app import create_app
from plummy.embedding_service.settings import EmbeddingServiceSettings
from tests.embedding_service.conftest import FAKE_COMMAND, SPEC, Fake
from tests.embedding_service.fake_vectors import vector_bytes


@pytest.fixture
async def client(fake: Fake) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(
        EmbeddingServiceSettings(embedding_models_path=fake.models, embedding_queue_size=1),
        spec=SPEC,
        command=FAKE_COMMAND,
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://service") as client,
    ):
        yield client


def body(*texts: str, **extra: object) -> dict[str, object]:
    return {"model": SPEC.model_id, "texts": list(texts), **extra}


async def test_embed_status_and_unload(client: httpx.AsyncClient) -> None:
    assert (await client.get("/health")).json() == {"status": "ok"}
    before = (await client.get("/v1/status")).json()
    assert before["runtime_status"] == "unloaded"
    assert (before["installed"], before["memory_bytes"], before["model"]) == (True, None, SPEC.model_id)

    answer = await client.post("/v1/embed", json=body("a", "b", auto_unload_seconds=120, interactive=True))
    assert answer.status_code == 200, answer.text
    assert [base64.b64decode(item) for item in answer.json()["dense"]] == [
        vector_bytes("a", 16),
        vector_bytes("b", 16),
    ]
    assert (answer.json()["dimensions"], answer.json()["tokens"]) == (16, 6)
    ready = (await client.get("/v1/status")).json()
    assert (ready["runtime_status"], ready["auto_unload_seconds"], ready["queued"]) == ("ready", 120, 0)
    changed = await client.put("/v1/settings", json={"auto_unload_seconds": 0})
    assert changed.json()["auto_unload_seconds"] == 0
    unloaded = await client.post("/v1/unload")
    assert (unloaded.status_code, unloaded.json()["runtime_status"]) == (200, "unloaded")
    loading = await client.post("/v1/load")
    assert (loading.status_code, loading.json()["runtime_status"]) == (202, "loading")


async def test_errors_are_codes(
    client: httpx.AsyncClient, fake: Fake, caplog: pytest.LogCaptureFixture
) -> None:
    async def code(payload: dict[str, object]) -> tuple[int, dict[str, str]]:
        response = await client.post("/v1/embed", json=payload)
        return response.status_code, response.json()

    with caplog.at_level(logging.DEBUG):
        assert await code(body("secret text", model="other")) == (409, {"code": "model_not_installed"})
        assert await code(body("fail")) == (503, {"code": "inference_failed"})
        assert await code(body("crash")) == (503, {"code": "runtime_crashed"})
        for invalid in (
            body(),
            body(*["x"] * 65),
            body("secret text", outputs=["sparse"]),
            body("secret text", max_tokens=0),
            body("secret text", path="/etc/passwd"),
            body("s" * 200_001),
        ):
            assert await code(invalid) == (422, {"code": "invalid_request"})
        (next(fake.models.rglob("model.onnx"))).unlink()
        await client.post("/v1/unload")
        assert await code(body("secret text")) == (409, {"code": "model_not_installed"})
        assert (await client.post("/v1/load")).status_code == 409
    assert "secret text" not in caplog.text
    assert (await client.get("/openapi.json")).status_code == 404
