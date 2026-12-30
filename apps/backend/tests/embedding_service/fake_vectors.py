"""Deterministic unit vectors for texts."""

from __future__ import annotations

import hashlib
import math
import struct


def vector(text: str, dimensions: int) -> list[float]:
    data = hashlib.shake_256(text.encode()).digest(dimensions)
    values = [byte - 127.5 for byte in data]
    norm = math.sqrt(sum(value * value for value in values))
    return [value / norm for value in values]


def vector_bytes(text: str, dimensions: int) -> bytes:
    return struct.pack(f"<{dimensions}f", *vector(text, dimensions))
