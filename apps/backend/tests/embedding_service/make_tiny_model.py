"""Makes the stand-ins for BGE-M3: a graph and a tokenizer of the form of the official export, in kilobytes.

- ``data/tiny`` (16 dimensions) for the tests of the service;
- ``deploy/e2e/bge-m3`` (1024 dimensions, a larger vocabulary, ``spec.json`` with sizes and checksums) for the
  end-to-end tests, served by ``deploy/e2e/fake_hub.py``.

Run by hand when the form changes; ``onnx`` is not a dependency of the project::

    python -m venv /tmp/venv && /tmp/venv/bin/pip install onnx numpy "tokenizers<1"
    /tmp/venv/bin/python apps/backend/tests/embedding_service/make_tiny_model.py

``sentence_embedding`` is the normalized mean of the token vectors under the attention mask, so a wrong mask
or a wrong padding changes the result. Texts that share words are close, which is all a search test needs.
"""

import json
from hashlib import sha256
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
from tokenizers import Tokenizer, models, normalizers, pre_tokenizers, processors

DIMENSIONS = 16
SPECIAL = ["<s>", "<pad>", "</s>", "<unk>"]
WORDS = ["hello", "world", "привет", "мир", "one", "two", "three", "four"]
# Of the documents and questions of the end-to-end test.
E2E_TEXT = """
office parking places are booked at reception every morning how do i book a place
парковка место бронируют утром на как
"""
REPOSITORY = Path(__file__).resolve().parents[4]


def make(directory: Path, words: list[str], copies: int = 1, *, lowercase: bool = False) -> None:
    """``copies``: the vector is repeated that many times, for 1024 dimensions without a large table."""
    directory.mkdir(parents=True, exist_ok=True)
    vocabulary = SPECIAL + words
    table = np.random.default_rng(7).standard_normal((len(vocabulary), DIMENSIONS)).astype(np.float32)
    pooled = "sum" if copies == 1 else "repeated"
    nodes = [
        helper.make_node("Gather", ["table", "input_ids"], ["token_embeddings"]),
        helper.make_node("Cast", ["attention_mask"], ["mask"], to=TensorProto.FLOAT),
        helper.make_node("Unsqueeze", ["mask"], ["mask3"], axes=[2]),
        helper.make_node("Mul", ["token_embeddings", "mask3"], ["masked"]),
        helper.make_node("ReduceSum", ["masked"], ["sum"], axes=[1], keepdims=0),
        *([helper.make_node("Concat", ["sum"] * copies, ["repeated"], axis=1)] if copies > 1 else []),
        helper.make_node("LpNormalization", [pooled], ["sentence_embedding"], axis=1, p=2),
    ]
    ids = [
        helper.make_tensor_value_info(n, TensorProto.INT64, ["b", "s"])
        for n in ("input_ids", "attention_mask")
    ]
    outputs = [
        helper.make_tensor_value_info("token_embeddings", TensorProto.FLOAT, ["b", "s", DIMENSIONS]),
        helper.make_tensor_value_info("sentence_embedding", TensorProto.FLOAT, ["b", DIMENSIONS * copies]),
    ]
    graph = helper.make_graph(nodes, "tiny", ids, outputs, [numpy_helper.from_array(table, "table")])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 11)], ir_version=6)
    (directory / "model.onnx_data").unlink(missing_ok=True)  # onnx appends to an existing file
    onnx.save(
        model,
        str(directory / "model.onnx"),
        save_as_external_data=True,
        location="model.onnx_data",
        size_threshold=0,
    )
    (directory / "model.onnx_data").chmod(0o644)  # onnx writes it for the owner only
    ids_of_words = {word: n for n, word in enumerate(vocabulary)}
    tokenizer = Tokenizer(models.WordLevel(ids_of_words, unk_token="<unk>"))
    if lowercase:
        tokenizer.normalizer = normalizers.Lowercase()
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.add_special_tokens(SPECIAL)
    tokenizer.post_processor = processors.TemplateProcessing(
        single="<s> $A </s>", special_tokens=[("<s>", 0), ("</s>", 2)]
    )
    tokenizer.save(str(directory / "tokenizer.json"))


def write_spec(directory: Path) -> None:
    """The file of ``EMBEDDING_MODEL_SPEC_FILE`` (``plummy.core.model_files.load_model_spec``)."""
    files = [
        {"name": name, "size": len(data), "sha256": sha256(data).hexdigest()}
        for name in ("model.onnx", "model.onnx_data", "tokenizer.json")
        for data in [(directory / name).read_bytes()]
    ]
    spec = {
        "key": "bge-m3",
        "repository": "BAAI/bge-m3",
        "revision": "e2e0" * 10,
        "folder": "onnx",
        "dimensions": 1024,
        "max_tokens": 8192,
        "hub": "http://fake-hub:8080",
        "files": files,
    }
    (directory / "spec.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    make(Path(__file__).parent / "data" / "tiny", WORDS)
    directory = REPOSITORY / "deploy" / "e2e" / "bge-m3"
    make(directory, list(dict.fromkeys(E2E_TEXT.split())), copies=64, lowercase=True)
    write_spec(directory)


if __name__ == "__main__":
    main()
