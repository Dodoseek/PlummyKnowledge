"""The model process: loads the model, answers embedding requests, ends with its input.

``python -m plummy.embedding_service.child``. The first message carries the options, the first answer says
whether the model was loaded. Ending the process is what gives its memory back (ADR-043 §3).
"""

from __future__ import annotations

import os
import sys
import threading
import traceback
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol

from plummy.embedding_service import protocol


class ModelLoadError(Exception):
    """``code`` goes to the service; the message only to the log."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True, slots=True)
class LoadOptions:
    directory: str
    device: str
    threads: int
    concurrency: int
    dimensions: int


class Engine(Protocol):
    device: str

    def embed(self, texts: Sequence[str], max_tokens: int) -> tuple[bytes, int]:
        """Normalized little-endian float32 vectors, one after another, and the number of input tokens."""
        ...


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def serve(load: Callable[[LoadOptions], Engine]) -> int:
    # Libraries may print to the standard output: it belongs to the protocol, so they get stderr instead.
    answers = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    requests = sys.stdin.buffer
    lock = threading.Lock()

    def answer(header: dict[str, Any], payload: bytes = b"") -> None:
        with lock:
            answers.write(protocol.encode(header, payload))
            answers.flush()

    first = protocol.read(requests)
    if first is None:
        return 0
    options = LoadOptions(**first[0])
    try:
        engine = load(options)
    except ModelLoadError as exc:
        _log(f"the model was not loaded: {exc}")
        answer({"loaded": False, "code": exc.code})
        return 1
    except MemoryError:
        answer({"loaded": False, "code": "out_of_memory"})
        return 1
    except Exception:
        # The traceback names files and library calls, never a text: nothing was embedded yet.
        _log(traceback.format_exc())
        answer({"loaded": False, "code": "model_load_failed"})
        return 1
    answer({"loaded": True, "device": engine.device})

    def run(header: dict[str, Any]) -> None:
        try:
            vectors, tokens = engine.embed(header["texts"], header["max_tokens"])
        except Exception as exc:
            # Only the type: a message of the tokenizer or the runtime may quote the text.
            _log(f"inference failed: {type(exc).__name__}")
            answer({"id": header["id"], "ok": False})
            return
        answer({"id": header["id"], "ok": True, "tokens": tokens}, vectors)

    with ThreadPoolExecutor(max_workers=options.concurrency) as pool:
        while (frame := protocol.read(requests)) is not None:
            pool.submit(run, frame[0])
    return 0


def main() -> int:
    from plummy.embedding_service.engine import OnnxEngine  # the only import of ONNX Runtime

    return serve(OnnxEngine.load)


if __name__ == "__main__":
    sys.exit(main())
