from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import pytest

from plummy.core.model_files import MANIFEST, manifest_of, model_directory
from plummy.domain.local_models import LocalModelSpec, ModelFile
from plummy.embedding_service.runtime import ModelRuntime
from plummy.embedding_service.settings import Device

FAKE_COMMAND = (sys.executable, "-m", "tests.embedding_service.fake_child")
CONTENT = {"config.json": b"{}", "model.onnx": b"not a real graph"}
SPEC = LocalModelSpec(
    key="bge-m3",
    repository="BAAI/bge-m3",
    revision="0" * 40,
    folder="onnx",
    files=tuple(ModelFile(name, len(data), sha256(data).hexdigest()) for name, data in CONTENT.items()),
    dimensions=16,
    max_tokens=8192,
)


def install(models: Path, spec: LocalModelSpec = SPEC) -> Path:
    directory = model_directory(models, spec)
    directory.mkdir(parents=True)
    for name, data in CONTENT.items():
        (directory / name).write_bytes(data)
    (directory / MANIFEST).write_text(json.dumps(manifest_of(spec)))
    return directory


@dataclass
class Fake:
    models: Path
    starts_file: Path
    log_file: Path

    @property
    def starts(self) -> list[int]:
        """Process ids of every model process that was started."""
        return (
            [int(line) for line in self.starts_file.read_text().split()] if self.starts_file.exists() else []
        )

    @property
    def calls(self) -> list[str]:
        return self.log_file.read_text().splitlines() if self.log_file.exists() else []

    def runtime(self, **options: object) -> ModelRuntime:
        defaults: dict[str, object] = {"device": Device.CPU, "threads": 1, "load_timeout": 20.0}
        return ModelRuntime(SPEC, self.models, FAKE_COMMAND, **{**defaults, **options})  # type: ignore[arg-type]


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("PYTHONPATH", f"{root / 'src'}:{root}")
    result = Fake(tmp_path / "models", tmp_path / "starts", tmp_path / "log")
    monkeypatch.setenv("FAKE_CHILD_STARTS", str(result.starts_file))
    monkeypatch.setenv("FAKE_CHILD_LOG", str(result.log_file))
    install(result.models)
    return result


@pytest.fixture
async def runtime(fake: Fake) -> AsyncIterator[ModelRuntime]:
    result = fake.runtime()
    timer = asyncio.create_task(result.unload_when_idle())
    yield result
    timer.cancel()
    await asyncio.wait([timer])
    await result.close()
