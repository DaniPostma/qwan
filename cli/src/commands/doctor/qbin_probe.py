"""Read-only structural validation of qbin v2 files for the doctor command.

Validation mirrors the normative layout in ``docs/spec/qbin-v2.md``:
128-byte header, 64-byte directory entries, 64-byte footer, CRC32C checks.
By default header/directory/footer checksums are verified (fast even for
multi-hundred-MiB banks); ``deep=True`` additionally streams the full-file
CRC32C and every section payload checksum.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import mmap
import os
import struct
from typing import Any, Optional

from .crc import crc32c

HEADER_SIZE = 128
DIRECTORY_ENTRY_SIZE = 64
FOOTER_SIZE = 64
HEADER_MAGIC = b"QWBIN2\x00\x00"
FOOTER_MAGIC = b"QWFTR2\x00\x00"
END_MAGIC = b"QEND2\x00\x00\x00"
MAX_SECTIONS = 4096
KNOWN_SECTION_IDS = {
    1, 2,
    16, 17, 18, 19,
    32, 33,
    48, 49, 50, 51, 52,
    64, 65, 66, 67, 68, 69, 70,
    80, 82, 83, 84,
    96, 97, 98, 99, 100, 101, 102, 103,
}


@dataclass
class QbinProbeResult:
    path: str
    size: int = 0
    valid: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    version: Optional[str] = None
    section_count: int = 0
    flags: int = 0
    feature_bits: int = 0
    file_size_field: int = 0
    deep_checked: bool = False
    sections_checked: int = 0
    header_crc_ok: Optional[bool] = None
    directory_crc_ok: Optional[bool] = None
    footer_crc_ok: Optional[bool] = None
    file_crc_ok: Optional[bool] = None
    created_unix: Optional[int] = None
    unknown_required_sections: list[int] = field(default_factory=list)

    def add_error(self, message: str) -> None:
        self.valid = False
        if message not in self.errors:
            self.errors.append(message)

    def add_warning(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size": self.size,
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "version": self.version,
            "section_count": self.section_count,
            "flags": self.flags,
            "feature_bits": self.feature_bits,
            "file_size_field": self.file_size_field,
            "deep_checked": self.deep_checked,
            "sections_checked": self.sections_checked,
            "header_crc_ok": self.header_crc_ok,
            "directory_crc_ok": self.directory_crc_ok,
            "footer_crc_ok": self.footer_crc_ok,
            "file_crc_ok": self.file_crc_ok,
            "created_unix": self.created_unix,
            "unknown_required_sections": list(self.unknown_required_sections),
        }


def align64(value: int) -> int:
    return (value + 63) & ~63


def _u16(buf: Any, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def _u32(buf: Any, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def _u64(buf: Any, off: int) -> int:
    return struct.unpack_from("<Q", buf, off)[0]


def probe_qbin(path: str, deep: bool = False) -> QbinProbeResult:
    result = QbinProbeResult(path=path)
    try:
        st = os.stat(path)
    except OSError as exc:
        result.add_error(f"cannot stat file: {exc}")
        return result
    result.size = st.st_size
    if result.size < HEADER_SIZE + FOOTER_SIZE:
        result.add_error(
            f"file too small ({result.size} bytes; minimum {HEADER_SIZE + FOOTER_SIZE})"
        )
        return result

    try:
        with open(path, "rb") as handle:
            with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                _probe_mmap(mm, result, deep=deep)
    except (OSError, ValueError) as exc:
        result.add_error(f"cannot map/read file: {exc}")
    return result


def _probe_mmap(mm: mmap.mmap, result: QbinProbeResult, deep: bool) -> None:
    size = result.size
    header = mm[:HEADER_SIZE]
    if header[:8] != HEADER_MAGIC:
        magic = header[:8]
        if magic[:6] == b"QWBIN1" or magic[:4] == b"QWAN":
            result.add_error(f"legacy/invalid magic {magic!r}; expected qbin v2")
        else:
            result.add_error(f"bad header magic {magic!r}; expected {HEADER_MAGIC!r}")
        return

    version_major = _u16(header, 8)
    version_minor = _u16(header, 10)
    result.version = f"{version_major}.{version_minor}"
    if version_major != 2:
        result.add_error(f"unsupported version_major {version_major} (expected 2)")
    header_size_field = _u32(header, 12)
    if header_size_field != HEADER_SIZE:
        result.add_error(f"header_size {header_size_field} != {HEADER_SIZE}")
    section_count = _u32(header, 16)
    result.section_count = section_count
    if section_count > MAX_SECTIONS:
        result.add_error(f"section_count {section_count} exceeds {MAX_SECTIONS}")
    flags = _u32(header, 20)
    result.flags = flags
    if not (flags & 0x1):
        result.add_error("flags bit 0 (LE) is not set")
    if not (flags & 0x2):
        result.add_error("flags bit 1 (ZERO_COPY_CLEAN) is not set")
    if flags & ~0x1F:
        result.add_error(f"reserved flag bits set: 0x{flags & ~0x1F:x}")
    checksum_alg = _u32(header, 24)
    if checksum_alg != 1:
        result.add_error(f"checksum_alg {checksum_alg} != 1 (CRC32C)")
    stored_header_crc = _u32(header, 28)
    zeroed = bytearray(header)
    zeroed[28:32] = b"\x00\x00\x00\x00"
    computed_header_crc = crc32c(bytes(zeroed))
    result.header_crc_ok = stored_header_crc == computed_header_crc
    if not result.header_crc_ok:
        result.add_error(
            f"header_crc32c mismatch: stored 0x{stored_header_crc:08x}, "
            f"computed 0x{computed_header_crc:08x}"
        )

    directory_offset = _u64(header, 32)
    directory_size = _u64(header, 40)
    stored_directory_crc = _u32(header, 48)
    reserved0 = _u32(header, 52)
    if reserved0 != 0:
        result.add_error(f"reserved0 is nonzero: {reserved0}")
    file_size_field = _u64(header, 56)
    result.file_size_field = file_size_field
    if file_size_field != size:
        result.add_error(f"header file_size {file_size_field} != actual size {size}")
    footer_offset = _u64(header, 64)
    if footer_offset != file_size_field - FOOTER_SIZE:
        result.add_error(
            f"header footer_offset {footer_offset} != file_size - {FOOTER_SIZE}"
        )
    result.created_unix = _u64(header, 72)
    result.feature_bits = _u64(header, 80)
    if result.feature_bits & ~0xFF:
        result.add_error(f"reserved feature_bits set: 0x{result.feature_bits >> 8:x}")
    first_section_offset = _u64(header, 88)
    expected_directory_size = section_count * DIRECTORY_ENTRY_SIZE
    if directory_offset != HEADER_SIZE:
        result.add_error(f"directory_offset {directory_offset} != {HEADER_SIZE}")
    if directory_size != expected_directory_size:
        result.add_error(
            f"directory_size {directory_size} != section_count*{DIRECTORY_ENTRY_SIZE} "
            f"({expected_directory_size})"
        )
    expected_first = align64(HEADER_SIZE + expected_directory_size)
    if first_section_offset != expected_first:
        result.add_error(
            f"first_section_offset {first_section_offset} != align64({HEADER_SIZE}+"
            f"{expected_directory_size}) = {expected_first}"
        )
    if first_section_offset > size - FOOTER_SIZE:
        result.add_error("first_section_offset points past footer")
    for off in (96, 104, 112, 120):
        if _u64(header, off) != 0:
            result.add_error(f"reserved header field at offset {off} is nonzero")

    # Directory bounds and checksum.
    dir_end = directory_offset + directory_size
    if dir_end > size or dir_end > size - FOOTER_SIZE:
        result.add_error("section directory extends beyond file/footer")
        return
    directory = mm[directory_offset:dir_end]
    if len(directory) < expected_directory_size:
        result.add_error(
            f"section directory truncated: {len(directory)} bytes available, "
            f"need {expected_directory_size}"
        )
        return
    computed_directory_crc = crc32c(directory)
    result.directory_crc_ok = stored_directory_crc == computed_directory_crc
    if not result.directory_crc_ok:
        result.add_error(
            f"directory_crc32c mismatch: stored 0x{stored_directory_crc:08x}, "
            f"computed 0x{computed_directory_crc:08x}"
        )

    # Footer checks.
    footer_start = size - FOOTER_SIZE
    footer = mm[footer_start:size]
    if footer[:8] != FOOTER_MAGIC:
        result.add_error(f"bad footer magic {footer[:8]!r}; expected {FOOTER_MAGIC!r}")
    if _u32(footer, 8) != FOOTER_SIZE:
        result.add_error(f"footer_size {_u32(footer, 8)} != {FOOTER_SIZE}")
    if _u32(footer, 12) != 1:
        result.add_error(f"footer checksum_alg {_u32(footer, 12)} != 1")
    if _u64(footer, 16) != directory_offset:
        result.add_error("footer directory_offset does not match header")
    if _u64(footer, 24) != directory_size:
        result.add_error("footer directory_size does not match header")
    if _u32(footer, 32) != stored_directory_crc:
        result.add_error("footer directory_crc32c does not match header")
    stored_footer_crc = _u32(footer, 36)
    zeroed_footer = bytearray(footer)
    zeroed_footer[36:40] = b"\x00\x00\x00\x00"
    computed_footer_crc = crc32c(bytes(zeroed_footer))
    result.footer_crc_ok = stored_footer_crc == computed_footer_crc
    if not result.footer_crc_ok:
        result.add_error(
            f"footer_crc32c mismatch: stored 0x{stored_footer_crc:08x}, "
            f"computed 0x{computed_footer_crc:08x}"
        )
    if _u64(footer, 40) != file_size_field:
        result.add_error("footer file_size does not match header")
    stored_file_crc = _u32(footer, 48)
    if _u32(footer, 52) != 0:
        result.add_error("footer reserved field is nonzero")
    if footer[56:64] != END_MAGIC:
        result.add_error(f"bad end magic {footer[56:64]!r}; expected {END_MAGIC!r}")

    # Directory entries and section bounds.
    entries: list[tuple[int, int, int, int, int, int]] = []
    seen_ids: set[int] = set()
    last_end = first_section_offset
    for idx in range(section_count):
        base = idx * DIRECTORY_ENTRY_SIZE
        entry = directory[base:base + DIRECTORY_ENTRY_SIZE]
        sec_id = _u32(entry, 0)
        kind = _u16(entry, 4)
        sec_flags = _u16(entry, 6)
        offset = _u64(entry, 8)
        sec_size = _u64(entry, 16)
        _count = _u64(entry, 24)
        crc_c = _u32(entry, 32)
        crc_ieee = _u32(entry, 36)
        alignment = _u32(entry, 40)
        payload_version = _u32(entry, 44)
        res0 = _u64(entry, 48)
        res1 = _u64(entry, 56)

        label = f"section[{idx}] id={sec_id}"
        if sec_id in seen_ids:
            result.add_error(f"duplicate section id {sec_id}")
        seen_ids.add(sec_id)
        if kind < 1 or kind > 8:
            result.add_error(f"{label}: invalid kind {kind}")
        if sec_flags & ~0x3:
            result.add_error(f"{label}: reserved flags set 0x{sec_flags:x}")
        if alignment < 64 or (alignment & (alignment - 1)) != 0:
            result.add_error(f"{label}: alignment {alignment} not power-of-two >= 64")
            align_field = 64
        else:
            align_field = alignment
        if offset % align_field != 0:
            result.add_error(f"{label}: offset {offset} not aligned to {align_field}")
        if offset < first_section_offset:
            result.add_error(f"{label}: offset {offset} overlaps header/directory")
        if offset + sec_size > footer_start:
            result.add_error(f"{label}: payload [{offset},{offset + sec_size}) exceeds footer")
        if offset < last_end:
            result.add_error(f"{label}: payload overlaps previous section")
        last_end = max(last_end, offset + sec_size)
        if payload_version > 1:
            result.add_error(f"{label}: unsupported payload_version {payload_version}")
        if res0 or res1:
            result.add_error(f"{label}: reserved fields nonzero")
        if sec_flags & 0x4:
            result.add_error(f"{label}: COMPRESSED flag set (reserved in v2.0)")
        if sec_id not in KNOWN_SECTION_IDS and (sec_flags & 0x1):
            result.unknown_required_sections.append(sec_id)
            result.add_error(f"{label}: unknown required section id {sec_id}")
        entries.append((sec_id, offset, sec_size, alignment, crc_c, crc_ieee))

    # Gaps between directory end and first section / sections must be zero-filled.
    if first_section_offset > dir_end:
        if any(mm[dir_end:first_section_offset]):
            result.add_warning("nonzero padding between directory and first section")

    # Deep verification (optional, potentially slow for large banks).
    if deep:
        result.deep_checked = True
        from .crc import crc32c_file

        computed_file_crc = crc32c_file(path, limit=footer_start, chunk_size=4 * 1024 * 1024)
        result.file_crc_ok = stored_file_crc == computed_file_crc
        if not result.file_crc_ok:
            result.add_error(
                f"file_crc32c mismatch: stored 0x{stored_file_crc:08x}, "
                f"computed 0x{computed_file_crc:08x}"
            )
        for sec_id, offset, sec_size, _align, crc_c, crc_ieee in entries:
            if sec_size == 0:
                result.sections_checked += 1
                continue
            view = memoryview(mm)[offset:offset + sec_size]
            computed = crc32c(view)
            view.release()
            result.sections_checked += 1
            if computed != crc_c:
                result.add_error(
                    f"section id={sec_id} crc32c mismatch: stored 0x{crc_c:08x}, "
                    f"computed 0x{computed:08x}"
                )
        if result.sections_checked != len(entries):
            result.add_warning(
                f"checked {result.sections_checked} of {len(entries)} sections"
            )
    else:
        result.sections_checked = 0

    # Enforce footer_offset consistency with trailing section layout.
    if footer_offset < last_end:
        result.add_error("footer_offset overlaps last section payload")
    if footer_offset < first_section_offset:
        result.add_error("footer_offset precedes first section")
