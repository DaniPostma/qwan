"""qbin v2 tensor-focused parser and validator.

Implements the on-disk layout of ``docs/spec/qbin-v2.md`` using explicit
little-endian ``struct`` formats:

* 128-byte header, 64-byte directory entries, 64-byte footer
* CRC32C/CRC32 verification at header, directory, footer, file, section, and
  tensor-payload levels
* string pool (section 2), metadata (section 1), tensor directory (section
  32), and tensor data (section 33)

All offsets, lengths, products, alignments, and record counts are validated
before any payload slice is exposed.  Failures raise :class:`QbinError` with a
stable machine code and the offending section/offset where known.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .crc import crc32, crc32c
from .dtype import (
    DTYPE_I4,
    DTYPE_I8,
    DTYPE_INFO,
    MAX_ELEMENTS,
    MAX_RANK,
    coords_from_linear,
    dequantize_samples,
    dtype_info,
    dtype_name,
    element_raw_bits,
    expected_data_size,
    flag_labels,
    layout_name,
    quant_param_index,
    quant_scheme_name,
    validate_scale_bits,
)
from .errors import QbinError

# ---------------------------------------------------------------------------
# Format constants
# ---------------------------------------------------------------------------

HEADER_SIZE = 128
FOOTER_SIZE = 64
SECTION_ENTRY_SIZE = 64
DIRECTORY_OFFSET = 128
MAX_SECTION_COUNT = 4096
MAX_SECTION_SIZE = (1 << 46) - 1
MIN_ALIGNMENT = 64
MAX_ALIGNMENT = 1 << 20
MAX_STRINGS = (1 << 24) - 1
MAX_STRING_LENGTH = (1 << 24) - 1
MAX_TENSORS = 1 << 24
MAX_META_RECORDS = 1 << 20
MAX_FILE_SIZE = (1 << 48) - 1

HEADER_MAGIC = b"QWBIN2\x00\x00"
FOOTER_MAGIC = b"QWFTR2\x00\x00"
FOOTER_END_MAGIC = b"QEND2\x00\x00\x00"
LEGACY_MAGICS = (b"QWANBIN\x00", b"QWANB11\x00")
STRING_MAGIC = b"QSTR"
TENSOR_DIR_MAGIC = b"QTEN"

HEADER_FLAG_LE = 1 << 0
HEADER_FLAG_ZERO_COPY = 1 << 1
HEADER_FLAG_KNOWN_MASK = 0xF
HEADER_FLAG_REQUIRED_MASK = HEADER_FLAG_LE | HEADER_FLAG_ZERO_COPY

SECTION_FLAG_REQUIRED = 1 << 0
SECTION_FLAG_BLOB = 1 << 1
SECTION_FLAG_KNOWN_MASK = 0x3

HEADER_STRUCT = struct.Struct(
    "<8sHHIIIIIQQII" + "Q" * 9
)
FOOTER_STRUCT = struct.Struct("<8sIIQQIIQII8s")
SECTION_ENTRY_STRUCT = struct.Struct("<IHHQQQIIIIQQ")
STRING_HEADER_STRUCT = struct.Struct("<4sHHIIQQQ")
STRING_ENTRY_STRUCT = struct.Struct("<QII")
META_RECORD_STRUCT = struct.Struct("<IBBHQIIII")
TENSOR_DIR_STRUCT = struct.Struct("<4sHHIIQQ")
# name_str, dtype, layout, rank, scheme, axis, flags, group_size, reserved0,
# dims[8], data_offset, data_size, scales_offset, zero_points_offset,
# scale_count, zero_point_count, data_crc32c, reserved1
TENSOR_DESC_STRUCT = struct.Struct("<IHHBBBBB3s" + "Q" * 12 + "I" * 4)
assert HEADER_STRUCT.size == HEADER_SIZE
assert FOOTER_STRUCT.size == FOOTER_SIZE
assert SECTION_ENTRY_STRUCT.size == SECTION_ENTRY_SIZE
assert STRING_HEADER_STRUCT.size == 40
assert STRING_ENTRY_STRUCT.size == 16
assert META_RECORD_STRUCT.size == 32
assert TENSOR_DIR_STRUCT.size == 32
assert TENSOR_DESC_STRUCT.size == 128

# Known section IDs -> (kind, name). Authority: qbin-v2.md section 7.
KNOWN_SECTIONS: Dict[int, Tuple[int, str]] = {
    1: (1, "Meta"),
    2: (2, "Strings"),
    16: (3, "TokenizerConfig"),
    17: (3, "TokenizerVocab"),
    18: (3, "TokenizerMerges"),
    19: (3, "TokenizerScores"),
    32: (4, "TensorDirectory"),
    33: (4, "TensorData"),
    48: (5, "GraphMeta"),
    49: (5, "GraphNodes"),
    50: (5, "GraphEdges"),
    51: (5, "GraphAttrs"),
    52: (5, "GraphAttrData"),
    64: (6, "IndexConfig"),
    65: (6, "IndexDocs"),
    66: (6, "IndexDocContent"),
    67: (6, "IndexTerms"),
    68: (6, "IndexPostings"),
    69: (6, "IndexSkip"),
    70: (6, "IndexDocMap"),
    80: (7, "PatternTable"),
    82: (7, "Aliases"),
    83: (7, "Pins"),
    84: (7, "Cues"),
    96: (8, "Symbols"),
    97: (8, "SymbolEdgeOff"),
    98: (8, "SymbolEdges"),
    99: (8, "Rules"),
    100: (8, "RuleConds"),
    101: (8, "EvidenceLinks"),
    102: (8, "TypeSchema"),
    103: (8, "IntentSeeds"),
}

SECTION_KIND_NAMES = {
    1: "Metadata",
    2: "Strings",
    3: "Tokenizer",
    4: "Tensors",
    5: "Graph",
    6: "Index",
    7: "Pattern tables",
    8: "Reasoning / symbols",
}

FEATURE_GROUPS: Tuple[Tuple[int, str], ...] = (
    (0, "Meta"),
    (1, "Strings"),
    (2, "Tokenizer"),
    (3, "Tensors"),
    (4, "Graph"),
    (5, "Index"),
    (6, "Pattern tables"),
    (7, "Reasoning / symbols"),
)


def align64(value: int) -> int:
    return (value + 63) & ~63


def align8(value: int) -> int:
    return (value + 7) & ~7


def is_power_of_two(value: int) -> bool:
    return value > 0 and (value & (value - 1)) == 0


def _check_bounds(offset: int, length: int, total: int, code: str,
                  what: str, section_id: Optional[int] = None,
                  abs_offset: Optional[int] = None) -> None:
    if offset < 0 or length < 0:
        raise QbinError(code, "%s has negative offset/length" % what,
                        section_id=section_id, offset=abs_offset)
    if offset > total or length > total - offset:
        raise QbinError(
            code,
            "%s [%d, %d) exceeds limit %d" % (what, offset, offset + length, total),
            section_id=section_id,
            offset=abs_offset,
        )


def _first_nonzero(raw: bytes, start: int, end: int) -> Optional[int]:
    if end <= start:
        return None
    mv = memoryview(raw)
    pos = start
    chunk_size = 1 << 20
    while pos < end:
        stop = min(end, pos + chunk_size)
        chunk = mv[pos:stop]
        if chunk.tobytes().count(0) != len(chunk):
            for index in range(pos, stop):
                if raw[index] != 0:
                    return index
        pos = stop
    return None


def _legacy_error(magic: bytes) -> QbinError:
    label = "v1" if magic == LEGACY_MAGICS[0] else "v1.1"
    return QbinError(
        "unsupported_version",
        "legacy qbin %s file detected; this reader supports qbin v2 only. "
        "Follow the migration procedure in docs/spec/migration-v1-to-v2.md "
        "to rebuild the bank as qbin v2." % label,
    )


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class Header:
    version_major: int
    version_minor: int
    header_size: int
    section_count: int
    flags: int
    checksum_alg: int
    header_crc32c: int
    directory_offset: int
    directory_size: int
    directory_crc32c: int
    file_size: int
    footer_offset: int
    created_unix: int
    feature_bits: int
    first_section_offset: int

    @property
    def flag_labels(self) -> List[str]:
        labels = []
        if self.flags & 1:
            labels.append("LE")
        if self.flags & 2:
            labels.append("ZERO_COPY_CLEAN")
        if self.flags & 4:
            labels.append("STRICT_CHECKSUMS")
        if self.flags & 8:
            labels.append("DETERMINISTIC_BUILD")
        return labels

    @property
    def feature_labels(self) -> List[str]:
        return [name for bit, name in FEATURE_GROUPS if self.feature_bits & (1 << bit)]


@dataclass
class Footer:
    footer_size: int
    checksum_alg: int
    directory_offset: int
    directory_size: int
    directory_crc32c: int
    footer_crc32c: int
    file_size: int
    file_crc32c: int
    reserved: int


@dataclass
class SectionEntry:
    index: int
    id: int
    kind: int
    flags: int
    offset: int
    size: int
    count: int
    crc32c: int
    crc32: int
    alignment: int
    payload_version: int
    directory_offset: int = 0
    crc_checked: bool = False

    @property
    def name(self) -> str:
        known = KNOWN_SECTIONS.get(self.id)
        if known:
            return known[1]
        if 256 <= self.id <= 65535:
            return "Experimental(%d)" % self.id
        return "Unknown(%d)" % self.id

    @property
    def kind_name(self) -> str:
        return SECTION_KIND_NAMES.get(self.kind, "kind_%d" % self.kind)

    @property
    def known(self) -> bool:
        return self.id in KNOWN_SECTIONS

    @property
    def required(self) -> bool:
        return bool(self.flags & SECTION_FLAG_REQUIRED)

    @property
    def is_blob(self) -> bool:
        return bool(self.flags & SECTION_FLAG_BLOB)


@dataclass
class StringPool:
    count: int
    data_offset: int
    data_size: int
    entries: List[Tuple[int, int, int]] = field(default_factory=list)
    raw_strings: List[bytes] = field(default_factory=list)
    data_absolute_offset: int = 0

    def _check_id(self, string_id: int) -> None:
        if string_id < 0 or string_id >= len(self.raw_strings):
            raise QbinError(
                "bad_string_id",
                "string ID %d is outside pool count %d" % (string_id, len(self.raw_strings)),
                section_id=2,
            )

    def raw(self, string_id: int) -> bytes:
        self._check_id(string_id)
        return self.raw_strings[string_id]

    def text(self, string_id: int) -> str:
        return self.raw(string_id).decode("utf-8", errors="replace")

    def __len__(self) -> int:
        return len(self.raw_strings)


@dataclass
class MetaValue:
    key: str
    value_type: int
    value: object
    type_name: str
    key_raw: bytes = b""


@dataclass
class TensorDescriptor:
    index: int
    name_str: int
    name: str
    name_raw: bytes
    dtype: int
    layout: int
    rank: int
    quant_scheme: int
    quant_axis: int
    flags: int
    quant_group_size: int
    dims: Tuple[int, ...]
    data_offset: int
    data_size: int
    scales_offset: int
    zero_points_offset: int
    scale_count: int
    zero_point_count: int
    data_crc32c: int
    descriptor_file_offset: int = 0

    @property
    def shape(self) -> Tuple[int, ...]:
        return self.dims

    @property
    def numel(self) -> int:
        total = 1
        for dim in self.dims:
            total *= dim
        return total

    @property
    def dtype_name(self) -> str:
        return dtype_name(self.dtype)

    @property
    def layout_name(self) -> str:
        return layout_name(self.layout)

    @property
    def quant_name(self) -> str:
        return quant_scheme_name(self.quant_scheme)

    @property
    def is_quantized(self) -> bool:
        return self.quant_scheme != 0

    @property
    def flag_labels(self) -> List[str]:
        return flag_labels(self.flags)

    @property
    def shape_text(self) -> str:
        return "[" + ", ".join(str(d) for d in self.dims) + "]"

    @property
    def bytes_per_element_label(self) -> str:
        info = dtype_info(self.dtype)
        if info.code == DTYPE_I4:
            return "4 bits (2 per byte)"
        return "%d bits" % info.bits

    @property
    def quant_description(self) -> str:
        if self.quant_scheme == 0:
            return "none"
        if self.quant_scheme == 1:
            return "per-tensor (1 scale, 1 zero point)"
        if self.quant_scheme == 2:
            return "per-channel axis=%d (%d scale%s)" % (
                self.quant_axis, self.scale_count,
                "" if self.scale_count == 1 else "s",
            )
        return "per-group axis=%d group_size=%d (%d scale%s)" % (
            self.quant_axis, self.quant_group_size, self.scale_count,
            "" if self.scale_count == 1 else "s",
        )


@dataclass
class TensorView:
    descriptor: TensorDescriptor
    data: memoryview
    scales: List[float]
    zero_points: List[int]
    scales_raw: bytes = b""
    zero_points_raw: bytes = b""
    data_file_offset: int = 0
    scales_file_offset: int = 0
    zero_points_file_offset: int = 0

    @property
    def name(self) -> str:
        return self.descriptor.name

    def samples(self, start: int = 0, count: Optional[int] = None) -> list:
        if count is None:
            count = self.descriptor.numel - start
        return dequantize_samples(
            self.descriptor, self.data, self.scales, self.zero_points, start, count
        )

    def raw_bits(self, index: int) -> Tuple[str, str]:
        return element_raw_bits(self.descriptor.dtype, self.data, index)

    def raw_bytes(self, start: int = 0, count: Optional[int] = None) -> bytes:
        if count is None:
            count = len(self.data) - start
        if start < 0 or count < 0 or start + count > len(self.data):
            raise QbinError(
                "bad_tensor",
                "raw byte range [%d, %d) exceeds payload size %d"
                % (start, start + count, len(self.data)),
                section_id=33,
            )
        return bytes(self.data[start:start + count])


@dataclass
class QbinFile:
    raw: bytes
    header: Header
    footer: Footer
    sections: List[SectionEntry]
    section_by_id: Dict[int, SectionEntry]
    source: str = "<memory>"
    strings: Optional[StringPool] = None
    meta: List[MetaValue] = field(default_factory=list)
    tensors: List[TensorView] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    checksums_verified: bool = False

    # -- Constructors -------------------------------------------------------

    @classmethod
    def from_bytes(cls, data: Union[bytes, bytearray, memoryview],
                   source: str = "<memory>", verify_crc: bool = True,
                   verify_gaps: bool = True) -> "QbinFile":
        """Parse and validate a qbin v2 file from a bytes-like object."""
        return parse_qbin_bytes(
            data, source=source, verify_crc=verify_crc, verify_gaps=verify_gaps
        )

    @classmethod
    def from_file(cls, path: Union[str, os.PathLike],
                  verify_crc: bool = True,
                  verify_gaps: bool = True) -> "QbinFile":
        """Read and validate a qbin v2 file from disk."""
        return parse_qbin_file(path, verify_crc=verify_crc, verify_gaps=verify_gaps)

    # -- Accessors ---------------------------------------------------------

    def section(self, section_id: int) -> Optional[SectionEntry]:
        return self.section_by_id.get(section_id)

    def section_payload(self, section_id: int) -> memoryview:
        entry = self.section_by_id.get(section_id)
        if entry is None:
            raise QbinError(
                "bad_section_bounds",
                "section %d is not present" % section_id,
                section_id=section_id,
            )
        return memoryview(self.raw)[entry.offset:entry.offset + entry.size]

    def meta_dict(self) -> Dict[str, object]:
        return {item.key: item.value for item in self.meta}

    def tensor_names(self) -> List[str]:
        return [view.name for view in self.tensors]

    def tensor_by_name(self, name: str) -> Optional[TensorView]:
        for view in self.tensors:
            if view.name == name:
                return view
        return None

    def tensor_by_index(self, index: int) -> TensorView:
        if index < 0 or index >= len(self.tensors):
            raise QbinError(
                "bad_tensor",
                "tensor index %d is outside tensor count %d" % (index, len(self.tensors)),
                section_id=32,
            )
        return self.tensors[index]

    def resolve_tensor(self, selector: Union[str, int]) -> TensorView:
        if isinstance(selector, int):
            return self.tensor_by_index(selector)
        text = str(selector)
        by_name = self.tensor_by_name(text)
        if by_name is not None:
            return by_name
        if text.isdigit():
            return self.tensor_by_index(int(text))
        raise QbinError("bad_argument", "tensor %r was not found" % (selector,))

    def search_tensors(self, query: str = "", dtype: Optional[str] = None,
                       quant: Optional[str] = None,
                       min_rank: Optional[int] = None,
                       max_rank: Optional[int] = None) -> List[TensorView]:
        needle = query.strip().lower()
        dtype_filter = None
        if dtype:
            from .dtype import parse_dtype

            dtype_filter = parse_dtype(dtype)
        quant_filter = quant.strip().lower() if quant else None
        result = []
        for view in self.tensors:
            desc = view.descriptor
            if needle and needle not in desc.name.lower():
                continue
            if dtype_filter is not None and desc.dtype != dtype_filter:
                continue
            if quant_filter is not None:
                qname = desc.quant_name.lower()
                if quant_filter not in qname and quant_filter != str(desc.quant_scheme):
                    continue
            if min_rank is not None and desc.rank < min_rank:
                continue
            if max_rank is not None and desc.rank > max_rank:
                continue
            result.append(view)
        return result

    def summary(self) -> dict:
        dtype_counts: Dict[str, int] = {}
        quantized = 0
        total_elements = 0
        total_payload_bytes = 0
        for view in self.tensors:
            desc = view.descriptor
            dtype_counts[desc.dtype_name] = dtype_counts.get(desc.dtype_name, 0) + 1
            if desc.is_quantized:
                quantized += 1
            total_elements += desc.numel
            total_payload_bytes += desc.data_size
        return {
            "source": self.source,
            "version": "%d.%d" % (self.header.version_major, self.header.version_minor),
            "file_size": self.header.file_size,
            "section_count": len(self.sections),
            "tensor_count": len(self.tensors),
            "dtype_counts": dtype_counts,
            "quantized_tensors": quantized,
            "total_elements": total_elements,
            "tensor_payload_bytes": total_payload_bytes,
            "string_count": len(self.strings) if self.strings else 0,
            "meta_count": len(self.meta),
            "checksums_verified": self.checksums_verified,
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def parse_qbin_bytes(data: Union[bytes, bytearray, memoryview],
                     source: str = "<memory>",
                     verify_crc: bool = True,
                     verify_gaps: bool = True,
                     allow_future_minor: bool = False) -> QbinFile:
    raw = bytes(data)
    size = len(raw)
    if size < 8:
        raise QbinError("truncated", "file is shorter than the 8-byte magic")
    magic = raw[:8]
    if magic in LEGACY_MAGICS:
        raise _legacy_error(magic)
    if magic != HEADER_MAGIC:
        raise QbinError(
            "bad_magic",
            "bad header magic %r; expected %r" % (magic, HEADER_MAGIC),
            offset=0,
        )
    if size < HEADER_SIZE + FOOTER_SIZE:
        raise QbinError(
            "truncated",
            "file size %d is smaller than the minimum %d bytes"
            % (size, HEADER_SIZE + FOOTER_SIZE),
            offset=0,
        )

    (
        _magic,
        version_major,
        version_minor,
        header_size,
        section_count,
        flags,
        checksum_alg,
        header_crc32c,
        directory_offset,
        directory_size,
        directory_crc32c,
        reserved0,
        file_size,
        footer_offset,
        created_unix,
        feature_bits,
        first_section_offset,
        reserved1,
        reserved2,
        reserved3,
        reserved4,
    ) = HEADER_STRUCT.unpack_from(raw, 0)

    if version_major != 2 or (version_minor != 0 and not allow_future_minor):
        raise QbinError(
            "unsupported_version",
            "unsupported qbin version %d.%d; this reader implements 2.0"
            % (version_major, version_minor),
            offset=8,
        )
    if header_size != HEADER_SIZE:
        raise QbinError(
            "bad_record_size",
            "header_size must be %d, got %d" % (HEADER_SIZE, header_size),
            offset=12,
        )
    if section_count > MAX_SECTION_COUNT:
        raise QbinError(
            "limit_exceeded",
            "section_count %d exceeds limit %d" % (section_count, MAX_SECTION_COUNT),
            offset=16,
        )
    if flags & ~HEADER_FLAG_KNOWN_MASK:
        raise QbinError(
            "unsupported_feature",
            "unknown header flag bits 0x%X" % (flags & ~HEADER_FLAG_KNOWN_MASK),
            offset=20,
        )
    if (flags & HEADER_FLAG_REQUIRED_MASK) != HEADER_FLAG_REQUIRED_MASK:
        raise QbinError(
            "unsupported_feature",
            "header flags must set LE and ZERO_COPY_CLEAN (got 0x%X)" % flags,
            offset=20,
        )
    if checksum_alg != 1:
        raise QbinError(
            "unsupported_feature",
            "checksum_alg must be 1 (CRC32C), got %d" % checksum_alg,
            offset=24,
        )
    if verify_crc:
        header_zeroed = bytearray(raw[:HEADER_SIZE])
        header_zeroed[28:32] = b"\x00\x00\x00\x00"
        actual_header_crc = crc32c(header_zeroed)
        if actual_header_crc != header_crc32c:
            raise QbinError(
                "bad_header_crc",
                "header CRC32C mismatch (stored 0x%08X, computed 0x%08X)"
                % (header_crc32c, actual_header_crc),
                offset=28,
            )
    if directory_offset != DIRECTORY_OFFSET:
        raise QbinError(
            "bad_section_bounds",
            "directory_offset must be %d, got %d" % (DIRECTORY_OFFSET, directory_offset),
            offset=32,
        )
    if directory_size != section_count * SECTION_ENTRY_SIZE:
        raise QbinError(
            "bad_section_bounds",
            "directory_size must be section_count*64 (%d), got %d"
            % (section_count * SECTION_ENTRY_SIZE, directory_size),
            offset=40,
        )
    if reserved0 != 0 or reserved1 != 0 or reserved2 != 0 or reserved3 != 0 or reserved4 != 0:
        raise QbinError(
            "bad_record_size",
            "header reserved fields must be zero",
            offset=52,
        )
    if feature_bits & ~0xFF:
        raise QbinError(
            "unsupported_feature",
            "feature_bits reserved bits 8..63 must be zero (got 0x%X)" % feature_bits,
            offset=80,
        )
    expected_first = align64(HEADER_SIZE + directory_size)
    if first_section_offset != expected_first:
        raise QbinError(
            "bad_section_bounds",
            "first_section_offset must be align64(128+directory_size) = %d, got %d"
            % (expected_first, first_section_offset),
            offset=88,
        )
    if file_size < HEADER_SIZE + FOOTER_SIZE or file_size > MAX_FILE_SIZE:
        raise QbinError(
            "bad_section_bounds",
            "file_size %d is outside the valid range" % file_size,
            offset=56,
        )
    if file_size > size:
        raise QbinError(
            "truncated",
            "file is truncated: header declares %d bytes, only %d present"
            % (file_size, size),
            offset=56,
        )
    if file_size < size:
        raise QbinError(
            "bad_footer",
            "file has %d trailing bytes after declared file_size %d"
            % (size - file_size, file_size),
            offset=file_size,
        )
    if footer_offset != file_size - FOOTER_SIZE:
        raise QbinError(
            "bad_footer",
            "footer_offset must be file_size-64 (%d), got %d"
            % (file_size - FOOTER_SIZE, footer_offset),
            offset=64,
        )
    if first_section_offset > footer_offset:
        raise QbinError(
            "bad_section_bounds",
            "first_section_offset %d exceeds footer_offset %d"
            % (first_section_offset, footer_offset),
            offset=88,
        )

    # -- Footer ------------------------------------------------------------

    (
        footer_magic,
        footer_size,
        footer_checksum_alg,
        f_directory_offset,
        f_directory_size,
        f_directory_crc32c,
        footer_crc32c,
        f_file_size,
        file_crc32c,
        footer_reserved,
        end_magic,
    ) = FOOTER_STRUCT.unpack_from(raw, footer_offset)
    if footer_magic != FOOTER_MAGIC:
        raise QbinError(
            "bad_magic",
            "bad footer magic %r; expected %r" % (footer_magic, FOOTER_MAGIC),
            offset=footer_offset,
        )
    if end_magic != FOOTER_END_MAGIC:
        raise QbinError(
            "bad_magic",
            "bad footer end magic %r" % (end_magic,),
            offset=footer_offset + 56,
        )
    if footer_size != FOOTER_SIZE:
        raise QbinError(
            "bad_footer",
            "footer_size must be 64, got %d" % footer_size,
            offset=footer_offset + 8,
        )
    if footer_checksum_alg != 1:
        raise QbinError(
            "bad_footer",
            "footer checksum_alg must be 1, got %d" % footer_checksum_alg,
            offset=footer_offset + 12,
        )
    if (
        f_directory_offset != directory_offset
        or f_directory_size != directory_size
        or f_directory_crc32c != directory_crc32c
        or f_file_size != file_size
    ):
        raise QbinError(
            "bad_footer",
            "footer directory/file fields do not match header",
            offset=footer_offset + 16,
        )
    if footer_reserved != 0:
        raise QbinError(
            "bad_footer",
            "footer reserved field must be zero",
            offset=footer_offset + 52,
        )
    if verify_crc:
        footer_zeroed = bytearray(raw[footer_offset:footer_offset + FOOTER_SIZE])
        footer_zeroed[36:40] = b"\x00\x00\x00\x00"
        actual_footer_crc = crc32c(footer_zeroed)
        if actual_footer_crc != footer_crc32c:
            raise QbinError(
                "bad_footer",
                "footer CRC32C mismatch (stored 0x%08X, computed 0x%08X)"
                % (footer_crc32c, actual_footer_crc),
                offset=footer_offset + 36,
            )

    checksums_verified = bool(verify_crc)
    if verify_crc:
        actual_file_crc = crc32c(raw[:footer_offset])
        if actual_file_crc != file_crc32c:
            raise QbinError(
                "bad_file_crc",
                "file CRC32C mismatch (stored 0x%08X, computed 0x%08X)"
                % (file_crc32c, actual_file_crc),
                offset=footer_offset + 48,
            )

    header = Header(
        version_major=version_major,
        version_minor=version_minor,
        header_size=header_size,
        section_count=section_count,
        flags=flags,
        checksum_alg=checksum_alg,
        header_crc32c=header_crc32c,
        directory_offset=directory_offset,
        directory_size=directory_size,
        directory_crc32c=directory_crc32c,
        file_size=file_size,
        footer_offset=footer_offset,
        created_unix=created_unix,
        feature_bits=feature_bits,
        first_section_offset=first_section_offset,
    )
    footer = Footer(
        footer_size=footer_size,
        checksum_alg=footer_checksum_alg,
        directory_offset=f_directory_offset,
        directory_size=f_directory_size,
        directory_crc32c=f_directory_crc32c,
        footer_crc32c=footer_crc32c,
        file_size=f_file_size,
        file_crc32c=file_crc32c,
        reserved=footer_reserved,
    )

    # -- Directory ---------------------------------------------------------

    directory_start = DIRECTORY_OFFSET
    directory_end = directory_start + directory_size
    if verify_crc:
        directory_bytes = raw[directory_start:directory_end]
        actual_dir_crc = crc32c(directory_bytes)
        if actual_dir_crc != directory_crc32c:
            raise QbinError(
                "bad_directory_crc",
                "directory CRC32C mismatch (stored 0x%08X, computed 0x%08X)"
                % (directory_crc32c, actual_dir_crc),
                offset=directory_start,
            )

    if verify_gaps:
        bad = _first_nonzero(raw, directory_end, first_section_offset)
        if bad is not None:
            raise QbinError(
                "bad_section_bounds",
                "non-zero padding byte at file offset 0x%X between directory "
                "and first section" % bad,
                offset=bad,
            )

    entries: List[SectionEntry] = []
    seen_ids: Dict[int, int] = {}
    previous_offset = -1
    previous_end = first_section_offset
    for index in range(section_count):
        entry_off = directory_start + index * SECTION_ENTRY_SIZE
        (
            section_id,
            kind,
            sflags,
            offset,
            sec_size,
            count,
            sec_crc32c,
            sec_crc32,
            alignment,
            payload_version,
            sreserved0,
            sreserved1,
        ) = SECTION_ENTRY_STRUCT.unpack_from(raw, entry_off)

        if section_id in seen_ids:
            raise QbinError(
                "duplicate_section",
                "duplicate section ID %d (entries %d and %d)"
                % (section_id, seen_ids[section_id], index),
                section_id=section_id,
                offset=entry_off,
            )
        seen_ids[section_id] = index
        if kind not in SECTION_KIND_NAMES:
            raise QbinError(
                "bad_record_size",
                "section %d has unknown kind %d" % (section_id, kind),
                section_id=section_id,
                offset=entry_off + 4,
            )
        if sflags & ~SECTION_FLAG_KNOWN_MASK:
            raise QbinError(
                "unsupported_feature",
                "section %d has reserved flag bits 0x%X"
                % (section_id, sflags & ~SECTION_FLAG_KNOWN_MASK),
                section_id=section_id,
                offset=entry_off + 6,
            )
        if sreserved0 != 0 or sreserved1 != 0:
            raise QbinError(
                "bad_record_size",
                "section %d has nonzero reserved directory fields" % section_id,
                section_id=section_id,
                offset=entry_off + 48,
            )
        known = KNOWN_SECTIONS.get(section_id)
        if known is not None:
            expected_kind, expected_name = known
            if kind != expected_kind:
                raise QbinError(
                    "bad_record_size",
                    "section %d (%s) kind must be %d, got %d"
                    % (section_id, expected_name, expected_kind, kind),
                    section_id=section_id,
                    offset=entry_off + 4,
                )
            if payload_version != 1:
                raise QbinError(
                    "unsupported_feature",
                    "section %d (%s) payload_version %d is unsupported (expected 1)"
                    % (section_id, expected_name, payload_version),
                    section_id=section_id,
                    offset=entry_off + 44,
                )
        else:
            if sflags & SECTION_FLAG_REQUIRED:
                raise QbinError(
                    "unknown_required_section",
                    "unknown section ID %d has REQUIRED flag set" % section_id,
                    section_id=section_id,
                    offset=entry_off,
                )
        if not is_power_of_two(alignment) or alignment < MIN_ALIGNMENT or alignment > MAX_ALIGNMENT:
            raise QbinError(
                "bad_section_bounds",
                "section %d alignment %d must be a power of two in [64, 2^20]"
                % (section_id, alignment),
                section_id=section_id,
                offset=entry_off + 40,
            )
        effective_align = max(MIN_ALIGNMENT, alignment)
        if offset % effective_align != 0:
            raise QbinError(
                "misaligned_section",
                "section %d offset 0x%X is not aligned to %d"
                % (section_id, offset, effective_align),
                section_id=section_id,
                offset=entry_off + 8,
            )
        if sec_size > MAX_SECTION_SIZE:
            raise QbinError(
                "limit_exceeded",
                "section %d size %d exceeds limit %d"
                % (section_id, sec_size, MAX_SECTION_SIZE),
                section_id=section_id,
                offset=entry_off + 16,
            )
        if offset < first_section_offset:
            raise QbinError(
                "bad_section_bounds",
                "section %d offset 0x%X precedes first_section_offset 0x%X"
                % (section_id, offset, first_section_offset),
                section_id=section_id,
                offset=entry_off + 8,
            )
        if offset < previous_offset:
            raise QbinError(
                "bad_section_bounds",
                "section directory is not sorted by ascending offset "
                "(section %d at 0x%X after 0x%X)"
                % (section_id, offset, previous_offset),
                section_id=section_id,
                offset=entry_off + 8,
            )
        if offset < previous_end:
            raise QbinError(
                "section_overlap",
                "section %d at [0x%X, 0x%X) overlaps previous section ending at 0x%X"
                % (section_id, offset, offset + sec_size, previous_end),
                section_id=section_id,
                offset=entry_off + 8,
            )
        if offset > footer_offset or sec_size > footer_offset - offset:
            raise QbinError(
                "bad_section_bounds",
                "section %d range [0x%X, 0x%X) exceeds footer_offset 0x%X"
                % (section_id, offset, offset + sec_size, footer_offset),
                section_id=section_id,
                offset=entry_off + 8,
            )

        if verify_gaps:
            bad = _first_nonzero(raw, previous_end, offset)
            if bad is not None:
                raise QbinError(
                    "bad_section_bounds",
                    "non-zero padding byte at file offset 0x%X between sections" % bad,
                    section_id=section_id,
                    offset=bad,
                )

        entry = SectionEntry(
            index=index,
            id=section_id,
            kind=kind,
            flags=sflags,
            offset=offset,
            size=sec_size,
            count=count,
            crc32c=sec_crc32c,
            crc32=sec_crc32,
            alignment=alignment,
            payload_version=payload_version,
            directory_offset=entry_off,
        )
        entries.append(entry)
        previous_offset = offset
        previous_end = offset + sec_size

    if previous_end > footer_offset:
        raise QbinError(
            "bad_section_bounds",
            "last section ends at 0x%X beyond footer_offset 0x%X"
            % (previous_end, footer_offset),
        )
    expected_footer_offset = align64(previous_end)
    if footer_offset != expected_footer_offset:
        raise QbinError(
            "bad_footer",
            "footer_offset must be align64(last_section_end) = %d, got %d"
            % (expected_footer_offset, footer_offset),
            offset=64,
        )
    if verify_gaps:
        bad = _first_nonzero(raw, previous_end, footer_offset)
        if bad is not None:
            raise QbinError(
                "bad_section_bounds",
                "non-zero padding byte at file offset 0x%X before footer" % bad,
                offset=bad,
            )

    by_id = {entry.id: entry for entry in entries}

    # Core required sections: Strings (2) and Meta (1) are "all files" in the
    # section table.  Require Strings unconditionally because it is also the
    # authority for every tensor name; Meta is required by the v2.0 table too.
    for required_id, required_name in ((1, "Meta"), (2, "Strings")):
        if required_id not in by_id:
            raise QbinError(
                "bad_section_bounds",
                "required section %d (%s) is missing" % (required_id, required_name),
                section_id=required_id,
            )

    if 32 in by_id and 33 not in by_id:
        raise QbinError(
            "bad_section_bounds",
            "TensorDirectory (section 32) requires TensorData (section 33)",
            section_id=32,
        )
    if 33 in by_id and 32 not in by_id:
        raise QbinError(
            "bad_section_bounds",
            "TensorData (section 33) present without TensorDirectory (section 32)",
            section_id=33,
        )

    # -- Section checksums -------------------------------------------------

    if verify_crc:
        for entry in entries:
            if not entry.known:
                continue
            payload = memoryview(raw)[entry.offset:entry.offset + entry.size]
            actual_c = crc32c(payload)
            if actual_c != entry.crc32c:
                raise QbinError(
                    "bad_section_crc",
                    "section %d (%s) CRC32C mismatch (stored 0x%08X, computed 0x%08X)"
                    % (entry.id, entry.name, entry.crc32c, actual_c),
                    section_id=entry.id,
                    offset=entry.offset,
                )
            actual_32 = crc32(payload)
            if actual_32 != entry.crc32:
                raise QbinError(
                    "bad_section_crc",
                    "section %d (%s) CRC32 mismatch (stored 0x%08X, computed 0x%08X)"
                    % (entry.id, entry.name, entry.crc32, actual_32),
                    section_id=entry.id,
                    offset=entry.offset,
                )
            entry.crc_checked = True

    qbin = QbinFile(
        raw=raw,
        header=header,
        footer=footer,
        sections=entries,
        section_by_id=by_id,
        source=source,
        checksums_verified=checksums_verified,
    )
    if not verify_crc:
        qbin.warnings.append(
            "section, file, string-hash, and tensor payload CRCs were not verified "
            "(verification disabled)"
        )
    if not verify_gaps:
        qbin.warnings.append("zero-gap padding verification was disabled")

    # -- String pool -------------------------------------------------------

    if 2 in by_id:
        qbin.strings = _parse_string_pool(raw, by_id[2], verify_crc=verify_crc,
                                          verify_gaps=verify_gaps)

    # -- Metadata ----------------------------------------------------------

    if 1 in by_id and qbin.strings is not None:
        qbin.meta = _parse_meta(raw, by_id[1], qbin.strings, verify_crc=verify_crc)

    # -- Tensors -----------------------------------------------------------

    if 32 in by_id and 33 in by_id:
        _parse_tensors(qbin, by_id[32], by_id[33], verify_crc=verify_crc)

    if qbin.tensors:
        names = [view.descriptor.name_raw for view in qbin.tensors]
        for index in range(1, len(names)):
            if names[index] < names[index - 1]:
                qbin.warnings.append(
                    "tensor descriptors are not sorted by ascending name bytes "
                    "(deterministic-build rule)"
                )
                break

    return qbin


def _parse_string_pool(raw: bytes, entry: SectionEntry, verify_crc: bool,
                       verify_gaps: bool) -> StringPool:
    payload = memoryview(raw)[entry.offset:entry.offset + entry.size]
    if len(payload) < STRING_HEADER_STRUCT.size:
        raise QbinError(
            "truncated",
            "Strings section is shorter than the 40-byte StringPoolHeader",
            section_id=2,
            offset=entry.offset,
        )
    magic, version, flags, count, reserved, offsets_off, data_off, data_size = (
        STRING_HEADER_STRUCT.unpack_from(payload, 0)
    )
    if magic != STRING_MAGIC:
        raise QbinError(
            "bad_string_pool",
            "StringPoolHeader magic must be QSTR, got %r" % (magic,),
            section_id=2,
            offset=entry.offset,
        )
    if version != 1:
        raise QbinError(
            "bad_string_pool",
            "StringPoolHeader version must be 1, got %d" % version,
            section_id=2,
            offset=entry.offset + 4,
        )
    if flags != 0 or reserved != 0:
        raise QbinError(
            "bad_string_pool",
            "StringPoolHeader flags and reserved must be zero",
            section_id=2,
            offset=entry.offset + 6,
        )
    if count > MAX_STRINGS:
        raise QbinError(
            "limit_exceeded",
            "string count %d exceeds limit %d" % (count, MAX_STRINGS),
            section_id=2,
            offset=entry.offset + 8,
        )
    if entry.count != count:
        raise QbinError(
            "bad_string_pool",
            "Strings directory count %d does not match header count %d"
            % (entry.count, count),
            section_id=2,
            offset=entry.offset + 24,
        )
    if offsets_off != 40:
        raise QbinError(
            "bad_string_pool",
            "StringPoolHeader offsets_off must be 40, got %d" % offsets_off,
            section_id=2,
            offset=entry.offset + 16,
        )
    expected_data_off = align8(40 + count * STRING_ENTRY_STRUCT.size)
    if data_off != expected_data_off:
        raise QbinError(
            "bad_string_pool",
            "StringPoolHeader data_off must be align8(40+count*16) = %d, got %d"
            % (expected_data_off, data_off),
            section_id=2,
            offset=entry.offset + 24,
        )
    if count == 0:
        raise QbinError(
            "bad_string_pool",
            "StringPool must contain entry 0 (the empty string)",
            section_id=2,
            offset=entry.offset + 8,
        )
    entries_end = 40 + count * STRING_ENTRY_STRUCT.size
    if entries_end > len(payload):
        raise QbinError(
            "bad_string_pool",
            "StringPool entry table exceeds section payload",
            section_id=2,
            offset=entry.offset + 40,
        )
    if data_size > MAX_FILE_SIZE or data_off > len(payload) or data_size > len(payload) - data_off:
        raise QbinError(
            "bad_string_pool",
            "StringPool data region [%d, %d) exceeds section size %d"
            % (data_off, data_off + data_size, len(payload)),
            section_id=2,
            offset=entry.offset + 32,
        )
    if verify_gaps:
        bad = _first_nonzero(payload.tobytes(), entries_end, data_off)
        if bad is not None:
            raise QbinError(
                "bad_string_pool",
                "non-zero padding byte in StringPool entry table padding at "
                "section offset %d" % bad,
                section_id=2,
                offset=entry.offset + bad,
            )
        bad = _first_nonzero(payload.tobytes(), data_off + data_size, len(payload))
        if bad is not None:
            raise QbinError(
                "bad_string_pool",
                "non-zero trailing padding byte in StringPool at section offset %d" % bad,
                section_id=2,
                offset=entry.offset + bad,
            )

    data_bytes = payload[data_off:data_off + data_size]
    parsed_entries: List[Tuple[int, int, int]] = []
    raw_strings: List[bytes] = []
    intervals: List[Tuple[int, int, int]] = []
    previous: Optional[bytes] = None
    for index in range(count):
        rec_off = 40 + index * STRING_ENTRY_STRUCT.size
        str_off, str_len, hash32 = STRING_ENTRY_STRUCT.unpack_from(payload, rec_off)
        if str_len > MAX_STRING_LENGTH:
            raise QbinError(
                "limit_exceeded",
                "string %d length %d exceeds limit %d"
                % (index, str_len, MAX_STRING_LENGTH),
                section_id=2,
                offset=entry.offset + rec_off + 8,
            )
        if str_off > data_size or str_len > data_size - str_off:
            raise QbinError(
                "bad_string_pool",
                "string %d range [%d, %d) exceeds string data size %d"
                % (index, str_off, str_off + str_len, data_size),
                section_id=2,
                offset=entry.offset + rec_off,
            )
        text_bytes = bytes(data_bytes[str_off:str_off + str_len])
        if index == 0:
            if str_off != 0 or str_len != 0 or hash32 != 0:
                raise QbinError(
                    "bad_string_pool",
                    "string ID 0 must be the empty string at off=0 len=0 hash=0",
                    section_id=2,
                    offset=entry.offset + rec_off,
                )
        if verify_crc:
            computed_hash = crc32c(text_bytes)
            if hash32 != computed_hash:
                raise QbinError(
                    "bad_string_pool",
                    "string %d hash32 mismatch (stored 0x%08X, computed 0x%08X)"
                    % (index, hash32, computed_hash),
                    section_id=2,
                    offset=entry.offset + rec_off + 12,
                )
        if previous is not None and not (previous < text_bytes):
            raise QbinError(
                "bad_string_pool",
                "string entries are not in strictly ascending unique byte order "
                "(entry %d)" % index,
                section_id=2,
                offset=entry.offset + rec_off,
            )
        previous = text_bytes
        parsed_entries.append((str_off, str_len, hash32))
        raw_strings.append(text_bytes)
        if str_len > 0:
            intervals.append((str_off, str_off + str_len, index))

    intervals.sort()
    for idx in range(1, len(intervals)):
        prev_start, prev_end, prev_id = intervals[idx - 1]
        start, end, cur_id = intervals[idx]
        if start < prev_end:
            raise QbinError(
                "bad_string_pool",
                "string %d data overlaps string %d data" % (cur_id, prev_id),
                section_id=2,
                offset=entry.offset + data_off + start,
            )

    return StringPool(
        count=count,
        data_offset=data_off,
        data_size=data_size,
        entries=parsed_entries,
        raw_strings=raw_strings,
        data_absolute_offset=entry.offset + data_off,
    )


def _parse_meta(raw: bytes, entry: SectionEntry, strings: StringPool,
                verify_crc: bool) -> List[MetaValue]:
    payload = memoryview(raw)[entry.offset:entry.offset + entry.size]
    if entry.count > MAX_META_RECORDS:
        raise QbinError(
            "limit_exceeded",
            "Meta record count %d exceeds limit %d" % (entry.count, MAX_META_RECORDS),
            section_id=1,
            offset=entry.offset,
        )
    expected_size = entry.count * META_RECORD_STRUCT.size
    if entry.size != expected_size:
        raise QbinError(
            "bad_record_size",
            "Meta section size %d must equal count*32 (%d)" % (entry.size, expected_size),
            section_id=1,
            offset=entry.offset,
        )
    records: List[MetaValue] = []
    previous_key: Optional[bytes] = None
    for index in range(entry.count):
        rec_off = index * META_RECORD_STRUCT.size
        (
            key_str,
            value_type,
            flags,
            reserved,
            value_a,
            value_b,
            reserved2,
            reserved3,
            reserved4,
        ) = META_RECORD_STRUCT.unpack_from(payload, rec_off)
        abs_off = entry.offset + rec_off
        if flags != 0 or reserved != 0 or reserved2 != 0 or reserved3 != 0 or reserved4 != 0:
            raise QbinError(
                "bad_meta",
                "Meta record %d has nonzero flags/reserved fields" % index,
                section_id=1,
                offset=abs_off,
            )
        try:
            key_raw = strings.raw(key_str)
        except QbinError as exc:
            raise QbinError(
                "bad_meta",
                "Meta record %d key_str is invalid: %s" % (index, exc.message),
                section_id=1,
                offset=abs_off,
            )
        if previous_key is not None and not (previous_key < key_raw):
            raise QbinError(
                "bad_meta",
                "Meta keys are not sorted and unique (record %d)" % index,
                section_id=1,
                offset=abs_off,
            )
        previous_key = key_raw
        key = key_raw.decode("utf-8", errors="replace")
        if value_type == 0:
            value = value_a
            type_name = "u64"
        elif value_type == 1:
            value = value_a - (1 << 64) if value_a >= (1 << 63) else value_a
            type_name = "i64"
        elif value_type == 2:
            value = struct.unpack("<d", struct.pack("<Q", value_a))[0]
            type_name = "f64"
        elif value_type == 3:
            if value_a not in (0, 1):
                raise QbinError(
                    "bad_meta",
                    "Meta record %d bool value must be 0 or 1, got %d" % (index, value_a),
                    section_id=1,
                    offset=abs_off + 8,
                )
            value = bool(value_a)
            type_name = "bool"
        elif value_type == 4:
            try:
                value = strings.text(value_a)
            except QbinError as exc:
                raise QbinError(
                    "bad_meta",
                    "Meta record %d string value ID is invalid: %s" % (index, exc.message),
                    section_id=1,
                    offset=abs_off + 8,
                )
            type_name = "string"
        elif value_type == 5:
            if value_b > (1 << 24):
                raise QbinError(
                    "bad_meta",
                    "Meta record %d bytes length exceeds limit" % index,
                    section_id=1,
                    offset=abs_off + 16,
                )
            data_start = strings.data_absolute_offset
            data_end = data_start + strings.data_size
            if value_a < data_start or value_a > data_end or value_b > data_end - value_a:
                raise QbinError(
                    "bad_meta",
                    "Meta record %d bytes range [0x%X, 0x%X) lies outside the string data blob"
                    % (index, value_a, value_a + value_b),
                    section_id=1,
                    offset=abs_off + 8,
                )
            value = raw[value_a:value_a + value_b]
            type_name = "bytes"
        else:
            raise QbinError(
                "bad_meta",
                "Meta record %d has unknown value_type %d" % (index, value_type),
                section_id=1,
                offset=abs_off + 4,
            )
        if value_type != 5 and value_b != 0:
            raise QbinError(
                "bad_meta",
                "Meta record %d value_b must be 0 for type %s" % (index, type_name),
                section_id=1,
                offset=abs_off + 16,
            )
        records.append(
            MetaValue(
                key=key,
                value_type=value_type,
                value=value,
                type_name=type_name,
                key_raw=key_raw,
            )
        )
    return records


def _parse_tensors(qbin: QbinFile, dir_entry: SectionEntry,
                   data_entry: SectionEntry, verify_crc: bool) -> None:
    raw = qbin.raw
    payload = memoryview(raw)[dir_entry.offset:dir_entry.offset + dir_entry.size]
    if len(payload) < TENSOR_DIR_STRUCT.size:
        raise QbinError(
            "truncated",
            "TensorDirectory section is shorter than the 32-byte header",
            section_id=32,
            offset=dir_entry.offset,
        )
    magic, version, flags, tensor_count, descriptor_size, data_section_size, reserved = (
        TENSOR_DIR_STRUCT.unpack_from(payload, 0)
    )
    if magic != TENSOR_DIR_MAGIC:
        raise QbinError(
            "bad_tensor",
            "TensorDirHeader magic must be QTEN, got %r" % (magic,),
            section_id=32,
            offset=dir_entry.offset,
        )
    if version != 1:
        raise QbinError(
            "bad_tensor",
            "TensorDirHeader version must be 1, got %d" % version,
            section_id=32,
            offset=dir_entry.offset + 4,
        )
    if flags != 0 or reserved != 0:
        raise QbinError(
            "bad_tensor",
            "TensorDirHeader flags and reserved must be zero",
            section_id=32,
            offset=dir_entry.offset + 6,
        )
    if tensor_count > MAX_TENSORS:
        raise QbinError(
            "limit_exceeded",
            "tensor count %d exceeds limit %d" % (tensor_count, MAX_TENSORS),
            section_id=32,
            offset=dir_entry.offset + 8,
        )
    if descriptor_size != 128:
        raise QbinError(
            "bad_record_size",
            "TensorDirHeader descriptor_size must be 128, got %d" % descriptor_size,
            section_id=32,
            offset=dir_entry.offset + 12,
        )
    if dir_entry.count != tensor_count:
        raise QbinError(
            "bad_record_size",
            "TensorDirectory directory count %d does not match header tensor_count %d"
            % (dir_entry.count, tensor_count),
            section_id=32,
            offset=dir_entry.offset + 8,
        )
    expected_dir_size = TENSOR_DIR_STRUCT.size + tensor_count * TENSOR_DESC_STRUCT.size
    if dir_entry.size != expected_dir_size or len(payload) != expected_dir_size:
        raise QbinError(
            "bad_record_size",
            "TensorDirectory size %d must equal 32 + tensor_count*128 (%d)"
            % (dir_entry.size, expected_dir_size),
            section_id=32,
            offset=dir_entry.offset,
        )
    if data_entry.kind != 4:
        raise QbinError(
            "bad_tensor",
            "TensorData section kind must be 4 (Tensors), got %d" % data_entry.kind,
            section_id=33,
            offset=data_entry.directory_offset + 4,
        )
    if data_entry.count != 0:
        raise QbinError(
            "bad_record_size",
            "TensorData is a blob section and its directory count must be 0, got %d"
            % data_entry.count,
            section_id=33,
            offset=data_entry.directory_offset + 24,
        )
    if data_section_size != data_entry.size:
        raise QbinError(
            "bad_tensor",
            "TensorDirHeader data_section_size %d does not match section 33 size %d"
            % (data_section_size, data_entry.size),
            section_id=32,
            offset=dir_entry.offset + 16,
        )
    if qbin.strings is None:
        raise QbinError(
            "bad_string_id",
            "tensor names require the Strings section (section 2)",
            section_id=32,
        )

    data_payload = memoryview(raw)[data_entry.offset:data_entry.offset + data_entry.size]
    strings = qbin.strings
    seen_names: Dict[bytes, int] = {}
    tensors: List[TensorView] = []
    all_regions: List[Tuple[int, int, str]] = []
    for index in range(tensor_count):
        rec_off = TENSOR_DIR_STRUCT.size + index * TENSOR_DESC_STRUCT.size
        abs_off = dir_entry.offset + rec_off
        values = TENSOR_DESC_STRUCT.unpack_from(payload, rec_off)
        (
            name_str,
            dtype,
            layout,
            rank,
            quant_scheme,
            quant_axis,
            tflags,
            quant_group_size,
            reserved0,
            *rest,
        ) = values
        dims = tuple(rest[0:8])
        (
            data_offset,
            data_size,
            scales_offset,
            zero_points_offset,
            scale_count,
            zero_point_count,
            data_crc32c,
            reserved1,
        ) = rest[8:16]

        if dtype not in DTYPE_INFO:
            raise QbinError(
                "bad_tensor",
                "tensor %d has unknown dtype code %d" % (index, dtype),
                section_id=32,
                offset=abs_off + 4,
            )
        if layout not in (0, 1):
            raise QbinError(
                "bad_tensor",
                "tensor %d has unknown layout %d" % (index, layout),
                section_id=32,
                offset=abs_off + 6,
            )
        if rank < 1 or rank > MAX_RANK:
            raise QbinError(
                "bad_tensor",
                "tensor %d rank %d must be in 1..8" % (index, rank),
                section_id=32,
                offset=abs_off + 8,
            )
        if quant_scheme not in (0, 1, 2, 3):
            raise QbinError(
                "bad_quant",
                "tensor %d has unknown quant_scheme %d" % (index, quant_scheme),
                section_id=32,
                offset=abs_off + 9,
            )
        if tflags & ~0xF:
            raise QbinError(
                "bad_tensor",
                "tensor %d has reserved flag bits 0x%X" % (index, tflags & ~0xF),
                section_id=32,
                offset=abs_off + 11,
            )
        if tflags & (1 << 3):
            raise QbinError(
                "bad_tensor",
                "tensor %d has tied flag set; tied descriptors are not emitted in v2.0"
                % index,
                section_id=32,
                offset=abs_off + 11,
            )
        if reserved0 != b"\x00\x00\x00" or reserved1 != 0:
            raise QbinError(
                "bad_tensor",
                "tensor %d has nonzero reserved descriptor fields" % index,
                section_id=32,
                offset=abs_off + 13,
            )
        for axis, dim in enumerate(dims):
            if axis < rank:
                if dim == 0:
                    raise QbinError(
                        "bad_tensor",
                        "tensor %d dimension %d must be > 0" % (index, axis),
                        section_id=32,
                        offset=abs_off + 16 + axis * 8,
                    )
            elif dim != 0:
                raise QbinError(
                    "bad_tensor",
                    "tensor %d dims[%d] must be 0 beyond rank %d, got %d"
                    % (index, axis, rank, dim),
                    section_id=32,
                    offset=abs_off + 16 + axis * 8,
                )
        numel = 1
        for axis in range(rank):
            numel *= dims[axis]
            if numel > MAX_ELEMENTS:
                raise QbinError(
                    "limit_exceeded",
                    "tensor %d element count exceeds limit %d" % (index, MAX_ELEMENTS),
                    section_id=32,
                    offset=abs_off + 16,
                )
        if quant_axis >= rank:
            raise QbinError(
                "bad_quant",
                "tensor %d quant_axis %d must be < rank %d"
                % (index, quant_axis, rank),
                section_id=32,
                offset=abs_off + 10,
            )
        if quant_scheme in (0, 1) and quant_axis != 0:
            raise QbinError(
                "bad_quant",
                "tensor %d quant_axis must be 0 for quant_scheme %d, got %d"
                % (index, quant_scheme, quant_axis),
                section_id=32,
                offset=abs_off + 10,
            )
        info = dtype_info(dtype)
        if info.quantizable:
            if quant_scheme == 0:
                raise QbinError(
                    "bad_quant",
                    "quantized dtype %s requires a quant_scheme (1/2/3) for tensor %d"
                    % (info.name, index),
                    section_id=32,
                    offset=abs_off + 9,
                )
            if not (tflags & (1 << 2)):
                raise QbinError(
                    "bad_quant",
                    "tensor %d dtype %s must set has_zero_points flag"
                    % (index, info.name),
                    section_id=32,
                    offset=abs_off + 11,
                )
        else:
            if quant_scheme != 0:
                raise QbinError(
                    "bad_quant",
                    "dtype %s does not support quantization (scheme %d on tensor %d)"
                    % (info.name, quant_scheme, index),
                    section_id=32,
                    offset=abs_off + 9,
                )
            if tflags & (1 << 2):
                raise QbinError(
                    "bad_quant",
                    "non-quantized tensor %d must not set has_zero_points flag" % index,
                    section_id=32,
                    offset=abs_off + 11,
                )

        if quant_scheme == 3:
            if quant_group_size < 16 or quant_group_size > 1024 or not is_power_of_two(quant_group_size):
                raise QbinError(
                    "bad_quant",
                    "tensor %d quant_group_size %d must be a power of two in 16..1024"
                    % (index, quant_group_size),
                    section_id=32,
                    offset=abs_off + 12,
                )
            if quant_axis != rank - 1:
                raise QbinError(
                    "bad_quant",
                    "tensor %d per-group quant_axis must equal rank-1 (%d), got %d"
                    % (index, rank - 1, quant_axis),
                    section_id=32,
                    offset=abs_off + 10,
                )
        elif quant_group_size != 0:
            raise QbinError(
                "bad_quant",
                "tensor %d quant_group_size must be 0 for scheme %d"
                % (index, quant_scheme),
                section_id=32,
                offset=abs_off + 12,
            )

        expected_scales = 0
        if quant_scheme == 1:
            expected_scales = 1
        elif quant_scheme == 2:
            expected_scales = dims[quant_axis]
        elif quant_scheme == 3:
            expected_scales = (dims[rank - 1] + quant_group_size - 1) // quant_group_size
        if quant_scheme != 0:
            if scale_count != expected_scales or zero_point_count != expected_scales:
                raise QbinError(
                    "bad_quant",
                    "tensor %d scale_count=%d zero_point_count=%d must both be %d "
                    "for %s quantization"
                    % (index, scale_count, zero_point_count, expected_scales,
                       quant_scheme_name(quant_scheme)),
                    section_id=32,
                    offset=abs_off + 112,
                )
            if scale_count == 0:
                raise QbinError(
                    "bad_quant",
                    "tensor %d has zero scale count" % index,
                    section_id=32,
                    offset=abs_off + 112,
                )
        else:
            if scale_count != 0 or zero_point_count != 0:
                raise QbinError(
                    "bad_quant",
                    "non-quantized tensor %d must have zero scale/zero-point counts" % index,
                    section_id=32,
                    offset=abs_off + 112,
                )
            if scales_offset != 0 or zero_points_offset != 0:
                raise QbinError(
                    "bad_quant",
                    "non-quantized tensor %d must have zero scale/zero-point offsets" % index,
                    section_id=32,
                    offset=abs_off + 96,
                )

        expected_size = expected_data_size(dtype, numel)
        if data_size != expected_size:
            raise QbinError(
                "bad_tensor",
                "tensor %d data_size %d does not match dtype/shape formula %d"
                % (index, data_size, expected_size),
                section_id=32,
                offset=abs_off + 88,
            )
        if data_size == 0:
            raise QbinError(
                "bad_tensor",
                "tensor %d has zero-sized data payload" % index,
                section_id=32,
                offset=abs_off + 88,
            )
        if data_offset % 64 != 0:
            raise QbinError(
                "misaligned_section",
                "tensor %d data_offset %d is not a multiple of 64"
                % (index, data_offset),
                section_id=32,
                offset=abs_off + 80,
            )
        regions: List[Tuple[int, int, str]] = []
        if data_offset > data_entry.size or data_size > data_entry.size - data_offset:
            raise QbinError(
                "bad_tensor",
                "tensor %d data region [%d, %d) exceeds TensorData size %d"
                % (index, data_offset, data_offset + data_size, data_entry.size),
                section_id=32,
                offset=abs_off + 80,
            )
        regions.append((data_offset, data_offset + data_size, "data"))

        scales_bytes = b""
        zero_points_bytes = b""
        if quant_scheme != 0:
            scales_size = scale_count * 4
            zero_points_size = zero_point_count * 4
            if scales_offset % 64 != 0 or zero_points_offset % 64 != 0:
                raise QbinError(
                    "misaligned_section",
                    "tensor %d scale/zero-point offsets must be multiples of 64"
                    % index,
                    section_id=32,
                    offset=abs_off + 96,
                )
            if scales_offset > data_entry.size or scales_size > data_entry.size - scales_offset:
                raise QbinError(
                    "bad_quant",
                    "tensor %d scales region [%d, %d) exceeds TensorData size %d"
                    % (index, scales_offset, scales_offset + scales_size, data_entry.size),
                    section_id=32,
                    offset=abs_off + 96,
                )
            if (
                zero_points_offset > data_entry.size
                or zero_points_size > data_entry.size - zero_points_offset
            ):
                raise QbinError(
                    "bad_quant",
                    "tensor %d zero-point region [%d, %d) exceeds TensorData size %d"
                    % (index, zero_points_offset,
                       zero_points_offset + zero_points_size, data_entry.size),
                    section_id=32,
                    offset=abs_off + 104,
                )
            regions.append((scales_offset, scales_offset + scales_size, "scales"))
            regions.append((zero_points_offset,
                            zero_points_offset + zero_points_size, "zero_points"))
            scales_bytes = bytes(data_payload[scales_offset:scales_offset + scales_size])
            zero_points_bytes = bytes(
                data_payload[zero_points_offset:zero_points_offset + zero_points_size]
            )
        elif scales_offset != 0 or zero_points_offset != 0:
            raise QbinError(
                "bad_quant",
                "non-quantized tensor %d must have zero scale/zero-point offsets" % index,
                section_id=32,
                offset=abs_off + 96,
            )

        regions.sort()
        for idx in range(1, len(regions)):
            prev_start, prev_end, prev_name = regions[idx - 1]
            start, end, cur_name = regions[idx]
            if start < prev_end:
                raise QbinError(
                    "bad_tensor",
                    "tensor %d %s region overlaps %s region" % (index, cur_name, prev_name),
                    section_id=32,
                    offset=abs_off,
                )
        for start, end, name in regions:
            all_regions.append((start, end, "tensor %d %s" % (index, name)))

        try:
            name_raw = strings.raw(name_str)
        except QbinError as exc:
            raise QbinError(
                "bad_string_id",
                "tensor %d name_str is invalid: %s" % (index, exc.message),
                section_id=32,
                offset=abs_off,
            )
        if not name_raw:
            raise QbinError(
                "bad_tensor",
                "tensor %d has an empty name" % index,
                section_id=32,
                offset=abs_off,
            )
        if name_raw in seen_names:
            raise QbinError(
                "bad_tensor",
                "duplicate tensor name %r (tensors %d and %d)"
                % (name_raw.decode("utf-8", errors="replace"), seen_names[name_raw], index),
                section_id=32,
                offset=abs_off,
            )
        seen_names[name_raw] = index
        name = name_raw.decode("utf-8", errors="replace")

        data_slice = data_payload[data_offset:data_offset + data_size]
        if verify_crc:
            actual_data_crc = crc32c(data_slice)
            if actual_data_crc != data_crc32c:
                raise QbinError(
                    "bad_tensor",
                    "tensor %d (%s) data CRC32C mismatch "
                    "(stored 0x%08X, computed 0x%08X)"
                    % (index, name, data_crc32c, actual_data_crc),
                    section_id=32,
                    offset=abs_off + 120,
                )

        scales: List[float] = []
        zero_points: List[int] = []
        if quant_scheme != 0:
            raw_scales_u32 = struct.unpack("<%dI" % scale_count, scales_bytes)
            for scale_index, raw_scale in enumerate(raw_scales_u32):
                if not validate_scale_bits(raw_scale):
                    raise QbinError(
                        "bad_quant",
                        "tensor %d scale[%d] is not a positive normal f32 "
                        "(bits 0x%08X)" % (index, scale_index, raw_scale),
                        section_id=32,
                        offset=abs_off + 96,
                    )
            scales = list(struct.unpack("<%df" % scale_count, scales_bytes))
            zero_points = list(struct.unpack("<%di" % zero_point_count, zero_points_bytes))
            if dtype == DTYPE_I8:
                lo, hi = -128, 127
            elif dtype == DTYPE_I4:
                lo, hi = -8, 7
            else:
                lo, hi = -128, 127
            for zp_index, zp in enumerate(zero_points):
                if zp < lo or zp > hi:
                    raise QbinError(
                        "bad_quant",
                        "tensor %d zero_point[%d] = %d is outside [%d, %d]"
                        % (index, zp_index, zp, lo, hi),
                        section_id=32,
                        offset=abs_off + 104,
                    )
            # Validate unused high nibble of odd-length i4 payloads is zero.
            if dtype == DTYPE_I4 and (numel % 2 == 1):
                last_byte = data_slice[data_size - 1]
                if last_byte & 0xF0:
                    raise QbinError(
                        "bad_quant",
                        "tensor %d i4 payload has non-zero unused final high nibble 0x%X"
                        % (index, (last_byte >> 4) & 0xF),
                        section_id=32,
                        offset=abs_off + 88,
                    )

        descriptor = TensorDescriptor(
            index=index,
            name_str=name_str,
            name=name,
            name_raw=name_raw,
            dtype=dtype,
            layout=layout,
            rank=rank,
            quant_scheme=quant_scheme,
            quant_axis=quant_axis,
            flags=tflags,
            quant_group_size=quant_group_size,
            dims=tuple(dims[:rank]),
            data_offset=data_offset,
            data_size=data_size,
            scales_offset=scales_offset,
            zero_points_offset=zero_points_offset,
            scale_count=scale_count,
            zero_point_count=zero_point_count,
            data_crc32c=data_crc32c,
            descriptor_file_offset=abs_off,
        )
        tensors.append(
            TensorView(
                descriptor=descriptor,
                data=data_slice,
                scales=scales,
                zero_points=zero_points,
                scales_raw=scales_bytes,
                zero_points_raw=zero_points_bytes,
                data_file_offset=data_entry.offset + data_offset,
                scales_file_offset=(
                    data_entry.offset + scales_offset if quant_scheme != 0 else 0
                ),
                zero_points_file_offset=(
                    data_entry.offset + zero_points_offset if quant_scheme != 0 else 0
                ),
            )
        )

    # TensorData is shared by all descriptors; validate region ordering,
    # non-overlap, bounds, and zero padding across the whole section.
    all_regions.sort()
    for idx in range(1, len(all_regions)):
        prev_start, prev_end, prev_label = all_regions[idx - 1]
        start, end, cur_label = all_regions[idx]
        if start < prev_end:
            raise QbinError(
                "bad_tensor",
                "%s region [%d, %d) overlaps %s region [%d, %d) in TensorData"
                % (cur_label, start, end, prev_label, prev_start, prev_end),
                section_id=33,
                offset=data_entry.offset + start,
            )
    project_start = 0
    for start, end, label in all_regions:
        if verify_gaps and start > project_start:
            bad = _first_nonzero(
                raw, data_entry.offset + project_start, data_entry.offset + start
            )
            if bad is not None:
                raise QbinError(
                    "bad_tensor",
                    "non-zero TensorData padding before %s at section offset %d"
                    % (label, bad - data_entry.offset),
                    section_id=33,
                    offset=bad,
                )
        project_start = max(project_start, end)
    if verify_gaps and project_start < len(data_payload):
        bad = _first_nonzero(
            raw, data_entry.offset + project_start,
            data_entry.offset + len(data_payload),
        )
        if bad is not None:
            raise QbinError(
                "bad_tensor",
                "non-zero TensorData trailing padding at section offset %d"
                % (bad - data_entry.offset),
                section_id=33,
                offset=bad,
            )
    qbin.tensors = tensors


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def parse_qbin_file(path: Union[str, os.PathLike],
                    verify_crc: bool = True,
                    verify_gaps: bool = True) -> QbinFile:
    """Read and validate a qbin v2 file from disk."""
    source = os.fspath(path)
    try:
        with open(source, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise QbinError(
            "io_error",
            "cannot read %s: %s" % (source, exc.strerror or exc),
        )
    return parse_qbin_bytes(
        data, source=source, verify_crc=verify_crc, verify_gaps=verify_gaps
    )


def load_qbin(target: Union[str, os.PathLike, bytes, bytearray, memoryview],
              verify_crc: bool = True, verify_gaps: bool = True) -> QbinFile:
    if isinstance(target, (bytes, bytearray, memoryview)):
        return parse_qbin_bytes(target, verify_crc=verify_crc, verify_gaps=verify_gaps)
    return parse_qbin_file(target, verify_crc=verify_crc, verify_gaps=verify_gaps)
