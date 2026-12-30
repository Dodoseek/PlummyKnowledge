"""Makes ``data/tiny``: a graph and a tokenizer of the form of the official BGE-M3 export, a few kilobytes.

Run by hand when the form changes; ``onnx`` is not a dependency of the project::

    python -m venv /tmp/venv && /tmp/venv/bin/pip install onnx numpy "tokenizers<1"
    /tmp/venv/bin/python apps/backend/tests/embedding_service/make_tiny_model.py

``sentence_embedding`` is the normalized mean of the token vectors under the attention mask, so a wrong mask
or a wrong padding changes the result.
"""

from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
from tokenizers import Tokenizer, models, pre_tokenizers, processors

DIMENSIONS = 16
WORDS = ["<s>", "<pad>", "</s>", "<unk>", "hello", "world", "привет", "мир", "one", "two", "three", "four"]


def main() -> None:
    directory = Path(__file__).parent / "data" / "tiny"
    directory.mkdir(parents=True, exist_ok=True)
    table = np.random.default_rng(7).standard_normal((len(WORDS), DIMENSIONS)).astype(np.float32)
    nodes = [
        helper.make_node("Gather", ["table", "input_ids"], ["token_embeddings"]),
        helper.make_node("Cast", ["attention_mask"], ["mask"], to=TensorProto.FLOAT),
        helper.make_node("Unsqueeze", ["mask"], ["mask3"], axes=[2]),
        helper.make_node("Mul", ["token_embeddings", "mask3"], ["masked"]),
        helper.make_node("ReduceSum", ["masked"], ["sum"], axes=[1], keepdims=0),
        helper.make_node("LpNormalization", ["sum"], ["sentence_embedding"], axis=1, p=2),
    ]
    ids = [
        helper.make_tensor_value_info(n, TensorProto.INT64, ["b", "s"])
        for n in ("input_ids", "attention_mask")
    ]
    outputs = [
        helper.make_tensor_value_info("token_embeddings", TensorProto.FLOAT, ["b", "s", DIMENSIONS]),
        helper.make_tensor_value_info("sentence_embedding", TensorProto.FLOAT, ["b", DIMENSIONS]),
    ]
    graph = helper.make_graph(nodes, "tiny", ids, outputs, [numpy_helper.from_array(table, "table")])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 11)], ir_version=6)
    onnx.save(
        model,
        str(directory / "model.onnx"),
        save_as_external_data=True,
        location="model.onnx_data",
        size_threshold=0,
    )
    tokenizer = Tokenizer(models.WordLevel({word: n for n, word in enumerate(WORDS)}, unk_token="<unk>"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.add_special_tokens(WORDS[:4])
    tokenizer.post_processor = processors.TemplateProcessing(
        single="<s> $A </s>", special_tokens=[("<s>", 0), ("</s>", 2)]
    )
    tokenizer.save(str(directory / "tokenizer.json"))


if __name__ == "__main__":
    main()
