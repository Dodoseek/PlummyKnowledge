"""The life of the model in memory (ADR-043 §3) with real child processes and a stand-in engine."""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from plummy.core.model_files import MANIFEST, installed_directory, model_directory
from plummy.domain.local_models import BGE_M3, RuntimeStatus
from plummy.embedding_service.process import ModelProcessError
from plummy.embedding_service.runtime import (
    ClientGoneError,
    EmbedRequest,
    ModelBusyError,
    ModelNotInstalledError,
    ModelRuntime,
    Priority,
    QueueFullError,
)
from plummy.embedding_service.settings import available_cpus
from tests.embedding_service.conftest import SPEC, Fake
from tests.embedding_service.fake_vectors import vector_bytes


def ask(*texts: str, priority: Priority = Priority.BATCH, batch_size: int = 8) -> EmbedRequest:
    return EmbedRequest(texts=texts, max_tokens=512, batch_size=batch_size, priority=priority)


def exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def until(condition: Callable[[], Awaitable[bool]], seconds: float = 10) -> None:
    async with asyncio.timeout(seconds):
        while not await condition():  # noqa: ASYNC110 - the state of another process
            await asyncio.sleep(0.02)


def in_status(runtime: ModelRuntime, status: RuntimeStatus) -> Callable[[], Awaitable[bool]]:
    async def check() -> bool:
        return (await runtime.state()).status is status

    return check


async def test_nothing_is_loaded_until_the_first_request(fake: Fake, runtime: ModelRuntime) -> None:
    before = await runtime.state()
    assert (before.status, before.installed, before.last_used_at) == (RuntimeStatus.UNLOADED, True, None)
    assert (before.memory_bytes, before.device) == (None, None)  # no invented values
    assert fake.starts == []

    vectors, tokens = await runtime.embed(ask("привет мир", "hello"))
    assert vectors == vector_bytes("привет мир", 16) + vector_bytes("hello", 16)
    assert tokens == 4 + 3
    after = await runtime.state()
    assert (after.status, after.device, after.active) == (RuntimeStatus.READY, "cpu", 0)
    assert after.last_used_at is not None
    if sys.platform == "linux":
        assert after.memory_bytes is not None
        assert after.memory_bytes > 1_000_000


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
async def test_the_runtime_library_must_not_send_telemetry(fake: Fake, runtime: ModelRuntime) -> None:
    await runtime.embed(ask("a"))
    environment = Path(f"/proc/{fake.starts[0]}/environ").read_bytes().split(b"\0")  # noqa: ASYNC240
    assert b"ORT_DISABLE_TELEMETRY=1" in environment


async def test_the_loaded_model_is_reused(fake: Fake, runtime: ModelRuntime) -> None:
    for _ in range(3):
        await runtime.embed(ask("a"))
    assert len(fake.starts) == 1


