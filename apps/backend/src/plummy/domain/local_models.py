"""The optional local embedding model (ADR-043): which files it is made of and the states of its installation.

The files, their sizes and their SHA-256 are part of the code: nothing about the source of the model comes
from a request. A new revision is a new entry here, with its own directory and its own embedding profile.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class InstallationStatus(StrEnum):
    """Of the files on the disk; kept in the database."""

    NOT_DOWNLOADED = "not_downloaded"
    DOWNLOADING = "downloading"
    VERIFYING = "verifying"
    INSTALLED = "installed"
    DELETING = "deleting"
    ERROR = "error"


class RuntimeStatus(StrEnum):
    """Of the model in memory; known only to the inference service."""

    UNLOADED = "unloaded"
    LOADING = "loading"
    READY = "ready"
    UNLOADING = "unloading"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ModelFile:
    name: str  # also the file name on the disk: no directories
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class LocalModelSpec:
    key: str  # the directory under the models path
    repository: str
    revision: str  # a commit, never a branch
    folder: str  # of the files in the repository
    files: tuple[ModelFile, ...]
    dimensions: int
    max_tokens: int

    @property
    def size(self) -> int:
        return sum(file.size for file in self.files)

    @property
    def model_id(self) -> str:
        """In embedding profiles and usage records; names the revision the vectors were made with."""
        return f"{self.repository}@{self.revision[:12]}"


BGE_M3: Final = LocalModelSpec(
    key="bge-m3",
    repository="BAAI/bge-m3",
    revision="5617a9f61b028005a4858fdac845db406aefb181",
    folder="onnx",
    files=(
        ModelFile("config.json", 698, "f24afd5de914fba8c668426c43d208a1a54022500c63b2c160be20891686fce8"),
        ModelFile(
            "tokenizer_config.json", 1173, "7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4"
        ),
        ModelFile(
            "special_tokens_map.json", 964, "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835"
        ),
        ModelFile(
            "tokenizer.json", 17_082_821, "6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790"
        ),
        ModelFile("model.onnx", 724_923, "f84251230831afb359ab26d9fd37d5936d4d9bb5d1d5410e66442f630f24435b"),
        ModelFile(
            "Constant_7_attr__value",
            65_552,
            "cdf16f72c5d07b36484056e601ed9687f78477e5d85cee85a34f2406b7fb5906",
        ),
        ModelFile(
            "model.onnx_data",
            2_266_820_608,
            "1eebfb28493f67bba03ce0ef64bfdc7fc5a3bd9d7493f818bb1d78cd798416b4",
        ),
    ),
    dimensions=1024,
    max_tokens=8192,
)

DEFAULT_BATCH_SIZE: Final = 8
MAX_BATCH_SIZE: Final = 64
DEFAULT_MAX_TOKENS: Final = 1024  # the chunks of the index are up to 512 tokens (ARCHITECTURE.md §8.4)
MIN_MAX_TOKENS: Final = 128
DEFAULT_AUTO_UNLOAD_SECONDS: Final = 600  # 0 turns it off
MIN_AUTO_UNLOAD_SECONDS: Final = 30
MAX_AUTO_UNLOAD_SECONDS: Final = 7 * 24 * 3600
