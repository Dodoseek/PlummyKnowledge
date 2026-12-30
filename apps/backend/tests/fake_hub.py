"""A stand-in for Hugging Face with a tiny "model": ranges, interruptions and wrong answers (ADR-043 §4)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256

from plummy.core.instance_config import build_egress_policy, parse_instance_config
from plummy.core.network.policy import EgressPolicy
from plummy.domain.local_models import LocalModelSpec, ModelFile
from tests.fake_http import ReceivedRequest, Reply

REVISION = "a" * 40
FILES = {
    "config.json": b'{"model": "tiny"}',
    "model.onnx": b"graph" * 40,
    "weights.bin": bytes(range(256)) * 400,
}
IN_GIT = frozenset({"config.json"})  # the others are in the large file storage


def tiny_spec(port: int, **changes: object) -> LocalModelSpec:
    values: dict[str, object] = {
        "key": "bge-m3",
        "repository": "BAAI/bge-m3",
        "revision": REVISION,
        "folder": "onnx",
        "files": tuple(
            ModelFile(name, len(data), sha256(data).hexdigest(), in_git=name in IN_GIT)
            for name, data in FILES.items()
        ),
        "dimensions": 4,
        "max_tokens": 8192,
        "hub": f"http://127.0.0.1:{port}",
    }
    return LocalModelSpec(**{**values, **changes})  # type: ignore[arg-type]


def hub_policy(port: int) -> EgressPolicy:
    return build_egress_policy(
        parse_instance_config(
            f"""
[[network.allowlist]]
name = "fake-hub"
url = "http://127.0.0.1:{port}"
purposes = ["models"]
allowed_cidrs = ["127.0.0.0/8"]
""".encode()
        )
    )


@dataclass
class FakeHub:
    files: dict[str, bytes] = field(default_factory=lambda: dict(FILES))
    # Answers to give first, one per request; ``None`` answers normally.
    script: list[Callable[[ReceivedRequest], Reply] | Reply | None] = field(default_factory=list)
    ranges: bool = True
    delay: float = 0.0  # between the pieces of the weights
    requests: list[ReceivedRequest] = field(default_factory=list)

    def handle(self, request: ReceivedRequest) -> Reply:
        self.requests.append(request)
        if self.script and (planned := self.script.pop(0)) is not None:
            return planned if isinstance(planned, Reply) else planned(request)
        return self.file(request)

    def file(self, request: ReceivedRequest) -> Reply:
        base, _, name = request.target.rpartition("/")
        data = self.files.get(name)
        raw = base == f"/BAAI/bge-m3/raw/{REVISION}/onnx"
        if data is None or not (raw or base == f"/BAAI/bge-m3/resolve/{REVISION}/onnx"):
            return Reply(404)
        # As the real hub does (checked 2026-12-30).
        if raw and name not in IN_GIT:
            return Reply(200, body=b"version https://git-lfs.github.com/spec/v1\n")
        if not raw and name in IN_GIT:
            cached = f"/api/resolve-cache/models/BAAI/bge-m3/{REVISION}/onnx%2F{name}"
            return Reply(307, {"Location": cached})
        wanted = request.headers.get("range")
        if wanted is None or not self.ranges:
            if self.delay and len(data) > 10_000:
                pieces = [data[start : start + 5_000] for start in range(0, len(data), 5_000)]
                return Reply(200, chunks=pieces, delay=self.delay)
            return Reply(200, body=data)
        start = int(wanted.removeprefix("bytes=").rstrip("-"))
        if start >= len(data):
            return Reply(416, {"Content-Range": f"bytes */{len(data)}"})
        content_range = f"bytes {start}-{len(data) - 1}/{len(data)}"
        return Reply(206, {"Content-Range": content_range}, data[start:])

    def cut_after(self, size: int) -> Callable[[ReceivedRequest], Reply]:
        """The connection ends in the middle of the file."""

        def reply(request: ReceivedRequest) -> Reply:
            whole = self.file(request)
            whole.headers["Content-Length"] = str(len(whole.body))
            whole.body = whole.body[:size]
            return whole

        return reply

    @property
    def served(self) -> list[tuple[str, str | None]]:
        return [(item.target.rsplit("/", 1)[1], item.headers.get("range")) for item in self.requests]
