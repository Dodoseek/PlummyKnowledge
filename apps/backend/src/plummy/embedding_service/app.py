"""The internal HTTP API of the embedding service: only ``backend`` and ``worker`` can reach it (ADR-043 §2).

Errors are ``{"code": "..."}``. Texts are never logged or returned, a validation error included.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from typing import Annotated, Any, Final, Literal

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from plummy.core.logging import configure_logging
from plummy.core.model_files import load_model_spec
from plummy.domain.local_models import (
    BGE_M3,
    DEFAULT_BATCH_SIZE,
    DEFAULT_MAX_TOKENS,
    MAX_AUTO_UNLOAD_SECONDS,
    MAX_BATCH_SIZE,
    LocalModelSpec,
    RuntimeStatus,
)
from plummy.embedding_service.process import ModelProcessError
from plummy.embedding_service.runtime import (
    ClientGoneError,
    EmbedRequest,
    ModelBusyError,
    ModelNotInstalledError,
    ModelRuntime,
    Priority,
    QueueFullError,
    RuntimeState,
)
from plummy.embedding_service.settings import EmbeddingServiceSettings, available_cpus

logger = logging.getLogger(__name__)

CHILD_COMMAND: Final = (sys.executable, "-m", "plummy.embedding_service.child")
MAX_TEXTS: Final = MAX_BATCH_SIZE
MAX_TEXT_CHARS: Final = 200_000

AutoUnload = Annotated[int, Field(ge=0, le=MAX_AUTO_UNLOAD_SECONDS)]


class EmbedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    texts: list[Annotated[str, Field(max_length=MAX_TEXT_CHARS)]] = Field(min_length=1, max_length=MAX_TEXTS)
    outputs: list[Literal["dense"]] = Field(default=["dense"], min_length=1, max_length=1)
    max_tokens: int = Field(default=DEFAULT_MAX_TOKENS, ge=2)
    batch_size: int = Field(default=DEFAULT_BATCH_SIZE, ge=1, le=MAX_BATCH_SIZE)
    interactive: bool = False
    auto_unload_seconds: AutoUnload | None = None


class EmbedAnswer(BaseModel):
    dense: list[str]  # base64 of little-endian float32
    dimensions: int
    tokens: int


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_unload_seconds: AutoUnload


class StatusAnswer(BaseModel):
    model: str
    runtime_status: RuntimeStatus
    error: str | None
    device: str | None
    last_used_at: datetime | None
    auto_unload_seconds: int
    auto_unload_managed: bool
    memory_bytes: int | None
    active: int
    queued: int
    installed: bool
    disk_bytes: int


def _error(status_code: int, code: str) -> JSONResponse:
    return JSONResponse({"code": code}, status_code=status_code)


def create_app(
    settings: EmbeddingServiceSettings | None = None,
    *,
    spec: LocalModelSpec | None = None,
    command: Sequence[str] = CHILD_COMMAND,
) -> FastAPI:
    settings = settings or EmbeddingServiceSettings()
    if spec is None:
        path = settings.embedding_model_spec_file
        spec = load_model_spec(path) if path is not None else BGE_M3
    configure_logging(settings.log_level)
    runtime = ModelRuntime(
        spec,
        settings.embedding_models_path,
        command,
        device=settings.embedding_device,
        threads=settings.embedding_threads or available_cpus(),
        concurrency=settings.embedding_max_concurrency,
        queue_size=settings.embedding_queue_size,
        load_timeout=settings.embedding_load_timeout_seconds,
        auto_unload=settings.model_auto_unload_timeout,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        timer = asyncio.create_task(runtime.unload_when_idle())
        try:
            yield
        finally:
            timer.cancel()
            with suppress(asyncio.CancelledError):
                await timer
            await runtime.close()

    app = FastAPI(
        title="plummy-embedding-service", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.runtime = runtime

    def answer(state: RuntimeState) -> StatusAnswer:
        return StatusAnswer(
            model=spec.model_id,
            runtime_status=state.status,
            error=state.error,
            device=state.device,
            last_used_at=state.last_used_at,
            auto_unload_seconds=state.auto_unload_seconds,
            auto_unload_managed=state.auto_unload_managed,
            memory_bytes=state.memory_bytes,
            active=state.active,
            queued=state.queued,
            installed=state.installed,
            disk_bytes=state.disk_bytes,
        )

    async def current() -> StatusAnswer:
        return answer(await runtime.state())

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_request")

    @app.exception_handler(ModelNotInstalledError)
    async def not_installed(request: Request, exc: ModelNotInstalledError) -> JSONResponse:
        return _error(status.HTTP_409_CONFLICT, "model_not_installed")

    @app.exception_handler(ModelBusyError)
    async def busy(request: Request, exc: ModelBusyError) -> JSONResponse:
        return _error(status.HTTP_409_CONFLICT, "model_busy")

    @app.exception_handler(QueueFullError)
    async def queue_full(request: Request, exc: QueueFullError) -> JSONResponse:
        return _error(status.HTTP_503_SERVICE_UNAVAILABLE, "queue_full")

    @app.exception_handler(ClientGoneError)
    async def client_gone(request: Request, exc: ClientGoneError) -> JSONResponse:
        return _error(499, "client_closed_request")

    @app.exception_handler(ModelProcessError)
    async def process_failed(request: Request, exc: ModelProcessError) -> JSONResponse:
        return _error(status.HTTP_503_SERVICE_UNAVAILABLE, exc.code)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok"}

    @app.get("/v1/status")
    async def get_status() -> StatusAnswer:
        return await current()

    @app.post("/v1/embed")
    async def embed(body: EmbedBody, request: Request) -> EmbedAnswer:
        if body.model != spec.model_id:
            raise ModelNotInstalledError
        if body.auto_unload_seconds is not None:
            runtime.set_auto_unload(body.auto_unload_seconds)
        vectors, tokens = await runtime.embed(
            EmbedRequest(
                texts=body.texts,
                max_tokens=min(body.max_tokens, spec.max_tokens),
                batch_size=body.batch_size,
                priority=Priority.INTERACTIVE if body.interactive else Priority.BATCH,
            ),
            client_gone=request.is_disconnected,
        )
        size = spec.dimensions * 4
        return EmbedAnswer(
            dense=[
                base64.b64encode(vectors[start : start + size]).decode("ascii")
                for start in range(0, len(vectors), size)
            ],
            dimensions=spec.dimensions,
            tokens=tokens,
        )

    @app.post("/v1/load", status_code=status.HTTP_202_ACCEPTED)
    async def load() -> StatusAnswer:
        runtime.start_loading()
        return await current()

    @app.post("/v1/unload")
    async def unload() -> StatusAnswer:
        await runtime.unload()
        return await current()

    @app.put("/v1/settings")
    async def put_settings(body: SettingsBody) -> StatusAnswer:
        runtime.set_auto_unload(body.auto_unload_seconds)
        return await current()

    return app
