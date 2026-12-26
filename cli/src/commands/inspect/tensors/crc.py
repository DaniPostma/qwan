"""CRC32C (Castagnoli) and CRC32 (IEEE) helpers.

CRC32C uses a table-driven reflected implementation with polynomial
``0x82F63B78``, initial value ``0xFFFFFFFF`` and final XOR ``0xFFFFFFFF``.
CRC32 delegates to ``zlib.crc32`` when available and otherwise uses the same
table-driven shape with polynomial ``0xEDB88320``.
"""

from __future__ import annotations

import zlib
from typing import Iterable, Union

BytesLike = Union[bytes, bytearray, memoryview]


def _build_table(poly: int) -> tuple:
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ poly
            else:
                crc >>= 1
        table.append(crc & 0xFFFFFFFF)
    return tuple(table)


_CRC32C_TABLE = _build_table(0x82F63B78)
_CRC32_TABLE = _build_table(0xEDB88320)


def crc32c(data: BytesLike) -> int:
    """Return the CRC32C of ``data`` as an unsigned 32-bit integer."""
    if isinstance(data, memoryview):
        view = data
        if view.format != "B" or view.ndim != 1:
            view = view.cast("B")
    else:
        view = memoryview(data)
    crc = 0xFFFFFFFF
    table = _CRC32C_TABLE
    for byte in view:
        crc = table[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def crc32(data: BytesLike) -> int:
    """Return the IEEE 802.3 CRC32 of ``data`` as an unsigned 32-bit int."""
    if isinstance(data, memoryview):
        view = data
        if view.format != "B" or view.ndim != 1:
            view = view.cast("B")
    else:
        view = memoryview(data)
    try:
        return zlib.crc32(view) & 0xFFFFFFFF
    except Exception:
        crc = 0xFFFFFFFF
        table = _CRC32_TABLE
        for byte in view:
            crc = table[(crc ^ byte) & 0xFF] ^ (crc >> 8)
        return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def crc_hex(value: int) -> str:
    return "0x%08X" % (value & 0xFFFFFFFF)


def crc_self_test() -> bool:
    """Return True when both checksums match the spec test vectors."""
    return crc32c(b"123456789") == 0xE3069283 and crc32(b"123456789") == 0xCBF43926
