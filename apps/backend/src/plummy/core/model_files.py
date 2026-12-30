"""The directory of an installed local model (ADR-043 §4): ``<models path>/<key>/<revision>``.

The downloader writes ``manifest.json`` last, before the directory gets its final name. A directory without a
manifest of exactly the expected files, or with a file of another size, is not a model. The checksums are
compared once, when the files are downloaded: hashing two gigabytes on every load would delay each first
request.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from plummy.domain.local_models import LocalModelSpec, ModelFile

MANIFEST: Final = "manifest.json"
PARTIAL: Final = ".partial"
TRASH: Final = ".trash"
_MAX_MANIFEST_BYTES: Final = 64 * 1024


def model_directory(models_path: Path, spec: LocalModelSpec) -> Path:
    return models_path / spec.key / spec.revision


def partial_directory(models_path: Path, spec: LocalModelSpec) -> Path:
    return models_path / spec.key / PARTIAL / spec.revision


def manifest_of(spec: LocalModelSpec) -> dict[str, Any]:
    return {
        "repository": spec.repository,
        "revision": spec.revision,
        "files": {file.name: {"size": file.size, "sha256": file.sha256} for file in spec.files},
    }


def installed_directory(models_path: Path, spec: LocalModelSpec) -> Path | None:
    """The model's directory if it is complete."""
    directory = model_directory(models_path, spec)
    try:
        manifest = directory / MANIFEST
        if manifest.stat().st_size > _MAX_MANIFEST_BYTES:
            return None
        if json.loads(manifest.read_text(encoding="utf-8")) != manifest_of(spec):
            return None
        for file in spec.files:
            path = directory / file.name
            if path.is_symlink() or not path.is_file() or path.stat().st_size != file.size:
                return None
    except (OSError, ValueError):
        return None
    return directory


def disk_usage(models_path: Path, spec: LocalModelSpec) -> int:
    """Bytes of everything kept for the model, unfinished downloads included."""
    total = 0
    for path in (models_path / spec.key).rglob("*"):
        try:
            if path.is_file() and not path.is_symlink():
                total += path.stat().st_size
        except OSError:
            continue  # removed meanwhile
    return total


def load_model_spec(path: Path) -> LocalModelSpec:
    """A stand-in for the pinned model (``EMBEDDING_MODEL_SPEC_FILE``): a tiny model and a fake hub for
    end-to-end tests. Settings refuse the variable when APP_ENV=production."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    files = tuple(ModelFile(item["name"], int(item["size"]), item["sha256"]) for item in raw["files"])
    if any(file.name != Path(file.name).name or file.name.startswith(".") for file in files):
        raise ValueError("a file of the model must be a plain name")
    return LocalModelSpec(
        key=str(raw["key"]),
        repository=str(raw["repository"]),
        revision=str(raw["revision"]),
        folder=str(raw["folder"]),
        files=files,
        dimensions=int(raw["dimensions"]),
        max_tokens=int(raw["max_tokens"]),
        hub=str(raw["hub"]).rstrip("/"),
    )
