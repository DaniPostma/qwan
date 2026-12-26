"""Compression codecs and streaming checksum helpers for QWPACK bundles.

Only Python standard-library codecs are used so the pack/unpack feature has no
runtime dependency beyond Python itself:

* ``store``   - no compression
* ``deflate`` - zlib stream (RFC 1950 wrapper)
* ``lzma``    - XZ stream (``lzma.FORMAT_XZ``)
"""

from __future__ import annotations

import hashlib
import lzma
import mimetypes
import os
import zlib
from dataclasses import dataclass
from typing import BinaryIO, Iterator

from .errors import BundleFormatError, UsageError

CHUNK_SIZE = 1024 * 1024

COMPRESSION_STORE = "store"
COMPRESSION_DEFLATE = "deflate"
COMPRESSION_LZMA = "lzma"
COMPRESSION_AUTO = "auto"

SUPPORTED_COMPRESSIONS = (
    COMPRESSION_STORE,
    COMPRESSION_DEFLATE,
    COMPRESSION_LZMA,
)

# Extensions that are already compressed; "auto" stores them verbatim to
# avoid wasting CPU for negligible savings.
_ALREADY_COMPRESSED = frozenset(
    {
        ".7z",
        ".br",
        ".bz2",
        ".flac",
        ".gif",
        ".gz",
        ".jpeg",
        ".jpg",
        ".lz4",
        ".lzma",
        ".mp3",
        ".mp4",
        ".ogg",
        ".png",
        ".webp",
        ".webm",
        ".xz",
        ".zip",
        ".zst",
    }
)


def iter_file_chunks(handle: BinaryIO, size: int = CHUNK_SIZE) -> Iterator[bytes]:
    """Yield chunks from a binary stream until EOF."""
    while True:
        chunk = handle.read(size)
        if not chunk:
            break
        yield chunk


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def iter_reader_range(
    handle: BinaryIO, offset: int, length: int, size: int = CHUNK_SIZE
) -> Iterator[bytes]:
    """Yield exactly ``length`` bytes starting at ``offset`` from ``handle``."""
    handle.seek(offset)
    remaining = length
    while remaining > 0:
        chunk = handle.read(min(size, remaining))
        if not chunk:
            raise BundleFormatError(
                "Unexpected end of file while reading payload range",
                details={"offset": offset, "length": length, "remaining": remaining},
            )
        remaining -= len(chunk)
        yield chunk


def resolve_compression(choice: str, path: str, size: int) -> str:
    """Resolve ``auto``/named compression choices to a concrete codec."""
    normalized = (choice or COMPRESSION_AUTO).strip().lower()
    if normalized in (COMPRESSION_DEFLATE, "zlib"):
        return COMPRESSION_DEFLATE
    if normalized in (COMPRESSION_LZMA, "xz"):
        return COMPRESSION_LZMA
    if normalized in (COMPRESSION_STORE, "none", "off", "0"):
        return COMPRESSION_STORE
    if normalized != COMPRESSION_AUTO:
        raise UsageError(
            f"Unsupported compression: {choice!r}",
            details={"supported": [COMPRESSION_AUTO, *SUPPORTED_COMPRESSIONS]},
        )
    if size < 64:
        return COMPRESSION_STORE
    extension = os.path.splitext(path)[1].lower()
    if extension in _ALREADY_COMPRESSED:
        return COMPRESSION_STORE
    return COMPRESSION_DEFLATE


def validate_level(compression: str, level: int | None) -> int | None:
    if level is None:
        return None
    if not isinstance(level, int) or isinstance(level, bool) or not 0 <= level <= 9:
        raise UsageError(
            "Compression level must be an integer between 0 and 9",
            details={"level": level},
        )
    if compression == COMPRESSION_STORE:
        return None
    return level


