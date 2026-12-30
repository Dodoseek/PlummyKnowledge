"""Downloading the files of the local model with the real ``SafeHttpClient`` and a fake hub (ADR-043 §4)."""

from __future__ import annotations

import errno
import os
import shutil
from collections import namedtuple
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from plummy.application.local_models.ports import ModelInstallError
from plummy.core.model_files import MANIFEST, disk_usage, installed_directory, model_directory
from plummy.core.network.policy import EgressPolicy
from plummy.domain.local_models import BGE_M3, LocalModelSpec
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.local_models.files import HubModelFiles
from tests.fake_http import Reply, serve
from tests.fake_hub import FILES, REVISION, FakeHub, hub_policy, tiny_spec

SIZE = sum(len(data) for data in FILES.values())
WEIGHTS = len(FILES["weights.bin"])
Usage = namedtuple("Usage", "total used free")


@dataclass
class Setup:
    hub: FakeHub
    models: Path
    spec: LocalModelSpec
    files: HubModelFiles
    sleeps: list[float]
    progress: list[int] = field(default_factory=list)

    @property
    def partial(self) -> Path:
        return self.models / "bge-m3" / ".partial" / REVISION

    async def download(self) -> None:
        self.progress = [await self.files.prepare()]
        for file in self.spec.files:
            await self.files.download(file, self.progress.append)

    async def install(self) -> None:
        await self.download()
        await self.files.verify()
        await self.files.install()

    def again(self, http: SafeHttpClient) -> None:
        """Another run of the worker."""
        self.files = HubModelFiles(http, self.models, self.spec, sleep=_no_sleep(self.sleeps))


def _no_sleep(sleeps: list[float]) -> object:
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    return sleep


@asynccontextmanager
async def hub(
    tmp_path: Path, *, policy: EgressPolicy | None = None, **changes: object
) -> AsyncIterator[Setup]:
    fake = FakeHub()
    async with serve(fake.handle) as server:
        http = SafeHttpClient(policy if policy is not None else hub_policy(server.port))
        sleeps: list[float] = []
        spec = tiny_spec(server.port)
        files = HubModelFiles(http, tmp_path / "models", spec, sleep=_no_sleep(sleeps), **changes)  # type: ignore[arg-type]
        try:
            yield Setup(fake, tmp_path / "models", spec, files, sleeps)
        finally:
            await http.aclose()


async def test_install_leaves_a_complete_model_and_nothing_else(tmp_path: Path) -> None:
    async with hub(tmp_path) as setup:
        await setup.download()
        assert installed_directory(setup.models, setup.spec) is None  # downloaded is not installed
        await setup.files.verify()
        assert installed_directory(setup.models, setup.spec) is None
        await setup.files.install()

    directory = installed_directory(setup.models, setup.spec)
    assert directory == model_directory(setup.models, setup.spec)
    assert {path.name for path in directory.iterdir()} == {*FILES, MANIFEST}
    assert {name: (directory / name).read_bytes() for name in FILES} == FILES
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in directory.iterdir())
    assert not setup.partial.exists()
    assert sum(setup.progress) == SIZE
    assert setup.hub.served == [(name, None) for name in FILES]
    request = setup.hub.requests[0]
    assert request.headers["accept-encoding"] == "identity"
    assert "authorization" not in request.headers
    assert "cookie" not in request.headers


async def test_git_files_come_from_the_address_that_does_not_redirect(tmp_path: Path) -> None:
    """The hub redirects them to a path with ``%2F``, which the egress policy refuses."""
    async with hub(tmp_path) as setup:
        await setup.install()
    kinds = {item.target.rsplit("/", 1)[1]: item.target.split("/")[3] for item in setup.hub.requests}
    assert kinds == {"config.json": "raw", "model.onnx": "resolve", "weights.bin": "resolve"}


