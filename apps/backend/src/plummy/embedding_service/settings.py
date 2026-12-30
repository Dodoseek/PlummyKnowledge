"""Environment of the embedding service. The settings of the interface come with requests."""

from __future__ import annotations

import math
import os
from enum import StrEnum
from pathlib import Path
from typing import Final, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from plummy.domain.local_models import MAX_AUTO_UNLOAD_SECONDS

DEFAULT_MODELS_PATH: Final = Path("/var/lib/plummy/models")
_CGROUP_CPU: Final = Path("/sys/fs/cgroup/cpu.max")


class Device(StrEnum):
    AUTO = "auto"  # CUDA when the image and the host have it, else the CPU
    CPU = "cpu"
    CUDA = "cuda"


class EmbeddingServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False, env_ignore_empty=True)

    embedding_models_path: Path = DEFAULT_MODELS_PATH
    embedding_device: Device = Device.AUTO
    # Model calls at the same time. More than one needs more memory and rarely makes a CPU faster.
    embedding_max_concurrency: int = Field(default=1, ge=1, le=8)
    # Requests waiting for their turn; the next one is answered 503 and repeated by the caller.
    embedding_queue_size: int = Field(default=32, ge=1, le=1000)
    # Threads of one model call; 0: as many as the CPUs the container may use.
    embedding_threads: int = Field(default=0, ge=0, le=256)
    # Seconds without use after which the model leaves the memory, 0 = never. Set here, it wins over the
    # interface (ADR-043 §5); unset, the interface decides (600 by default).
    model_auto_unload_timeout: int | None = Field(default=None, ge=0, le=MAX_AUTO_UNLOAD_SECONDS)
    # End-to-end tests only: a tiny model instead of the pinned one (refused when APP_ENV=production).
    embedding_model_spec_file: Path | None = None
    app_env: str = "production"
    embedding_load_timeout_seconds: int = Field(default=300, ge=10, le=3600)
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _check_spec(self) -> Self:
        if self.embedding_model_spec_file is not None and self.app_env == "production":
            raise ValueError("EMBEDDING_MODEL_SPEC_FILE is not allowed when APP_ENV=production")
        return self


def available_cpus(cgroup: Path = _CGROUP_CPU) -> int:
    """The CPUs this container may use. ONNX Runtime sees every CPU of the host and would start a thread for
    each, which a CPU limit then throttles."""
    cpus = os.process_cpu_count() or 1
    try:
        quota, period = cgroup.read_text(encoding="ascii").split()
        if quota != "max":
            cpus = min(cpus, max(1, math.ceil(int(quota) / int(period))))
    except (OSError, ValueError):
        pass
    return cpus
