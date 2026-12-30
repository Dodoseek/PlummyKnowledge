"""Live check of the pinned model on the real Hugging Face, with the default network policy (ADR-043 §4).

Downloads every file but the weights (18 MB) and compares the checksums; of the weights only the first bytes
are asked for. Never runs in CI:

    LIVE_MODEL_HUB_TESTS=1 pytest -m live tests/contract/test_model_hub_live.py
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

from plummy.core.network.policy import EgressPolicy, EgressPurpose
from plummy.domain.local_models import BGE_M3
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.local_models.files import HUB_REDIRECTS, HubModelFiles

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("LIVE_MODEL_HUB_TESTS") != "1", reason="LIVE_MODEL_HUB_TESTS=1 not set"
    ),
]

WEIGHTS = "model.onnx_data"


async def test_the_hub_serves_the_pinned_files(tmp_path: Path) -> None:
    small = dataclasses.replace(BGE_M3, files=tuple(file for file in BGE_M3.files if file.name != WEIGHTS))
    http = SafeHttpClient(EgressPolicy())
    try:
        files = HubModelFiles(http, tmp_path, small)
        await files.prepare()
        for file in small.files:
            await files.download(file, lambda _: None)
        await files.verify()

        [weights] = [file for file in BGE_M3.files if file.name == WEIGHTS]
        answer = await http.request(
            "GET",
            f"{BGE_M3.hub}/{BGE_M3.repository}/resolve/{BGE_M3.revision}/{BGE_M3.folder}/{WEIGHTS}",
            purpose=EgressPurpose.MODELS,
            headers={"Range": "bytes=0-15"},
            redirects=HUB_REDIRECTS,
        )
        assert answer.status_code == 206
        assert answer.headers["content-range"] == f"bytes 0-15/{weights.size}"
    finally:
        await http.aclose()
