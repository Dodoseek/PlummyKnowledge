"""The real engine (ONNX Runtime and tokenizers) on a tiny graph; runs in the embedding-service image."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("onnxruntime", reason="the embeddings extra is not installed")
pytest.importorskip("tokenizers", reason="the embeddings extra is not installed")

from plummy.embedding_service.app import CHILD_COMMAND
from plummy.embedding_service.child import LoadOptions, ModelLoadError
from plummy.embedding_service.engine import OnnxEngine
from plummy.embedding_service.process import ModelProcess, ModelProcessError

pytestmark = pytest.mark.embeddings

TINY = Path(__file__).parent / "data" / "tiny"


def options(directory: Path = TINY, *, device: str = "auto", dimensions: int = 16) -> LoadOptions:
    return LoadOptions(str(directory), device=device, threads=1, concurrency=1, dimensions=dimensions)


@pytest.fixture(scope="module")
def engine() -> OnnxEngine:
    return OnnxEngine.load(options())


def embed(engine: OnnxEngine, *texts: str, max_tokens: int = 64) -> tuple[list[tuple[float, ...]], int]:
    data, tokens = engine.embed(texts, max_tokens)
    assert len(data) == 16 * 4 * len(texts)
    return [struct.unpack_from("<16f", data, 64 * n) for n in range(len(texts))], tokens


def test_vectors_are_normalized_and_do_not_depend_on_the_batch(engine: OnnxEngine) -> None:
    (short, long), tokens = embed(engine, "hello", "привет мир one two three")
    assert tokens == 3 + 7
    for vector in (short, long):
        assert math.isclose(math.hypot(*vector), 1, rel_tol=1e-5)
    assert embed(engine, "hello")[0][0] == pytest.approx(short, abs=1e-6)  # the padding was masked
    assert short != pytest.approx(long, abs=0.1)


def test_a_long_text_is_cut_and_keeps_its_end_token(engine: OnnxEngine) -> None:
    whole, tokens = embed(engine, "one two")
    cut, cut_tokens = embed(engine, "one two three four hello world", max_tokens=4)
    assert (tokens, cut_tokens) == (4, 4)
    assert cut[0] == pytest.approx(whole[0], abs=1e-6)


def test_an_empty_text_has_a_vector(engine: OnnxEngine) -> None:
    [vector], tokens = embed(engine, "")
    assert tokens == 2
    assert math.isclose(math.hypot(*vector), 1, rel_tol=1e-5)


@pytest.mark.parametrize(
    ("changes", "code"),
    [({"device": "cuda"}, "device_unavailable"), ({"dimensions": 1024}, "model_files_invalid")],
)
def test_a_model_that_does_not_fit_is_refused(changes: dict[str, object], code: str) -> None:
    with pytest.raises(ModelLoadError) as caught:
        OnnxEngine.load(options(**changes))  # type: ignore[arg-type]
    assert caught.value.code == code


async def test_the_real_model_process(tmp_path: Path) -> None:
    process = await ModelProcess.start(CHILD_COMMAND, options(), load_timeout=60)
    try:
        assert (process.device, process.alive) == ("cpu", True)
        data, tokens = await process.embed(["hello world"], 64)
        assert (len(data), tokens) == (64, 4)
        if sys.platform == "linux":
            assert (process.memory_bytes() or 0) > 10_000_000
    finally:
        await process.stop()
    assert not process.alive

    broken = tmp_path / "broken"
    shutil.copytree(TINY, broken)
    (broken / "model.onnx").write_bytes(b"not a graph")
    with pytest.raises(ModelProcessError) as caught:
        await ModelProcess.start(CHILD_COMMAND, options(broken), load_timeout=60)
    assert caught.value.code == "model_load_failed"


def test_the_service_itself_does_not_load_the_runtime() -> None:
    """An unloaded model takes no memory: only the model process imports ONNX Runtime."""
    script = (
        "import sys, plummy.embedding_service.app;print('onnxruntime' in sys.modules, 'numpy' in sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)  # noqa: S603
    assert done.stdout.split() == ["False", "False"]