async def test_parallel_first_requests_start_one_process(
    fake: Fake, runtime: ModelRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CHILD_LOAD_SECONDS", "0.3")
    results = asyncio.gather(*(runtime.embed(ask(f"text {n}")) for n in range(8)))
    await until(in_status(runtime, RuntimeStatus.LOADING))
    runtime.start_loading()  # and a load asked for meanwhile joins them
    assert [vectors for vectors, _ in await results] == [vector_bytes(f"text {n}", 16) for n in range(8)]
    assert len(fake.starts) == 1


async def test_unload_ends_the_process_and_keeps_the_files(fake: Fake, runtime: ModelRuntime) -> None:
    await runtime.embed(ask("a"))
    [pid] = fake.starts
    assert exists(pid)
    await runtime.unload()
    assert not exists(pid)  # the memory is back
    state = await runtime.state()
    assert (state.status, state.memory_bytes, state.installed) == (RuntimeStatus.UNLOADED, None, True)
    await runtime.unload()  # nothing to do
    await runtime.embed(ask("b"))
    assert len(fake.starts) == 2


async def test_unload_waits_for_the_running_call(fake: Fake, runtime: ModelRuntime) -> None:
    running = asyncio.create_task(runtime.embed(ask("sleep:0.4")))
    await until(lambda: _calls(fake, 1))
    started = time.monotonic()
    await runtime.unload()
    assert running.done()
    assert (await running)[0] == vector_bytes("sleep:0.4", 16)  # finished, not interrupted
    assert time.monotonic() - started < 5


async def _calls(fake: Fake, count: int) -> bool:
    return len(fake.calls) >= count


async def test_unload_gives_up_when_the_call_takes_too_long(fake: Fake) -> None:
    runtime = fake.runtime(unload_wait=0.1)
    running = asyncio.create_task(runtime.embed(ask("sleep:0.6")))
    await until(lambda: _calls(fake, 1))
    with pytest.raises(ModelBusyError):
        await runtime.unload()
    await running
    assert (await runtime.state()).status is RuntimeStatus.READY
    await runtime.close()


async def test_a_request_during_an_unload_loads_the_model_again(fake: Fake, runtime: ModelRuntime) -> None:
    running = asyncio.create_task(runtime.embed(ask("sleep:0.3")))
    await until(lambda: _calls(fake, 1))
    unloading = asyncio.create_task(runtime.unload())
    await asyncio.sleep(0.05)
    late = asyncio.create_task(runtime.embed(ask("late")))
    await asyncio.gather(running, unloading)
    assert (await late)[0] == vector_bytes("late", 16)
    first, second = fake.starts
    assert not exists(first)
    assert exists(second)


async def test_the_model_leaves_the_memory_when_idle(fake: Fake, runtime: ModelRuntime) -> None:
    runtime.set_auto_unload(1)
    await runtime.embed(ask("a"))
    await asyncio.sleep(0.6)
    await runtime.embed(ask("b"))  # the timer starts again
    await asyncio.sleep(0.6)
    assert (await runtime.state()).status is RuntimeStatus.READY
    await until(in_status(runtime, RuntimeStatus.UNLOADED), 5)
    assert not exists(fake.starts[0])
    assert (await runtime.embed(ask("c")))[0] == vector_bytes("c", 16)


async def test_a_long_call_is_not_idleness(fake: Fake, runtime: ModelRuntime) -> None:
    runtime.set_auto_unload(1)
    assert (await runtime.embed(ask("sleep:1.5", "x")))[0].endswith(vector_bytes("x", 16))
    assert len(fake.starts) == 1


async def test_zero_turns_the_timer_off_and_a_change_applies_at_once(
    fake: Fake, runtime: ModelRuntime
) -> None:
    runtime.set_auto_unload(0)
    await runtime.embed(ask("a"))
    await asyncio.sleep(1.2)
    assert (await runtime.state()).status is RuntimeStatus.READY
    runtime.set_auto_unload(1)  # idle for longer than that already
    await until(in_status(runtime, RuntimeStatus.UNLOADED), 3)


async def test_a_question_goes_before_the_rest_of_a_batch(fake: Fake, runtime: ModelRuntime) -> None:
    batch = asyncio.create_task(runtime.embed(ask(*(f"sleep:0.1 {n}" for n in range(6)))))
    await until(lambda: _calls(fake, 1))
    await runtime.embed(ask("question", priority=Priority.INTERACTIVE))
    assert not batch.done()
    vectors, _ = await batch
    assert fake.calls.index("question") <= 2
    assert vectors == b"".join(vector_bytes(f"sleep:0.1 {n}", 16) for n in range(6))  # still in order


async def test_batches_go_to_a_gpu_whole(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CHILD_DEVICE", "cuda")
    runtime = fake.runtime()
    await runtime.embed(ask("a", batch_size=2))  # the first call finds out the device
    await runtime.embed(ask("1", "2", "3", batch_size=2))
    assert fake.calls == ["a", "1|2", "3"]
    await runtime.close()


async def test_the_queue_is_limited(fake: Fake) -> None:
    runtime = fake.runtime(queue_size=2)
    accepted = [asyncio.create_task(runtime.embed(ask(f"sleep:0.2 {n}"))) for n in range(2)]
    await asyncio.sleep(0)
    with pytest.raises(QueueFullError):
        await runtime.embed(ask("too many"))
    await asyncio.gather(*accepted)
    await runtime.embed(ask("fits again"))
    await runtime.close()


async def test_a_cancelled_waiting_call_does_not_take_a_turn(fake: Fake, runtime: ModelRuntime) -> None:
    running = asyncio.create_task(runtime.embed(ask("sleep:0.3")))
    waiting = asyncio.create_task(runtime.embed(ask("waiting")))
    await until(lambda: _calls(fake, 1))
    waiting.cancel()
    await asyncio.wait([waiting])
    await running
    await runtime.embed(ask("next"))
    assert "waiting" not in fake.calls
    state = await runtime.state()
    assert (state.active, state.queued) == (0, 0)


async def test_nothing_is_computed_for_a_client_that_left(fake: Fake, runtime: ModelRuntime) -> None:
    async def gone() -> bool:
        return len(fake.calls) >= 1

    with pytest.raises(ClientGoneError):
        await runtime.embed(ask("first", "second", "third"), client_gone=gone)
    assert fake.calls == ["first"]


async def test_a_crash_is_reported_and_the_next_request_starts_again(
    fake: Fake, runtime: ModelRuntime
) -> None:
    with pytest.raises(ModelProcessError) as caught:
        await runtime.embed(ask("crash"))
    assert caught.value.code == "runtime_crashed"
    state = await runtime.state()
    assert (state.status, state.error) == (RuntimeStatus.ERROR, "runtime_crashed")
    assert (await runtime.embed(ask("again")))[0] == vector_bytes("again", 16)
    assert (await runtime.state()).error is None


async def test_a_failed_call_does_not_end_the_model(fake: Fake, runtime: ModelRuntime) -> None:
    with pytest.raises(ModelProcessError) as caught:
        await runtime.embed(ask("fail"))
    assert caught.value.code == "inference_failed"
    assert (await runtime.state()).status is RuntimeStatus.READY
    await runtime.embed(ask("fine"))
    assert len(fake.starts) == 1


@pytest.mark.parametrize(
    ("variable", "value", "code"),
    [
        ("FAKE_CHILD_LOAD_ERROR", "device_unavailable", "device_unavailable"),
        ("FAKE_CHILD_LOAD_CRASH", "1", "model_load_failed"),
    ],
)
async def test_a_failed_load_is_an_error_state(
    fake: Fake, runtime: ModelRuntime, monkeypatch: pytest.MonkeyPatch, variable: str, value: str, code: str
) -> None:
    monkeypatch.setenv(variable, value)
    with pytest.raises(ModelProcessError) as caught:
        await runtime.embed(ask("a"))
    assert caught.value.code == code
    state = await runtime.state()
    assert (state.status, state.error, state.memory_bytes) == (RuntimeStatus.ERROR, code, None)
    monkeypatch.delenv(variable)
    await runtime.embed(ask("a"))  # fixed: no restart of the service needed
    assert (await runtime.state()).status is RuntimeStatus.READY


async def test_a_load_that_takes_too_long_is_ended(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CHILD_LOAD_SECONDS", "30")
    runtime = fake.runtime(load_timeout=1.0)
    with pytest.raises(ModelProcessError) as caught:
        await runtime.embed(ask("a"))
    assert caught.value.code == "model_load_timeout"
    assert not any(exists(pid) for pid in fake.starts)


async def test_load_in_the_background(fake: Fake, runtime: ModelRuntime) -> None:
    runtime.start_loading()
    assert (await runtime.state()).status is RuntimeStatus.LOADING
    await until(in_status(runtime, RuntimeStatus.READY))
    runtime.start_loading()
    assert (await runtime.state()).status is RuntimeStatus.READY
    assert len(fake.starts) == 1


async def test_close_ends_the_process(fake: Fake) -> None:
    runtime = fake.runtime()
    await runtime.embed(ask("a"))
    await runtime.close()
    assert not exists(fake.starts[0])


# --- files --------------------------------------------------------------------------------------------------


def _remove_manifest(directory: Path) -> None:
    (directory / MANIFEST).unlink()


def _truncate(directory: Path) -> None:
    (directory / "model.onnx").write_bytes(b"not")


def _remove_file(directory: Path) -> None:
    (directory / "config.json").unlink()


def _other_manifest(directory: Path) -> None:
    (directory / MANIFEST).write_text('{"revision": "main"}')


def _broken_manifest(directory: Path) -> None:
    (directory / MANIFEST).write_text("{")


def _link(directory: Path) -> None:
    target = directory.parent / "elsewhere"
    target.write_bytes((directory / "model.onnx").read_bytes())
    (directory / "model.onnx").unlink()
    (directory / "model.onnx").symlink_to(target)


@pytest.mark.parametrize(
    "damage",
    [_remove_manifest, _truncate, _remove_file, _other_manifest, _broken_manifest, _link, shutil.rmtree],
)
async def test_an_incomplete_directory_is_not_a_model(
    fake: Fake, runtime: ModelRuntime, damage: Callable[[Path], object]
) -> None:
    damage(model_directory(fake.models, SPEC))
    assert installed_directory(fake.models, SPEC) is None
    with pytest.raises(ModelNotInstalledError):
        await runtime.embed(ask("a"))
    with pytest.raises(ModelNotInstalledError):
        runtime.start_loading()
    state = await runtime.state()
    assert (state.installed, state.status, state.error) == (False, RuntimeStatus.UNLOADED, None)
    assert fake.starts == []


def test_the_pinned_model() -> None:
    assert BGE_M3.repository == "BAAI/bge-m3"
    assert len(BGE_M3.revision) == 40
    assert (BGE_M3.dimensions, BGE_M3.max_tokens) == (1024, 8192)
    assert BGE_M3.size == 2_284_696_739
    assert BGE_M3.model_id == "BAAI/bge-m3@5617a9f61b02"
    names = [file.name for file in BGE_M3.files]
    assert len(set(names)) == len(names)
    for file in BGE_M3.files:
        assert file.name == Path(file.name).name  # no directories
        assert not file.name.endswith((".bin", ".pt", ".pkl", ".py"))  # nothing that can run code
        assert len(bytes.fromhex(file.sha256)) == 32


def test_cpus_of_the_container(tmp_path: Path) -> None:
    host = os.process_cpu_count() or 1
    limit = tmp_path / "cpu.max"
    assert available_cpus(limit) == host  # no cgroup
    for text, expected in {
        "max 100000": host,
        "100000 100000": 1,
        "50000 100000": 1,
        "9900000 100000": min(host, 99),
        "?": host,
    }.items():
        limit.write_text(text)
        assert available_cpus(limit) == expected
