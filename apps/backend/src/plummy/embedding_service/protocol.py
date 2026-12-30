"""Messages between the service and the model process: a JSON header and raw bytes (float32 vectors)."""

from __future__ import annotations

import json
import struct
from asyncio import IncompleteReadError, StreamReader
from typing import IO, Any, Final

_LENGTHS: Final = struct.Struct(">II")
MAX_HEADER_BYTES: Final = 64 * 1024 * 1024
MAX_PAYLOAD_BYTES: Final = 256 * 1024 * 1024

type Frame = tuple[dict[str, Any], bytes]


class ProtocolError(Exception):
    pass


def encode(header: dict[str, Any], payload: bytes = b"") -> bytes:
    head = json.dumps(header, ensure_ascii=False).encode()
    return _LENGTHS.pack(len(head), len(payload)) + head + payload


def _lengths(data: bytes) -> tuple[int, int]:
    head, payload = _LENGTHS.unpack(data)
    if head > MAX_HEADER_BYTES or payload > MAX_PAYLOAD_BYTES:
        raise ProtocolError("a frame is too large")
    return head, payload


def _header(data: bytes) -> dict[str, Any]:
    header = json.loads(data)
    if not isinstance(header, dict):
        raise ProtocolError("a header must be an object")
    return header


def read(stream: IO[bytes]) -> Frame | None:
    """``None``: the other side closed the stream."""
    start = stream.read(_LENGTHS.size)
    if len(start) < _LENGTHS.size:
        return None
    head, payload = _lengths(start)
    header, body = stream.read(head), stream.read(payload)
    if len(header) < head or len(body) < payload:
        return None
    return _header(header), body


async def read_async(stream: StreamReader) -> Frame | None:
    try:
        head, payload = _lengths(await stream.readexactly(_LENGTHS.size))
        return _header(await stream.readexactly(head)), await stream.readexactly(payload)
    except IncompleteReadError:
        return None