async def test_an_interrupted_download_goes_on_where_it_stopped(tmp_path: Path) -> None:
    async with hub(tmp_path) as setup:
        setup.hub.script = [None, None, setup.hub.cut_after(1000), setup.hub.cut_after(500)]
        await setup.install()
        assert setup.hub.served[2:] == [
            ("weights.bin", None),
            ("weights.bin", "bytes=1000-"),
            ("weights.bin", "bytes=1500-"),
        ]
        assert sum(setup.progress) == SIZE
        assert installed_directory(setup.models, setup.spec) is not None


async def test_another_run_continues_from_the_files_on_the_disk(tmp_path: Path) -> None:
    async with hub(tmp_path) as setup:
        setup.partial.mkdir(parents=True)
        (setup.partial / "config.json").write_bytes(FILES["config.json"])
        (setup.partial / "weights.bin").write_bytes(FILES["weights.bin"][:7000])
        await setup.install()
        assert setup.progress[0] == len(FILES["config.json"]) + 7000
        assert setup.hub.served == [("model.onnx", None), ("weights.bin", "bytes=7000-")]
        assert sum(setup.progress) == SIZE


async def test_a_server_without_ranges_starts_the_file_over(tmp_path: Path) -> None:
    async with hub(tmp_path) as setup:
        setup.hub.ranges = False
        setup.partial.mkdir(parents=True)
        (setup.partial / "weights.bin").write_bytes(b"x" * 9000)
        await setup.install()
        assert sum(setup.progress) == SIZE
        assert installed_directory(setup.models, setup.spec) is not None


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_temporary_answers_are_tried_again(tmp_path: Path, status: int) -> None:
    async with hub(tmp_path) as setup:
        setup.hub.script = [Reply(status), Reply(status)]
        await setup.install()
        assert setup.sleeps == [2.0, 4.0]


async def test_a_wrong_file_is_never_installed(tmp_path: Path) -> None:
    async with hub(tmp_path) as setup:
        setup.hub.files["model.onnx"] = b"GRAPH" * 40  # the same size
        await setup.download()
        with pytest.raises(ModelInstallError, match="checksum_mismatch"):
            await setup.files.verify()
        assert installed_directory(setup.models, setup.spec) is None


@pytest.mark.parametrize(
    "reply",
    [
        Reply(200, body=b"x" * (WEIGHTS + 1)),
        Reply(200, chunks=[b"x" * WEIGHTS, b"y"]),
        Reply(206, {"Content-Range": f"bytes 5-{WEIGHTS - 1}/{WEIGHTS}"}, b"x"),
        Reply(206, {"Content-Range": f"bytes 0-9/{WEIGHTS + 1}"}, b"x"),
        Reply(206, {}, b"x"),
    ],
    ids=["longer", "longer-chunked", "other-offset", "other-size", "no-content-range"],
)
async def test_an_answer_that_is_not_the_pinned_file_is_refused(tmp_path: Path, reply: Reply) -> None:
    async with hub(tmp_path) as setup:
        setup.hub.script = [None, None, reply]
        with pytest.raises(ModelInstallError, match="checksum_mismatch"):
            await setup.download()
        size = (
            (setup.partial / "weights.bin").stat().st_size if (setup.partial / "weights.bin").exists() else 0
        )
        assert size <= WEIGHTS


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_a_refusal_ends_the_download_at_once(tmp_path: Path, status: int) -> None:
    async with hub(tmp_path) as setup:
        setup.hub.script = [Reply(status)]
        with pytest.raises(ModelInstallError, match="download_failed"):
            await setup.download()
        assert setup.sleeps == []


async def test_a_hub_that_never_answers_is_given_up(tmp_path: Path) -> None:
    async with hub(tmp_path, first_byte_patience=5.0) as setup:
        setup.hub.script = [Reply(503)] * 50
        with pytest.raises(ModelInstallError, match="download_failed"):
            await setup.download()
        assert setup.sleeps == [2.0, 4.0]


