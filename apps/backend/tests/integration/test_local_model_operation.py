"""Installing and deleting the local model in the worker (ADR-043 §4) on real PostgreSQL, with a fake hub and
a stand-in for the inference service. The files go through the real downloader."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from plummy.application.local_models.operation import (
    OperationOutcome,
    ResendModelOperation,
    RunModelOperation,
)
from plummy.application.local_models.ports import (
    LocalRuntimeError,
    LocalRuntimeUnavailableError,
    LocalVectors,
    RuntimeInfo,
)
from plummy.core.ids import new_id
from plummy.core.model_files import installed_directory
from plummy.domain.local_models import InstallationStatus, LocalModel, LocalModelSpec, RuntimeStatus
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.engine import create_engine, create_session_factory
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.local_models.files import HubModelFiles
from plummy.workers.app import MODELS_QUEUE
from tests.fake_http import Reply, serve
from tests.fake_hub import FILES, FakeHub, hub_policy, tiny_spec
from tests.integration.harness import Harness, running_auth_app
from tests.integration.rbac import audit_actions

pytestmark = pytest.mark.integration

SIZE = sum(len(data) for data in FILES.values())


@dataclass
class FakeRuntime:
    """The inference service: sees a model when its directory is complete."""

    models: Path
    spec: LocalModelSpec
    errors: list[LocalRuntimeError] = field(default_factory=list)  # of the next calls of ``embed``
    unload_error: LocalRuntimeError | None = None
    vector: list[float] = field(default_factory=lambda: [0.5, 0.5, 0.5, 0.5])
    loaded: bool = False
    calls: list[str] = field(default_factory=list)

    @property
    def model_id(self) -> str:
        return self.spec.model_id

    async def info(self) -> RuntimeInfo:
        return RuntimeInfo(
            status=RuntimeStatus.READY if self.loaded else RuntimeStatus.UNLOADED,
            error=None,
            device="cpu" if self.loaded else None,
            last_used_at=None,
            auto_unload_seconds=600,
            auto_unload_managed=False,
            memory_bytes=None,
            active=0,
            queued=0,
            installed=installed_directory(self.models, self.spec) is not None,
            disk_bytes=0,
        )

    async def load(self) -> RuntimeInfo:
        self.loaded = True
        return await self.info()

    async def unload(self) -> RuntimeInfo:
        self.calls.append("unload")
        if self.unload_error is not None:
            raise self.unload_error
        self.loaded = False
        return await self.info()

    async def set_auto_unload(self, seconds: int) -> RuntimeInfo:
        return await self.info()

    async def embed(self, texts: Sequence[str], **options: Any) -> LocalVectors:
        self.calls.append("embed")
        if self.errors:
            raise self.errors.pop(0)
        if installed_directory(self.models, self.spec) is None:
            raise LocalRuntimeError("model_not_installed")
        self.loaded = True
        return LocalVectors([self.vector for _ in texts], 5)


@dataclass
class Env:
    harness: Harness
    hub: FakeHub
    models: Path
    spec: LocalModelSpec
    runtime: FakeRuntime
    http: SafeHttpClient
    uow: SqlAlchemyUnitOfWorkFactory

    def runner(self, **options: Any) -> RunModelOperation:
        """What one run of the task builds."""

        async def sleep(seconds: float) -> None:
            await asyncio.sleep(0.01)

        return RunModelOperation(
            self.uow,
            HubModelFiles(self.http, self.models, self.spec, sleep=sleep, first_byte_patience=5.0),
            self.runtime,
            self.harness.resources.jobs,
            SystemClock(),
            self.spec,
            **{"heartbeat": 0.05, "sleep": sleep, **options},
        )

    async def request(self, status: InstallationStatus = InstallationStatus.DOWNLOADING) -> UUID:
        """What the API does; its own rules are tested with it."""
        operation_id = new_id()
        async with self.uow() as uow:
            model = await uow.local_models.get_for_update(self.spec.key)
            assert model is not None
            model.begin(status, operation_id, by=None)
            await uow.local_models.save(model)
            await uow.commit()
        return operation_id

    async def model(self) -> LocalModel:
        async with self.uow() as uow:
            model = await uow.local_models.get(self.spec.key)
        assert model is not None
        return model

    async def until(self, **expected: Any) -> LocalModel:
        async with asyncio.timeout(10):
            while True:
                model = await self.model()
                if all(getattr(model, name) == value for name, value in expected.items()):
                    return model
                await asyncio.sleep(0.02)

    @property
    def installed(self) -> bool:
        return installed_directory(self.models, self.spec) is not None

    def messages(self) -> int:
        return len(self.harness.queued_messages(MODELS_QUEUE))


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    hub = FakeHub()
    models = tmp_path / "models"
    async with (
        running_auth_app(migrated_database_url, redis_url, tmp_path / "bootstrap") as harness,
        serve(hub.handle) as server,
    ):
        spec = tiny_spec(server.port)
        engine = create_engine(harness.settings, application_name="plummy-test-worker")
        http = SafeHttpClient(hub_policy(server.port))
        try:
            uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
            yield Env(harness, hub, models, spec, FakeRuntime(models, spec), http, uow)
        finally:
            await http.aclose()
            await engine.dispose()


async def install(env: Env) -> None:
    assert await env.runner().execute(await env.request()) is OperationOutcome.DONE


async def test_nothing_is_there_after_the_migration(env: Env) -> None:
    model = await env.model()
    assert (model.status, model.operation_id, model.downloaded_bytes) == (
        InstallationStatus.NOT_DOWNLOADED,
        None,
        0,
    )
    assert (model.batch_size, model.max_tokens, model.auto_unload_seconds) == (8, 1024, 600)
    assert (env.hub.requests, env.messages(), env.models.exists()) == ([], 0, False)


async def test_install(env: Env) -> None:
    await install(env)
    model = await env.model()
    assert (model.status, model.stage, model.error_code) == (InstallationStatus.INSTALLED, None, None)
    assert (model.revision, model.downloaded_bytes) == (env.spec.revision, SIZE)
    assert model.installed_at is not None
    assert (model.operation_id, model.lease_id, model.lease_expires_at) == (None, None, None)
    assert env.installed
    assert env.runtime.calls == ["unload", "embed", "unload"]
    assert not env.runtime.loaded  # installed does not mean loaded
    assert "local_model.installed" in await audit_actions(env.harness)


async def test_progress_is_visible_while_it_downloads(env: Env) -> None:
    env.hub.delay = 0.1
    operation_id = await env.request()
    run = asyncio.create_task(env.runner().execute(operation_id))
    seen = set()
    while not run.done():
        model = await env.model()
        if model.status is InstallationStatus.DOWNLOADING:
            seen.add(model.downloaded_bytes)
        await asyncio.sleep(0.05)
    assert await run is OperationOutcome.DONE
    assert len(seen) > 3
    assert max(seen) <= SIZE


async def test_only_one_run_works_at_a_time(env: Env) -> None:
    env.hub.delay = 0.05
    operation_id = await env.request()
    outcomes = await asyncio.gather(*(env.runner().execute(operation_id) for _ in range(3)))
    assert sorted(outcomes) == ["done", "skipped", "skipped"]
    assert len(env.hub.requests) == len(FILES)
    assert await env.runner().execute(operation_id) is OperationOutcome.SKIPPED  # a repeated message
    assert len(env.hub.requests) == len(FILES)


async def test_cancel_stops_the_download_and_cleans_up(env: Env) -> None:
    env.hub.delay = 0.2
    run = asyncio.create_task(env.runner().execute(await env.request()))
    await env.until(status=InstallationStatus.DOWNLOADING, stage="download")
    while not env.hub.requests:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    cleanup = await env.request(InstallationStatus.DELETING)
    outcomes = await asyncio.gather(run, env.runner().execute(cleanup))
    assert outcomes == [OperationOutcome.SUPERSEDED, OperationOutcome.DONE]
    model = await env.model()
    assert (model.status, model.downloaded_bytes, model.lease_id) == (
        InstallationStatus.NOT_DOWNLOADED,
        0,
        None,
    )
    assert not (env.models / "bge-m3").exists()
    env.hub.delay = 0.0
    await install(env)  # and it can start again


async def test_a_long_download_returns_to_the_queue_and_goes_on(env: Env) -> None:
    env.hub.delay = 0.05
    operation_id = await env.request()
    assert await env.runner(budget=0.3).execute(operation_id) is OperationOutcome.CONTINUES
    paused = await env.model()
    assert (paused.status, paused.lease_id) == (InstallationStatus.DOWNLOADING, None)
    assert env.messages() == 1
    env.hub.requests.clear()
    env.hub.delay = 0.0
    assert await env.runner().execute(operation_id) is OperationOutcome.DONE
    [(name, wanted)] = env.hub.served
    assert name == "weights.bin"
    assert wanted is not None
    assert wanted != "bytes=0-"


async def test_an_operation_of_a_dead_worker_is_sent_again(env: Env) -> None:
    operation_id = await env.request()
    resend = ResendModelOperation(env.uow, env.harness.resources.jobs, SystemClock(), env.spec)
    assert not await resend.execute()  # just requested: its message is on the way
    await env.harness.sql(
        "UPDATE local_models SET updated_at = now() - interval '10 minutes', lease_id = operation_id, "
        "lease_expires_at = now() + interval '1 minute'"
    )
    assert not await resend.execute()  # somebody is doing it
    await env.harness.sql("UPDATE local_models SET lease_expires_at = now() - interval '1 second'")
    assert await resend.execute()
    assert env.messages() == 1
    assert await env.runner().execute(operation_id) is OperationOutcome.DONE
    assert not await resend.execute()


@pytest.mark.parametrize(
    ("break_it", "code"),
    [("offline", "download_failed"), ("damaged", "checksum_mismatch"), ("gone", "download_failed")],
)
async def test_a_failed_download_leaves_no_files(env: Env, break_it: str, code: str) -> None:
    if break_it == "damaged":
        env.hub.files["weights.bin"] = bytes(len(FILES["weights.bin"]))
    elif break_it == "gone":
        del env.hub.files["weights.bin"]
    else:
        env.hub.script = [Reply(503)] * 100
    runner = env.runner()
    assert await runner.execute(await env.request()) is OperationOutcome.FAILED
    model = await env.model()
    assert (model.status, model.error_code, model.downloaded_bytes) == (InstallationStatus.ERROR, code, 0)
    assert not env.installed
    assert not (env.models / "bge-m3").exists()
    assert "embed" not in env.runtime.calls
    assert "local_model.download_failed" in await audit_actions(env.harness)

    env.hub.script, env.hub.files = [], dict(FILES)
    await install(env)
    assert (await env.model()).error_code is None


@pytest.mark.parametrize("problem", ["out_of_memory", "invalid_vectors", "not_unit"])
async def test_a_model_that_does_not_work_is_not_installed(env: Env, problem: str) -> None:
    if problem == "out_of_memory":
        env.runtime.errors = [LocalRuntimeError("out_of_memory")]
    else:
        env.runtime.vector = [1.0] if problem == "invalid_vectors" else [1.0, 1.0, 1.0, 1.0]
    assert await env.runner().execute(await env.request()) is OperationOutcome.FAILED
    model = await env.model()
    expected = "out_of_memory" if problem == "out_of_memory" else "invalid_vectors"
    assert (model.status, model.error_code) == (InstallationStatus.ERROR, expected)

    env.hub.requests.clear()  # the files were right: another attempt only checks them
    env.runtime.vector = [0.5, 0.5, 0.5, 0.5]
    await install(env)
    assert env.hub.requests == []


async def test_the_trial_waits_for_a_service_that_restarts(env: Env) -> None:
    env.runtime.errors = [LocalRuntimeUnavailableError(), LocalRuntimeUnavailableError()]
    await install(env)
    env.runtime.errors = [LocalRuntimeUnavailableError()] * 10
    assert await env.runner().execute(await env.request()) is OperationOutcome.FAILED
    assert (await env.model()).error_code == "runtime_unavailable"


async def test_delete_frees_the_memory_and_the_disk(env: Env) -> None:
    await install(env)
    env.runtime.loaded = True
    assert await env.runner().execute(await env.request(InstallationStatus.DELETING)) is OperationOutcome.DONE
    model = await env.model()
    assert (model.status, model.revision, model.installed_at) == (
        InstallationStatus.NOT_DOWNLOADED,
        None,
        None,
    )
    assert not env.runtime.loaded
    assert env.models.exists()
    assert not (env.models / "bge-m3").exists()
    await install(env)  # downloaded again
    assert env.installed


async def test_delete_waits_for_work_in_progress(env: Env) -> None:
    await install(env)
    env.runtime.unload_error = LocalRuntimeError("model_busy")
    operation_id = await env.request(InstallationStatus.DELETING)
    assert await env.runner().execute(operation_id) is OperationOutcome.RETRY
    assert (await env.model()).status is InstallationStatus.DELETING
    assert not env.installed  # nothing can load it any more
    env.runtime.unload_error = None
    assert await env.runner().execute(operation_id) is OperationOutcome.DONE


async def test_delete_without_the_service(env: Env) -> None:
    await install(env)
    env.runtime.unload_error = LocalRuntimeUnavailableError()
    assert await env.runner().execute(await env.request(InstallationStatus.DELETING)) is OperationOutcome.DONE
    assert (await env.model()).status is InstallationStatus.NOT_DOWNLOADED


async def test_an_expired_lease_does_not_hold_a_cleanup(env: Env) -> None:
    """The worker died in the middle of the download that was cancelled."""
    await env.request()
    async with env.uow() as uow:
        model = await uow.local_models.get_for_update(env.spec.key)
        assert model is not None
        model.lease_id, model.lease_expires_at = new_id(), SystemClock().now() + timedelta(seconds=1)
        await uow.local_models.save(model)
        await uow.commit()
    cleanup = await env.request(InstallationStatus.DELETING)
    assert await env.runner().execute(cleanup) is OperationOutcome.DONE
