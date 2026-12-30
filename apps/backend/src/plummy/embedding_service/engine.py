"""BGE-M3 on ONNX Runtime (ADR-043 §1). Imported only by the model process, in the ``embeddings`` image.

The official export returns ``sentence_embedding``: CLS pooling and L2 normalization are inside the graph. The
same graph has ``token_embeddings``, from which sparse weights could be computed later.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from plummy.embedding_service.child import LoadOptions, ModelLoadError
from plummy.embedding_service.settings import Device

OUTPUT: Final = "sentence_embedding"
CUDA: Final = "CUDAExecutionProvider"
CPU: Final = "CPUExecutionProvider"
PADDING: Final = "<pad>"
END: Final = "</s>"


class OnnxEngine:
    def __init__(self, session: Any, tokenizer: Any, device: str, dimensions: int) -> None:
        self._session, self._tokenizer, self._dimensions = session, tokenizer, dimensions
        self._pad, self._end = tokenizer.token_to_id(PADDING), tokenizer.token_to_id(END)
        if self._pad is None or self._end is None:
            raise ModelLoadError("model_files_invalid", "the tokenizer has no padding or end token")
        self.device = device

    @classmethod
    def load(cls, options: LoadOptions) -> OnnxEngine:
        directory = Path(options.directory)
        tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        # Truncation and padding are done here: the tokenizer's own settings are shared between threads.
        tokenizer.no_truncation()
        tokenizer.no_padding()
        cuda = options.device != Device.CPU and CUDA in ort.get_available_providers()
        if options.device == Device.CUDA and not cuda:
            raise ModelLoadError("device_unavailable", "CUDA was requested but is not available")
        if cuda:
            ort.preload_dlls()
        settings = ort.SessionOptions()
        settings.intra_op_num_threads = options.threads
        settings.inter_op_num_threads = 1
        session = ort.InferenceSession(
            str(directory / "model.onnx"), settings, providers=[CUDA, CPU] if cuda else [CPU]
        )
        on_cuda = CUDA in session.get_providers()  # ONNX Runtime falls back to the CPU without an error
        if options.device == Device.CUDA and not on_cuda:
            raise ModelLoadError("device_unavailable", "the CUDA provider did not start")
        output = next((item for item in session.get_outputs() if item.name == OUTPUT), None)
        if output is None or output.shape[-1] != options.dimensions:
            raise ModelLoadError("model_files_invalid", "the graph has no output of the expected size")
        return cls(session, tokenizer, Device.CUDA if on_cuda else Device.CPU, options.dimensions)

    def embed(self, texts: Sequence[str], max_tokens: int) -> tuple[bytes, int]:
        rows = []
        for encoding in self._tokenizer.encode_batch(list(texts)):
            ids = encoding.ids
            rows.append(ids if len(ids) <= max_tokens else [*ids[: max_tokens - 1], self._end])
        length = max(len(row) for row in rows)
        ids = np.full((len(rows), length), self._pad, dtype=np.int64)
        mask = np.zeros((len(rows), length), dtype=np.int64)
        for number, row in enumerate(rows):
            ids[number, : len(row)] = row
            mask[number, : len(row)] = 1
        [vectors] = self._session.run([OUTPUT], {"input_ids": ids, "attention_mask": mask})
        if vectors.shape != (len(rows), self._dimensions) or not np.isfinite(vectors).all():
            raise ValueError("unexpected output")
        return vectors.astype("<f4").tobytes(), int(mask.sum())
