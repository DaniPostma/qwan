"""Pure-Python CRC32C (Castagnoli) used for qbin v2 integrity checks."""

from __future__ import annotations

import zlib
from typing import Iterable, Optional

CRC32C_POLY = 0x82F63B78


def _make_table() -> list[int]:
    table: list[int] = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc >> 1) ^ (CRC32C_POLY & -(crc & 1))
        table.append(crc & 0xFFFFFFFF)
    return table


_TABLE = _make_table()


def crc32c_update(crc: int, data: bytes | bytearray | memoryview) -> int:
    table = _TABLE
    value = crc & 0xFFFFFFFF
    for byte in data:
        value = (value >> 8) ^ table[(value ^ byte) & 0xFF]
    return value


def crc32c(data: bytes | bytearray | memoryview) -> int:
    return (crc32c_update(0xFFFFFFFF, data) ^ 0xFFFFFFFF) & 0xFFFFFFFF


def crc32c_signed(data: bytes | bytearray | memoryview) -> int:
    """CRC32C with initial/final XOR, matching the qbin spec test vectors."""

    return crc32c(data)


def crc32(data: bytes | bytearray | memoryview) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def crc32c_stream(chunks: Iterable[bytes]) -> int:
    crc = 0xFFFFFFFF
    for chunk in chunks:
        crc = crc32c_update(crc, chunk)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def crc32c_file(path: str, limit: Optional[int] = None, chunk_size: int = 1024 * 1024) -> int:
    crc = 0xFFFFFFFF
    remaining = limit
    with open(path, "rb") as handle:
        while True:
            size = chunk_size if remaining is None else min(chunk_size, remaining)
            if size <= 0:
                break
            chunk = handle.read(size)
            if not chunk:
                break
            crc = crc32c_update(crc, chunk)
            if remaining is not None:
                remaining -= len(chunk)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def self_test() -> bool:
    return crc32c(b"123456789") == 0xE3069283
