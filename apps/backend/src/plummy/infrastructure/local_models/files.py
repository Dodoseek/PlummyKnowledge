"""Downloads the pinned files of a local model from Hugging Face and puts them in place (ADR-043 §4).

::

    <models path>/<key>/.partial/<revision>/   being downloaded; interrupted downloads go on with ``Range``
    <models path>/<key>/<revision>/            complete: appears by one ``rename``, with its manifest
    <models path>/<key>/.trash/<random>/       withdrawn, about to be removed

Names, sizes and checksums come from :class:`LocalModelSpec`; nothing the server answers becomes a path, a
URL to keep or a size to trust. Files are data: mode 0600, never executed, never unpickled (ONNX and JSON).
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Final

import httpx

from plummy.application.local_models.ports import ModelInstallError
from plummy.core.ids import new_id
from plummy.core.model_files import (
    MANIFEST,
    TRASH,
    manifest_of,
    model_directory,
    partial_directory,
)
from plummy.core.network.errors import EgressDeniedError, ResponseTooLargeError
from plummy.core.network.policy import EgressPurpose, RedirectPolicy
from plummy.domain.local_models import LocalModelSpec, ModelFile
from plummy.infrastructure.http.safe_client import SafeHttpClient

logger = logging.getLogger(__name__)

# Large files are served by the storage behind the hub; ``https`` only, every hop is checked again.
HUB_REDIRECTS: Final = RedirectPolicy(frozenset({"huggingface.co", "*.huggingface.co", "*.hf.co"}))
SPARE_SPACE: Final = 0.1  # of the model's size stays free on the disk
# Without a single new byte for this long the download has failed. Shorter while nothing has arrived at all:
# most likely the server has no way to the internet, and somebody is looking at the progress bar.
PATIENCE_SECONDS: Final = 10 * 60.0
FIRST_BYTE_PATIENCE_SECONDS: Final = 60.0
_TIMEOUT: Final = httpx.Timeout(30.0, connect=10.0)
_HASH_BYTES: Final = 16 * 1024 * 1024
_CONTENT_RANGE: Final = re.compile(r"bytes (\d{1,20})-(\d{1,20})/(\d{1,20})")
_NO_SPACE: Final = frozenset({errno.ENOSPC, errno.EDQUOT})
_OPEN_FLAGS: Final = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)

type Sleep = Callable[[float], Awaitable[None]]


class _TryAgainError(Exception):
    """This attempt failed; the bytes received so far are good."""


def _storage_error(exc: OSError) -> ModelInstallError:
    logger.error("model files: the disk refused", extra={"errno": errno.errorcode.get(exc.errno or 0, "?")})
    full = exc.errno in _NO_SPACE
    return ModelInstallError("insufficient_disk_space" if full else "storage_unavailable")


class HubModelFiles:
    def __init__(
        self,
        http: SafeHttpClient,
        models_path: Path,
        spec: LocalModelSpec,
        *,
        patience: float = PATIENCE_SECONDS,
        first_byte_patience: float = FIRST_BYTE_PATIENCE_SECONDS,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._http, self._spec, self._sleep = http, spec, sleep
        self._patience, self._first_byte_patience = patience, first_byte_patience
        self._root = models_path / spec.key
        self._final = model_directory(models_path, spec)
        self._partial = partial_directory(models_path, spec)
        self._received_any = False

    # --- before the download -----------------------------------------------------------------------------

    async def prepare(self) -> int:
        try:
            present, free = await asyncio.to_thread(self._prepare)
        except OSError as exc:
            raise _storage_error(exc) from None
        if free < (self._spec.size - present) + self._spec.size * SPARE_SPACE:
            raise ModelInstallError("insufficient_disk_space")
        return present

    def _prepare(self) -> tuple[int, int]:
        self._partial.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._final.exists() and not self._partial.exists():
            os.rename(self._final, self._partial)  # installed once: check it again, fetch what is missing
        self._partial.mkdir(mode=0o700, exist_ok=True)
        expected = {file.name: file.size for file in self._spec.files}
        for path in self._partial.parent.iterdir():
            if path != self._partial:
                shutil.rmtree(path, ignore_errors=True)  # an unfinished download of another revision
        present = 0
        for path in self._partial.iterdir():
            size = path.lstat().st_size
            if path.is_symlink() or not path.is_file() or size > expected.get(path.name, -1):
                _discard(path)
            else:
                present += size
        return present, shutil.disk_usage(self._partial).free

    # --- download ----------------------------------------------------------------------------------------

    async def download(self, file: ModelFile, received: Callable[[int], None]) -> None:
        path = self._partial / file.name
        patience_from = time.monotonic()
        failures = 0

        def count(size: int) -> None:
            nonlocal patience_from, failures
            if size > 0:
                self._received_any = True
                patience_from, failures = time.monotonic(), 0
            received(size)

        while True:
            try:
                size = await asyncio.to_thread(_size, path)
                if size == file.size:
                    return
                await self._fetch(file, path, size, count)
            except EgressDeniedError:
                raise ModelInstallError("endpoint_not_allowed") from None
            except OSError as exc:
                raise _storage_error(exc) from None
            except (_TryAgainError, httpx.HTTPError) as exc:
                failures += 1
                patience = self._patience if self._received_any else self._first_byte_patience
                pause = min(30.0, 2.0 ** min(failures, 5))
                logger.warning(
                    "model download interrupted",
                    extra={"file": file.name, "error_type": type(exc).__name__, "failures": failures},
                )
                if time.monotonic() - patience_from + pause > patience:
                    raise ModelInstallError("download_failed") from None
                await self._sleep(pause)

    async def _fetch(
        self, file: ModelFile, path: Path, present: int, received: Callable[[int], None]
    ) -> None:
        spec = self._spec
        # For a git file ``resolve`` redirects to a path with ``%2F``, which the egress policy refuses.
        kind = "raw" if file.in_git else "resolve"
        headers = {"Accept-Encoding": "identity"}
        if present:
            headers["Range"] = f"bytes={present}-"
        try:
            async with self._http.stream(
                "GET",
                f"{spec.hub}/{spec.repository}/{kind}/{spec.revision}/{spec.folder}/{file.name}",
                purpose=EgressPurpose.MODELS,
                headers=headers,
                timeout=_TIMEOUT,
                max_response_bytes=file.size,
                redirects=HUB_REDIRECTS,
            ) as response:
                offset = self._offset(response, file, present)
                if offset != present:
                    received(-present)
                await self._write(response, file, path, offset, received)
        except ResponseTooLargeError:
            raise ModelInstallError("checksum_mismatch") from None  # not the pinned file

    @staticmethod
    def _offset(response: httpx.Response, file: ModelFile, present: int) -> int:
        """Where the body of the answer starts in the file."""
        status = response.status_code
        if status == 200:
            return 0
        if status == 206:
            match = _CONTENT_RANGE.fullmatch(response.headers.get("content-range", ""))
            if match and int(match[1]) == present and int(match[3]) == file.size:
                return present
            raise ModelInstallError("checksum_mismatch")
        if status in (408, 416, 429) or status >= 500:
            raise _TryAgainError
        logger.error("model download refused", extra={"file": file.name, "status": status})
        raise ModelInstallError("download_failed")

    async def _write(
        self,
        response: httpx.Response,
        file: ModelFile,
        path: Path,
        offset: int,
        received: Callable[[int], None],
    ) -> None:
        handle = await asyncio.to_thread(_open_at, path, offset)
        try:
            # As they come from the network: an interruption loses nothing that has arrived.
            async for piece in response.aiter_bytes():
                offset += len(piece)
                if offset > file.size:
                    raise ModelInstallError("checksum_mismatch")
                await asyncio.to_thread(_write_all, handle, piece)
                received(len(piece))
        finally:
            await asyncio.to_thread(os.close, handle)
        if offset < file.size:
            raise _TryAgainError  # the connection ended early without an error

    # --- after the download ------------------------------------------------------------------------------

    async def verify(self) -> None:
        try:
            for file in self._spec.files:
                if await self._checksum(self._partial / file.name, file.size) != file.sha256:
                    logger.error("model file does not match its checksum", extra={"file": file.name})
                    raise ModelInstallError("checksum_mismatch")
        except OSError as exc:
            raise _storage_error(exc) from None

    @staticmethod
    async def _checksum(path: Path, size: int) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for _ in range(0, size + 1, _HASH_BYTES):  # a cancel takes effect between the pieces
                piece = await asyncio.to_thread(handle.read, _HASH_BYTES)
                await asyncio.to_thread(digest.update, piece)
        return digest.hexdigest()

    async def install(self) -> None:
        try:
            await asyncio.to_thread(self._install)
        except OSError as exc:
            raise _storage_error(exc) from None

    def _install(self) -> None:
        manifest = self._partial / MANIFEST
        manifest.write_text(json.dumps(manifest_of(self._spec), indent=2), encoding="utf-8")
        os.chmod(manifest, 0o600)
        for name in (*(file.name for file in self._spec.files), MANIFEST):
            _sync(self._partial / name)
        _sync(self._partial)
        if self._final.exists():
            self._to_trash()
        os.rename(self._partial, self._final)
        _sync(self._root)

    # --- removal -----------------------------------------------------------------------------------------

    async def withdraw(self) -> None:
        await asyncio.to_thread(self._to_trash)

    def _to_trash(self) -> None:
        if self._final.exists():
            trash = self._root / TRASH
            trash.mkdir(mode=0o700, exist_ok=True)
            os.rename(self._final, trash / str(new_id()))

    async def remove(self) -> None:
        await asyncio.to_thread(self._remove)

    def _remove(self) -> None:
        """Only this model's own directory; the volume and other models stay."""
        self._to_trash()
        if self._root.exists():
            shutil.rmtree(self._root)


def _size(path: Path) -> int:
    try:
        return path.lstat().st_size
    except FileNotFoundError:
        return 0


def _open_at(path: Path, offset: int) -> int:
    handle = os.open(path, _OPEN_FLAGS, 0o600)
    try:
        os.ftruncate(handle, offset)
        os.lseek(handle, offset, os.SEEK_SET)
    except OSError:
        os.close(handle)
        raise
    return handle


def _write_all(handle: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(handle, view) :]


def _discard(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _sync(path: Path) -> None:
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)