@dataclass
class _CompressorAdapter:
    compression: str
    level: int | None

    def __post_init__(self) -> None:
        if self.compression == COMPRESSION_DEFLATE:
            zlevel = 6 if self.level is None else self.level
            self._impl = zlib.compressobj(zlevel, zlib.DEFLATED, zlib.MAX_WBITS)
        elif self.compression == COMPRESSION_LZMA:
            preset = 6 if self.level is None else self.level
            self._impl = lzma.LZMACompressor(format=lzma.FORMAT_XZ, preset=preset)
        elif self.compression == COMPRESSION_STORE:
            self._impl = None
        else:  # pragma: no cover - guarded by resolve/validate callers
            raise UsageError(f"Unsupported compression: {self.compression!r}")

    def compress(self, data: bytes) -> bytes:
        if self._impl is None:
            return data
        out = self._impl.compress(data)
        return out or b""

    def flush(self) -> bytes:
        if self._impl is None:
            return b""
        return self._impl.flush() or b""


class StreamCompressor:
    """Incrementally compresses bytes and tracks container/blob checksums."""

    def __init__(self, compression: str, level: int | None = None) -> None:
        if compression not in SUPPORTED_COMPRESSIONS:
            raise UsageError(
                f"Unsupported compression: {compression!r}",
                details={"supported": list(SUPPORTED_COMPRESSIONS)},
            )
        self.compression = compression
        self.level = validate_level(compression, level)
        self._adapter = _CompressorAdapter(compression, self.level)
        self._out = None
        self.blob_crc32 = 0
        self.blob_size = 0

    def open(self, target: BinaryIO) -> "StreamCompressor":
        self._out = target
        return self

    def _emit(self, data: bytes) -> None:
        if not data:
            return
        if self._out is None:
            raise RuntimeError("StreamCompressor used before open()")
        self._out.write(data)
        self.blob_crc32 = zlib.crc32(data, self.blob_crc32) & 0xFFFFFFFF
        self.blob_size += len(data)

    def write(self, data: bytes) -> None:
        self._emit(self._adapter.compress(data))

    def finish(self) -> tuple[int, int]:
        self._emit(self._adapter.flush())
        return self.blob_size, self.blob_crc32


class StreamDecompressor:
    """Incrementally decompresses a single entry payload with strict EOF checks."""

    def __init__(self, compression: str) -> None:
        if compression not in SUPPORTED_COMPRESSIONS:
            raise BundleFormatError(
                f"Unsupported compression in manifest: {compression!r}",
                details={"compression": compression},
            )
        self.compression = compression
        if compression == COMPRESSION_DEFLATE:
            self._impl = zlib.decompressobj(zlib.MAX_WBITS)
        elif compression == COMPRESSION_LZMA:
            self._impl = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
        else:
            self._impl = None
        self._finished = False

    def decompress(self, data: bytes) -> bytes:
        if self._finished:
            if data:
                raise BundleFormatError(
                    "Trailing compressed bytes after end of stream"
                )
            return b""
        if self._impl is None:
            return data
        try:
            out = self._impl.decompress(data)
        except (zlib.error, lzma.LZMAError) as exc:
            raise BundleFormatError(
                f"Compressed payload could not be decoded: {exc}"
            ) from exc
        self._check_end()
        return out

    def _check_end(self) -> None:
        if self._impl is None:
            return
        if self._impl.eof:
            self._finished = True
            trailing = getattr(self._impl, "unused_data", b"")
            if trailing:
                raise BundleFormatError(
                    "Trailing bytes found after compressed stream"
                )

    def finish(self) -> None:
        if self._impl is not None and not self._finished:
            raise BundleFormatError("Compressed stream ended unexpectedly")
        self._finished = True


def compress_bytes(data: bytes, compression: str, level: int | None = None) -> bytes:
    """Convenience helper used for tests and small payloads."""
    resolved = resolve_compression(compression, "", len(data))
    import io

    buffer = io.BytesIO()
    compressor = StreamCompressor(resolved, level).open(buffer)
    compressor.write(data)
    compressor.finish()
    return buffer.getvalue()


def decompress_bytes(data: bytes, compression: str) -> bytes:
    decompressor = StreamDecompressor(compression)
    out = decompressor.decompress(data)
    decompressor.finish()
    return out


def guess_mime(path: str) -> str:
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"