async def test_only_the_hub_may_be_reached(tmp_path: Path) -> None:
    async with hub(tmp_path, policy=EgressPolicy()) as setup:
        with pytest.raises(ModelInstallError, match="endpoint_not_allowed"):
            await setup.download()
        assert setup.hub.requests == []


async def test_a_redirect_elsewhere_is_refused(tmp_path: Path) -> None:
    async with hub(tmp_path) as setup:
        setup.hub.script = [Reply(302, {"Location": "https://models.example.com/config.json"})]
        with pytest.raises(ModelInstallError, match="endpoint_not_allowed"):
            await setup.download()


async def test_the_disk_must_have_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with hub(tmp_path) as setup:
        monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage(0, 0, SIZE))
        with pytest.raises(ModelInstallError, match="insufficient_disk_space"):
            await setup.download()
        assert setup.hub.requests == []
        monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage(0, 0, int(SIZE * 1.1) + 1))
        await setup.install()


async def test_a_disk_that_fills_up_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(handle: int, data: object) -> int:
        raise OSError(errno.ENOSPC, "No space left on device", "/var/lib/plummy/models")

    async with hub(tmp_path) as setup:
        monkeypatch.setattr(os, "write", full)
        with pytest.raises(ModelInstallError, match="insufficient_disk_space"):
            await setup.download()


async def test_leftovers_are_not_trusted(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.write_bytes(b"precious")
    async with hub(tmp_path) as setup:
        setup.partial.mkdir(parents=True)
        (setup.partial / "weights.bin").symlink_to(outside)
        (setup.partial / "model.onnx").write_bytes(b"x" * 10_000)  # longer than the real one
        (setup.partial / "extra.py").write_bytes(b"print()")
        (setup.partial.parent / "older-revision").mkdir()
        await setup.install()
        directory = installed_directory(setup.models, setup.spec)
        assert directory is not None
        assert {path.name for path in directory.iterdir()} == {*FILES, MANIFEST}
    assert outside.read_bytes() == b"precious"


async def test_an_installed_model_is_checked_again_without_downloading(tmp_path: Path) -> None:
    async with hub(tmp_path) as setup:
        await setup.install()
        setup.hub.requests.clear()
        await setup.install()
        assert setup.hub.requests == []
        assert installed_directory(setup.models, setup.spec) is not None

        damaged = model_directory(setup.models, setup.spec) / "weights.bin"
        damaged.write_bytes(damaged.read_bytes()[:100])
        assert installed_directory(setup.models, setup.spec) is None
        await setup.install()
        assert setup.hub.served == [("weights.bin", "bytes=100-")]
        assert installed_directory(setup.models, setup.spec) is not None


async def test_removal_takes_only_this_model(tmp_path: Path) -> None:
    async with hub(tmp_path) as setup:
        other = setup.models / "other-model" / "file"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"stays")
        await setup.install()
        await setup.files.withdraw()
        assert installed_directory(setup.models, setup.spec) is None
        assert disk_usage(setup.models, setup.spec) > SIZE
        await setup.files.remove()
        assert not (setup.models / "bge-m3").exists()
        assert other.read_bytes() == b"stays"
        await setup.files.remove()  # again: nothing to do
        await setup.install()  # and the model can come back
        assert installed_directory(setup.models, setup.spec) is not None


def test_the_pinned_model_is_the_official_one() -> None:
    assert (BGE_M3.hub, BGE_M3.repository) == ("https://huggingface.co", "BAAI/bge-m3")
    assert len(BGE_M3.revision) == 40
    assert int(BGE_M3.revision, 16)
    assert all(len(file.sha256) == 64 and int(file.sha256, 16) for file in BGE_M3.files)
    assert all(Path(file.name).name == file.name for file in BGE_M3.files)
    assert not any(file.name.endswith((".bin", ".pt", ".pkl", ".py")) for file in BGE_M3.files)
