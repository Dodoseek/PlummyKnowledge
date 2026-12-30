"""A model process without a model: the real protocol and process handling around a stand-in engine.

Texts drive it: ``sleep:<seconds>`` takes that long, ``fail`` raises, ``crash`` ends the process. The
variables ``FAKE_CHILD_*`` make loading slow or fail, and collect the process ids of every start.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from plummy.embedding_service.child import LoadOptions, ModelLoadError, serve
from plummy.embedding_service.settings import Device
from tests.embedding_service.fake_vectors import vector_bytes


class FakeEngine:
    def __init__(self, options: LoadOptions) -> None:
        self.device = os.environ.get("FAKE_CHILD_DEVICE", Device.CPU)
        self._dimensions = options.dimensions
        self._log = Path(os.environ["FAKE_CHILD_LOG"]) if "FAKE_CHILD_LOG" in os.environ else None

    def embed(self, texts: Sequence[str], max_tokens: int) -> tuple[bytes, int]:
        if self._log is not None:
            with self._log.open("a", encoding="utf-8") as log:
                log.write("|".join(texts) + "\n")
        for text in texts:
            if text.startswith("sleep:"):
                time.sleep(float(text.removeprefix("sleep:").split()[0]))
            elif text == "fail":
                raise ValueError(f"cannot embed {text}")
            elif text == "crash":
                os._exit(3)
        print("noise on the standard output")  # must not break the protocol
        tokens = sum(min(len(text.split()) + 2, max_tokens) for text in texts)
        return b"".join(vector_bytes(text, self._dimensions) for text in texts), tokens


def load(options: LoadOptions) -> FakeEngine:
    if "FAKE_CHILD_STARTS" in os.environ:
        with open(os.environ["FAKE_CHILD_STARTS"], "a", encoding="ascii") as starts:
            starts.write(f"{os.getpid()}\n")
    time.sleep(float(os.environ.get("FAKE_CHILD_LOAD_SECONDS", "0")))
    if code := os.environ.get("FAKE_CHILD_LOAD_ERROR"):
        raise ModelLoadError(code)
    if os.environ.get("FAKE_CHILD_LOAD_CRASH"):
        raise RuntimeError("secret detail")
    return FakeEngine(options)


if __name__ == "__main__":
    sys.exit(serve(load))
