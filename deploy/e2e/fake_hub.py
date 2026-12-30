"""Hugging Face for the end-to-end tests (compose.e2e.yaml, ADR-043): the files of the tiny model in ./bge-m3.

Serves exactly the paths of the pinned revision, with ``Range`` like the real hub. The weights come slowly, so
that the test sees the progress. ``GET /_requests`` lists the files that were asked for: nothing may be
downloaded before the administrator asks. Test infrastructure only.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent / "bge-m3"
SPEC = json.loads((ROOT / "spec.json").read_text(encoding="utf-8"))
PREFIX = f"/{SPEC['repository']}/resolve/{SPEC['revision']}/{SPEC['folder']}/"
NAMES = {file["name"] for file in SPEC["files"]}
SLOW = "model.onnx_data"
SLOW_SECONDS = 5.0
PIECES = 20

_lock = threading.Lock()
_requested: list[str] = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - signature of the base class
        return

    def _json(self, status: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._json(200, {"status": "ok"})
            return
        if self.path == "/_requests":
            with _lock:
                self._json(200, {"files": list(_requested)})
            return
        name = self.path.removeprefix(PREFIX)
        if not self.path.startswith(PREFIX) or name not in NAMES:
            self._json(404, {"error": "not found"})
            return
        with _lock:
            _requested.append(name)
        data = (ROOT / name).read_bytes()
        start = 0
        wanted = self.headers.get("Range")
        if wanted is not None:
            start = int(wanted.removeprefix("bytes=").split("-")[0])
        self.send_response(206 if wanted is not None else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data) - start))
        if wanted is not None:
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        self.end_headers()
        size = max(1, len(data) // PIECES)
        try:
            for offset in range(start, len(data), size):
                self.wfile.write(data[offset : offset + size])
                self.wfile.flush()
                if name == SLOW:
                    time.sleep(SLOW_SECONDS / PIECES)
        except (BrokenPipeError, ConnectionResetError):
            return  # the download was cancelled


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # noqa: S104 - inside the test network
