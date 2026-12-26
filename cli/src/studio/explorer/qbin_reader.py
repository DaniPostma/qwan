"""Pure-Python reader for the QWAN Binary v2 (``.qbin``) format.

This module is intentionally independent of Textual/Rich so it can be reused
by the CLI, the explorer TUI, and headless report export.  It implements the
byte layout in ``docs/spec/qbin-v2.md``: header/footer integrity, section
directory, string pool, metadata, tensors (including quantization and stats),
graph topology, and lightweight tokenizer/index configuration summaries.

Large payloads are never copied wholesale: tensor values and hex previews are
read on demand from the read-only mmap.  Structural validation is always run;
cryptographic-style checksums (CRC32C/CRC32) are verified when
``verify_checksums`` is true (the default).
"""

from __future__ import annotations

import math
import mmap
import os
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAGIC = b"QWBIN2\x00\x00"
FOOTER_MAGIC = b"QWFTR2\x00\x00"
END_MAGIC = b"QEND2\x00\x00\x00"
LEGACY_V1_MAGIC = b"QWANBIN\x00"
LEGACY_V11_MAGIC = b"QWANB11\x00"

HEADER_SIZE = 128
FOOTER_SIZE = 64
DIR_ENTRY_SIZE = 64
MAX_SECTIONS = 4096
MAX_ALIGNMENT = 1 << 20
UINT64_MAX = (1 << 64) - 1

SECTION_NAMES: Dict[int, str] = {
    1: "Meta",
    2: "Strings",
    16: "TokenizerConfig",
    17: "TokenizerVocab",
    18: "TokenizerMerges",
    19: "TokenizerScores",
    32: "TensorDirectory",
    33: "TensorData",
    48: "GraphMeta",
    49: "GraphNodes",
    50: "GraphEdges",
    51: "GraphAttrs",
    52: "GraphAttrData",
    64: "IndexConfig",
    65: "IndexDocs",
    66: "IndexDocContent",
    67: "IndexTerms",
    68: "IndexPostings",
    69: "IndexSkip",
    70: "IndexDocMap",
    80: "PatternTable",
    82: "Aliases",
    83: "Pins",
    84: "Cues",
    96: "Symbols",
    97: "SymbolEdgeOff",
    98: "SymbolEdges",
    99: "Rules",
    100: "RuleConds",
    101: "EvidenceLinks",
    102: "TypeSchema",
    103: "IntentSeeds",
}

SECTION_KINDS: Dict[int, str] = {
    1: "Metadata",
    2: "Strings",
    3: "Tokenizer",
    4: "Tensors",
    5: "Graph",
    6: "Index",
    7: "Pattern tables",
    8: "Reasoning / symbols",
}

EXPECTED_KIND: Dict[int, int] = {
    1: 1,
    2: 2,
    16: 3,
    17: 3,
    18: 3,
    19: 3,
    32: 4,
    33: 4,
    48: 5,
    49: 5,
    50: 5,
    51: 5,
    52: 5,
    64: 6,
    65: 6,
    66: 6,
    67: 6,
    68: 6,
    69: 6,
    70: 6,
    80: 7,
    82: 7,
    83: 7,
    84: 7,
    96: 8,
    97: 8,
    98: 8,
    99: 8,
    100: 8,
    101: 8,
    102: 8,
    103: 8,
}

FEATURE_BIT_NAMES = {
    0: "Meta",
    1: "Strings",
    2: "Tokenizer",
    3: "Tensors",
    4: "Graph",
    5: "Index",
    6: "Patterns",
    7: "Reasoning",
}

HEADER_FLAG_NAMES = {
    0: "LE",
    1: "ZERO_COPY_CLEAN",
    2: "STRICT_CHECKSUMS",
    3: "DETERMINISTIC_BUILD",
}

SECTION_FLAG_NAMES = {0: "REQUIRED", 1: "BLOB"}

DTYPES: Dict[int, Tuple[str, int, int]] = {
    # code: (name, bytes per element, unpack format or 0 for packed i4)
    1: ("f32", 4, 0),
    2: ("f16", 2, 0),
    3: ("i8", 1, 0),
    4: ("i4", 1, 0),
    5: ("i32", 4, 0),
    6: ("u8", 1, 0),
}

QUANT_SCHEMES = {0: "none", 1: "per-tensor", 2: "per-channel", 3: "per-group"}

TENSOR_FLAG_NAMES = {
    0: "constant",
    1: "trainable",
    2: "has_zero_points",
    3: "tied",
}

OP_NAMES: Dict[int, str] = {
    0: "NONE",
    1: "INPUT",
    2: "OUTPUT",
    3: "CONST",
    4: "MATMUL",
    5: "LINEAR",
    6: "EMBEDDING",
    7: "LAYERNORM",
    8: "RMSNORM",
    9: "RELU",
    10: "GELU",
    11: "SILU",
    12: "SOFTMAX",
    13: "ATTENTION",
    14: "CROSS_ENTROPY",
    15: "MSE",
    16: "ADD",
    17: "MUL",
    18: "RESHAPE",
    19: "TRANSPOSE",
    20: "CONCAT",
    21: "CAST",
    22: "QUANTIZE",
    23: "DEQUANTIZE",
}

ATTR_TYPES = {
    0: "u64",
    1: "i64",
    2: "f64",
    3: "bool",
    4: "string",
    5: "tensor",
    6: "u64[]",
    7: "i64[]",
    8: "f64[]",
    9: "u32[]",
}

META_TYPES = {0: "u64", 1: "i64", 2: "f64", 3: "bool", 4: "string", 5: "bytes"}


# ---------------------------------------------------------------------------
# Checksums and small helpers
# ---------------------------------------------------------------------------


def _make_crc32c_table() -> Tuple[int, ...]:
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x82F63B78
            else:
                crc >>= 1
        table.append(crc & 0xFFFFFFFF)
    return tuple(table)


_CRC32C_TABLE = _make_crc32c_table()


def crc32c(data: Any) -> int:
    """Castagnoli CRC32C (test vector: ``crc32c(b"123456789") == 0xE3069283``)."""
    crc = 0xFFFFFFFF
    table = _CRC32C_TABLE
    for b in data:
        crc = table[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def crc32(data: Any) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def align8(x: int) -> int:
    return (x + 7) & ~7


def align64(x: int) -> int:
    return (x + 63) & ~63


def human_size(n: int) -> str:
    n = int(n)
    sign = "-" if n < 0 else ""
    n = abs(n)
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    if n < 1024:
        return f"{sign}{n} B"
    value = float(n)
    for unit in units[1:]:
        value /= 1024.0
        if value < 1024.0 or unit == units[-1]:
            if value >= 100:
                return f"{sign}{value:.0f} {unit}"
            if value >= 10:
                return f"{sign}{value:.1f} {unit}"
            return f"{sign}{value:.2f} {unit}"
    return f"{sign}{n} B"


def format_shape(shape: Sequence[int]) -> str:
    return "[" + ", ".join(str(int(d)) for d in shape) + "]"


def format_flags(value: int, names: Dict[int, str], width: int = 16) -> str:
    active = [name for bit, name in names.items() if value & (1 << bit)]
    unknown = value & ~sum(1 << b for b in names)
    if unknown:
        active.append(f"0x{unknown:x}")
    return ", ".join(active) if active else "-"


def safe_text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def _u16(buf: Any, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def _u32(buf: Any, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def _u64(buf: Any, off: int) -> int:
    return struct.unpack_from("<Q", buf, off)[0]


def _i32(buf: Any, off: int) -> int:
    return struct.unpack_from("<i", buf, off)[0]


def _i64(buf: Any, off: int) -> int:
    return struct.unpack_from("<q", buf, off)[0]


def _f32(buf: Any, off: int) -> float:
    return struct.unpack_from("<f", buf, off)[0]


def _f64(buf: Any, off: int) -> float:
    return struct.unpack_from("<d", buf, off)[0]


def _f16(buf: Any, off: int) -> float:
    return struct.unpack_from("<e", buf, off)[0]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class QbinError(ValueError):
    """Stable machine code + human message for any qbin read/validation error."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        section_id: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.section_id = section_id
        self.offset = offset

    def __str__(self) -> str:
        parts = [f"[{self.code}] {self.message}"]
        if self.section_id is not None:
            parts.append(f"section={self.section_id}")
        if self.offset is not None:
            parts.append(f"offset=0x{self.offset:x}")
        return " ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "section_id": self.section_id,
            "offset": self.offset,
        }


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Header:
    magic: bytes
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
    def version(self) -> str:
        return f"{self.version_major}.{self.version_minor}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "version_major": self.version_major,
            "version_minor": self.version_minor,
            "header_size": self.header_size,
            "section_count": self.section_count,
            "flags": self.flags,
            "flag_names": self.flag_names,
            "checksum_alg": self.checksum_alg,
            "header_crc32c": f"0x{self.header_crc32c:08x}",
            "directory_offset": self.directory_offset,
            "directory_size": self.directory_size,
            "directory_crc32c": f"0x{self.directory_crc32c:08x}",
            "file_size": self.file_size,
            "footer_offset": self.footer_offset,
            "created_unix": self.created_unix,
            "feature_bits": self.feature_bits,
            "feature_names": self.feature_names,
            "first_section_offset": self.first_section_offset,
        }

    @property
    def flag_names(self) -> List[str]:
        return [name for bit, name in HEADER_FLAG_NAMES.items() if self.flags & (1 << bit)]

    @property
    def feature_names(self) -> List[str]:
        return [name for bit, name in FEATURE_BIT_NAMES.items() if self.feature_bits & (1 << bit)]


@dataclass(frozen=True)
class Footer:
    footer_size: int
    checksum_alg: int
    directory_offset: int
    directory_size: int
    directory_crc32c: int
    footer_crc32c: int
    file_size: int
    file_crc32c: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "footer_size": self.footer_size,
            "checksum_alg": self.checksum_alg,
            "directory_offset": self.directory_offset,
            "directory_size": self.directory_size,
            "directory_crc32c": f"0x{self.directory_crc32c:08x}",
            "footer_crc32c": f"0x{self.footer_crc32c:08x}",
            "file_size": self.file_size,
            "file_crc32c": f"0x{self.file_crc32c:08x}",
        }


@dataclass(frozen=True)
class SectionEntry:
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

    @property
    def name(self) -> str:
        return SECTION_NAMES.get(self.id, f"Unknown({self.id})")

    @property
    def known(self) -> bool:
        return self.id in SECTION_NAMES

    @property
    def kind_name(self) -> str:
        return SECTION_KINDS.get(self.kind, f"kind-{self.kind}")

    @property
    def required(self) -> bool:
        return bool(self.flags & 1)

    @property
    def blob(self) -> bool:
        return bool(self.flags & 2)

    @property
    def flag_names(self) -> List[str]:
        return [name for bit, name in SECTION_FLAG_NAMES.items() if self.flags & (1 << bit)]

    @property
    def has_valid_checksums(self) -> bool:
        return self.known

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "kind_name": self.kind_name,
            "flags": self.flags,
            "flag_names": self.flag_names,
            "offset": self.offset,
            "offset_hex": f"0x{self.offset:x}",
            "size": self.size,
            "size_human": human_size(self.size),
            "count": self.count,
            "crc32c": f"0x{self.crc32c:08x}",
            "crc32": f"0x{self.crc32:08x}",
            "alignment": self.alignment,
            "payload_version": self.payload_version,
        }


@dataclass
class MetaEntry:
    key: str
    key_raw: bytes
    value_type: int
    type_name: str
    value: Any
    raw_a: int
    raw_b: int

    @property
    def display(self) -> str:
        if self.value_type == 5 and isinstance(self.value, (bytes, bytearray)):
            data = bytes(self.value)
            head = data[:24].hex(" ")
            suffix = "…" if len(data) > 24 else ""
            return f"<{len(data)} bytes: {head}{suffix}>"
        if self.value_type == 2 and isinstance(self.value, float):
            return repr(self.value)
        return str(self.value)

    def to_dict(self) -> Dict[str, Any]:
        value = self.value
        if isinstance(value, (bytes, bytearray)):
            value = bytes(value).hex()
        return {
            "key": self.key,
            "type": self.type_name,
            "value": value,
            "display": self.display,
        }


@dataclass
class TensorInfo:
    index: int
    name: str
    dtype_code: int
    dtype_name: str
    layout_code: int
    layout: str
    rank: int
    dims: Tuple[int, ...]
    num_elements: int
    quant_scheme: int
    quant_name: str
    quant_axis: int
    quant_group_size: int
    flags: int
    flag_names: List[str]
    data_offset: int
    data_size: int
    scales_offset: int
    zero_points_offset: int
    scale_count: int
    zero_point_count: int
    data_crc32c: int

    @property
    def shape(self) -> Tuple[int, ...]:
        return self.dims[: self.rank]

    @property
    def shape_text(self) -> str:
        return format_shape(self.shape)

    @property
    def is_quantized(self) -> bool:
        return self.quant_scheme != 0

    @property
    def element_bytes(self) -> float:
        if self.dtype_code == 4:
            return 0.5
        return float(DTYPES[self.dtype_code][1])

    @property
    def quant_label(self) -> str:
        if not self.is_quantized:
            return "none"
        label = self.quant_name
        if self.quant_scheme in (2, 3):
            label += f" axis={self.quant_axis}"
        if self.quant_scheme == 3:
            label += f" group={self.quant_group_size}"
        return label

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "dtype": self.dtype_name,
            "layout": self.layout,
            "rank": self.rank,
            "shape": list(self.shape),
            "elements": self.num_elements,
            "quant_scheme": self.quant_name,
            "quant_axis": self.quant_axis,
            "quant_group_size": self.quant_group_size,
            "quant_label": self.quant_label,
            "flags": self.flag_names,
            "data_offset": self.data_offset,
            "data_size": self.data_size,
            "data_size_human": human_size(self.data_size),
            "scales_offset": self.scales_offset,
            "scale_count": self.scale_count,
            "zero_points_offset": self.zero_points_offset,
            "zero_point_count": self.zero_point_count,
            "data_crc32c": f"0x{self.data_crc32c:08x}",
        }


@dataclass
class TensorStats:
    name: str
    total_elements: int
    sampled_elements: int
    finite_elements: int
    nan_count: int
    inf_count: int
    zero_count: int
    mean: Optional[float]
    std: Optional[float]
    minimum: Optional[float]
    maximum: Optional[float]
    abs_max: Optional[float]
    histogram: List[Dict[str, Any]] = field(default_factory=list)
    scale_min: Optional[float] = None
    scale_max: Optional[float] = None

    @property
    def sample_fraction(self) -> float:
        if self.total_elements <= 0:
            return 0.0
        return self.sampled_elements / float(self.total_elements)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "total_elements": self.total_elements,
            "sampled_elements": self.sampled_elements,
            "finite_elements": self.finite_elements,
            "nan_count": self.nan_count,
            "inf_count": self.inf_count,
            "zero_count": self.zero_count,
            "mean": self.mean,
            "std": self.std,
            "min": self.minimum,
            "max": self.maximum,
            "abs_max": self.abs_max,
            "histogram": self.histogram,
            "scale_min": self.scale_min,
            "scale_max": self.scale_max,
        }


@dataclass
class GraphAttr:
    key: str
    value_type: int
    type_name: str
    value: Any
    raw_a: int
    raw_b: int

    @property
    def display(self) -> str:
        if self.type_name == "string":
            return str(self.value)
        if self.type_name == "tensor":
            return f"tensor #{self.value}"
        if self.value_type in (6, 7, 8, 9):
            if isinstance(self.value, list):
                shown = ", ".join(str(x) for x in self.value[:16])
                if len(self.value) > 16:
                    shown += ", …"
                return f"[{shown}]"
            return str(self.value)
        if self.type_name == "f64":
            return repr(self.value)
        return str(self.value)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "type": self.type_name,
            "value": self.value,
            "display": self.display,
        }


@dataclass
class GraphNode:
    id: int
    name: str
    op: int
    op_name: str
    flags: int
    in_edge_off: int
    in_edge_count: int
    output_count: int
    attr_off: int
    attr_count: int
    attributes: List[GraphAttr] = field(default_factory=list)
    incoming: List["GraphEdge"] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "op": self.op,
            "op_name": self.op_name,
            "flags": self.flags,
            "in_edge_count": self.in_edge_count,
            "output_count": self.output_count,
            "attributes": [a.to_dict() for a in self.attributes],
        }


@dataclass
class GraphEdge:
    index: int
    src_node: int
    src_slot: int
    dst_node: int
    dst_slot: int
    flags: int
    src_name: str = ""
    dst_name: str = ""

    @property
    def label(self) -> str:
        return f"#{self.src_node}:{self.src_slot} {self.src_name} -> #{self.dst_node}:{self.dst_slot} {self.dst_name}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "src_node": self.src_node,
            "src_slot": self.src_slot,
            "dst_node": self.dst_node,
            "dst_slot": self.dst_slot,
            "src_name": self.src_name,
            "dst_name": self.dst_name,
            "flags": self.flags,
        }


@dataclass
class GraphMeta:
    version: int
    flags: int
    node_count: int
    edge_count: int
    attr_count: int
    attr_data_size: int
    input_count: int
    output_count: int

    @property
    def topologically_sorted(self) -> bool:
        return bool(self.flags & 1)

    @property
    def has_dynamic_shapes(self) -> bool:
        return bool(self.flags & 2)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "flags": self.flags,
            "topologically_sorted": self.topologically_sorted,
            "has_dynamic_shapes": self.has_dynamic_shapes,
            "node_count": self.node_count,
            "edge_count": self.edge_count,
            "attr_count": self.attr_count,
            "attr_data_size": self.attr_data_size,
            "input_count": self.input_count,
            "output_count": self.output_count,
        }


@dataclass
class GraphData:
    meta: GraphMeta
    nodes: List[GraphNode]
    edges: List[GraphEdge]
    attrs: List[GraphAttr]

    def node_by_id(self, node_id: int) -> Optional[GraphNode]:
        if 0 <= node_id < len(self.nodes):
            return self.nodes[node_id]
        return None

    def edge_by_id(self, index: int) -> Optional[GraphEdge]:
        if 0 <= index < len(self.edges):
            return self.edges[index]
        return None


@dataclass
class SearchHit:
    kind: str
    key: Any
    label: str
    score: int
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "key": self.key,
            "label": self.label,
            "score": self.score,
            "detail": self.detail,
        }


# ---------------------------------------------------------------------------
# Main reader
# ---------------------------------------------------------------------------


class QbinReader:
    """Read-only, validating view of one ``.qbin`` bank."""

    def __init__(
        self,
        path: os.PathLike[str] | str,
        *,
        verify_checksums: bool = True,
        verify_tensor_data: bool = False,
        strict: bool = True,
    ) -> None:
        self.path = Path(path)
        self.verify_checksums = bool(verify_checksums)
        self.verify_tensor_data = bool(verify_tensor_data)
        self.strict = bool(strict)
        self._fh: Any = None
        self._mm: Optional[mmap.mmap] = None
        self._data: Any = b""
        self._file_size: int = 0
        self.header: Header
        self.footer: Footer
        self.sections: List[SectionEntry] = []
        self._sections_by_id: Dict[int, SectionEntry] = {}
        self.strings: List[bytes] = []
        self._string_data_abs: int = 0
        self._string_data_size: int = 0
        self.metadata: List[MetaEntry] = []
        self._meta_by_key: Dict[str, MetaEntry] = {}
        self.tensors: List[TensorInfo] = []
        self._tensors_by_name: Dict[str, TensorInfo] = {}
        self.graph: Optional[GraphData] = None
        self.tokenizer: Optional[Dict[str, Any]] = None
        self.index: Optional[Dict[str, Any]] = None
        self._stats_cache: Dict[str, TensorStats] = {}
        try:
            self._open()
        except QbinError:
            self.close()
            raise
        except Exception as exc:  # pragma: no cover - defensive conversion
            self.close()
            raise QbinError("io_error", f"failed to read {self.path}: {exc}") from exc

    # -- lifecycle ---------------------------------------------------------

    @classmethod
    def open(
        cls,
        path: os.PathLike[str] | str,
        *,
        verify_checksums: bool = True,
        verify_tensor_data: bool = False,
        strict: bool = True,
    ) -> "QbinReader":
        return cls(
            path,
            verify_checksums=verify_checksums,
            verify_tensor_data=verify_tensor_data,
            strict=strict,
        )

    def close(self) -> None:
        mm = self._mm
        self._mm = None
        if mm is not None:
            try:
                mm.close()
            except Exception:
                pass
        fh = self._fh
        self._fh = None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass
        self._data = b""

    def __enter__(self) -> "QbinReader":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    # -- low level slicing -------------------------------------------------

    def _slice(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0:
            raise QbinError("bad_section_bounds", "negative offset or length", offset=offset)
        if offset + length > self._file_size:
            raise QbinError(
                "bad_section_bounds",
                f"read [{offset}, {offset + length}) exceeds file size {self._file_size}",
                offset=offset,
            )
        return bytes(self._data[offset : offset + length])

    def _require_bytes(self, offset: int, length: int, code: str, what: str) -> bytes:
        if offset < 0 or length < 0 or offset + length > self._file_size:
            raise QbinError(code, f"{what} out of bounds", offset=offset)
        return self._slice(offset, length)

    # -- opening / validation ---------------------------------------------

    def _open(self) -> None:
        if not self.path.exists():
            raise QbinError("io_error", f"file not found: {self.path}")
        if not self.path.is_file():
            raise QbinError("io_error", f"not a regular file: {self.path}")
        try:
            size = self.path.stat().st_size
        except OSError as exc:
            raise QbinError("io_error", f"cannot stat {self.path}: {exc}") from exc
        if size < 8:
            raise QbinError("truncated", f"file is too small ({size} bytes) to contain a qbin header")
        try:
            with open(self.path, "rb") as fh:
                first = fh.read(8)
        except OSError as exc:
            raise QbinError("io_error", f"cannot open {self.path}: {exc}") from exc
        if first in (LEGACY_V1_MAGIC, LEGACY_V11_MAGIC):
            version = "v1" if first == LEGACY_V1_MAGIC else "v1.1"
            raise QbinError(
                "legacy_v1",
                f"legacy qbin {version} file is not supported by the v2 reader; "
                "migrate it with the v1-to-v2 migration procedure (docs/spec/migration-v1-to-v2.md)",
            )
        if first != MAGIC:
            raise QbinError("bad_magic", f"not a qbin v2 file (magic={first!r})")
        if size < HEADER_SIZE + FOOTER_SIZE:
            raise QbinError("truncated", f"file is too small ({size} bytes); minimum is 192")
        self._file_size = size
        try:
            self._fh = open(self.path, "rb")
            self._mm = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
            self._data = self._mm
        except OSError as exc:
            raise QbinError("io_error", f"cannot map {self.path}: {exc}") from exc

        self._parse_header(size)
        self._parse_footer()
        self._parse_directory()
        self._parse_strings()
        self._parse_metadata()
        self._parse_tensors()
        self._parse_graph()
        self._parse_optional_configs()

    def _parse_header(self, actual_size: int) -> None:
        buf = self._slice(0, HEADER_SIZE)
        magic = buf[0:8]
        if magic != MAGIC:
            raise QbinError("bad_magic", "header magic mismatch", offset=0)
        major = _u16(buf, 8)
        minor = _u16(buf, 10)
        header_size = _u32(buf, 12)
        section_count = _u32(buf, 16)
        flags = _u32(buf, 20)
        checksum_alg = _u32(buf, 24)
        header_crc = _u32(buf, 28)
        dir_offset = _u64(buf, 32)
        dir_size = _u64(buf, 40)
        dir_crc = _u32(buf, 48)
        file_size = _u64(buf, 56)
        footer_offset = _u64(buf, 64)
        created_unix = _u64(buf, 72)
        feature_bits = _u64(buf, 80)
        first_section_offset = _u64(buf, 88)

        if major != 2:
            raise QbinError("unsupported_version", f"unsupported qbin major version {major}")
        if minor != 0:
            if self.strict:
                raise QbinError(
                    "unsupported_version",
                    f"unsupported qbin version {major}.{minor}; strict mode supports 2.0 only",
                )
            if flags & ~0xF:
                raise QbinError("unsupported_feature", f"unknown header flags 0x{flags:x} for minor {minor}")
        if header_size != HEADER_SIZE:
            raise QbinError("bad_record_size", f"header_size is {header_size}, expected 128")
        if section_count > MAX_SECTIONS:
            raise QbinError("limit_exceeded", f"section_count {section_count} exceeds {MAX_SECTIONS}")
        if checksum_alg != 1:
            raise QbinError("unsupported_feature", f"unsupported checksum algorithm {checksum_alg}")
        if flags & ~0xF:
            raise QbinError("unsupported_feature", f"unknown header flags 0x{flags:x}")
        if not (flags & 1):
            raise QbinError("unsupported_feature", "header LE flag is not set")
        if not (flags & 2):
            raise QbinError("unsupported_feature", "header ZERO_COPY_CLEAN flag is not set")
        if feature_bits & ~0xFF:
            raise QbinError("unsupported_feature", f"reserved feature bits set: 0x{feature_bits:x}")
        if dir_offset != HEADER_SIZE:
            raise QbinError("bad_directory_crc", f"directory_offset is {dir_offset}, expected 128")
        if dir_size != section_count * DIR_ENTRY_SIZE:
            raise QbinError(
                "bad_record_size",
                f"directory_size {dir_size} != section_count*64 ({section_count * DIR_ENTRY_SIZE})",
            )
        if file_size != actual_size:
            raise QbinError("truncated", f"header file_size {file_size} != actual size {actual_size}")
        if footer_offset + FOOTER_SIZE != file_size:
            raise QbinError("bad_footer", f"footer_offset {footer_offset} does not match file_size {file_size}")
        if footer_offset < HEADER_SIZE + dir_size:
            raise QbinError("bad_footer", "footer overlaps header/directory")
        expected_first = align64(HEADER_SIZE + dir_size)
        if first_section_offset != expected_first:
            raise QbinError(
                "bad_section_bounds",
                f"first_section_offset {first_section_offset} != align64(128+directory_size) ({expected_first})",
            )
        if first_section_offset > footer_offset:
            raise QbinError("bad_section_bounds", "first_section_offset is beyond footer")

        if self.verify_checksums:
            check_buf = bytearray(buf)
            check_buf[28:32] = b"\x00\x00\x00\x00"
            computed = crc32c(check_buf)
            if computed != header_crc:
                raise QbinError(
                    "bad_header_crc",
                    f"header CRC32C mismatch: stored 0x{header_crc:08x}, computed 0x{computed:08x}",
                    offset=28,
                )

        self.header = Header(
            magic=magic,
            version_major=major,
            version_minor=minor,
            header_size=header_size,
            section_count=section_count,
            flags=flags,
            checksum_alg=checksum_alg,
            header_crc32c=header_crc,
            directory_offset=dir_offset,
            directory_size=dir_size,
            directory_crc32c=dir_crc,
            file_size=file_size,
            footer_offset=footer_offset,
            created_unix=created_unix,
            feature_bits=feature_bits,
            first_section_offset=first_section_offset,
        )

    def _parse_footer(self) -> None:
        buf = self._slice(self.header.footer_offset, FOOTER_SIZE)
        if buf[0:8] != FOOTER_MAGIC:
            raise QbinError("bad_footer", "footer magic mismatch", offset=self.header.footer_offset)
        if buf[56:64] != END_MAGIC:
            raise QbinError("bad_footer", "footer end magic mismatch", offset=self.header.footer_offset + 56)
        footer_size = _u32(buf, 8)
        checksum_alg = _u32(buf, 12)
        dir_offset = _u64(buf, 16)
        dir_size = _u64(buf, 24)
        dir_crc = _u32(buf, 32)
        footer_crc = _u32(buf, 36)
        file_size = _u64(buf, 40)
        file_crc = _u32(buf, 44)
        if footer_size != FOOTER_SIZE:
            raise QbinError("bad_footer", f"footer_size is {footer_size}, expected 64")
        if checksum_alg != 1:
            raise QbinError("unsupported_feature", f"unsupported footer checksum algorithm {checksum_alg}")
        if (
            dir_offset != self.header.directory_offset
            or dir_size != self.header.directory_size
            or dir_crc != self.header.directory_crc32c
            or file_size != self.header.file_size
        ):
            raise QbinError("bad_footer", "footer copies do not match header")
        if self.verify_checksums:
            check_buf = bytearray(buf)
            check_buf[36:40] = b"\x00\x00\x00\x00"
            computed = crc32c(check_buf)
            if computed != footer_crc:
                raise QbinError(
                    "bad_footer",
                    f"footer CRC32C mismatch: stored 0x{footer_crc:08x}, computed 0x{computed:08x}",
                    offset=self.header.footer_offset + 36,
                )
            computed_file = crc32c(self._data[0 : self.header.footer_offset])
            if computed_file != file_crc:
                raise QbinError(
                    "bad_file_crc",
                    f"file CRC32C mismatch: stored 0x{file_crc:08x}, computed 0x{computed_file:08x}",
                )
        self.footer = Footer(
            footer_size=footer_size,
            checksum_alg=checksum_alg,
            directory_offset=dir_offset,
            directory_size=dir_size,
            directory_crc32c=dir_crc,
            footer_crc32c=footer_crc,
            file_size=file_size,
            file_crc32c=file_crc,
        )

    def _parse_directory(self) -> None:
        h = self.header
        if self.verify_checksums:
            directory_bytes = self._slice(h.directory_offset, h.directory_size)
            computed = crc32c(directory_bytes)
            if computed != h.directory_crc32c:
                raise QbinError(
                    "bad_directory_crc",
                    f"directory CRC32C mismatch: stored 0x{h.directory_crc32c:08x}, computed 0x{computed:08x}",
                    offset=h.directory_offset,
                )
        entries: List[SectionEntry] = []
        seen_ids: set[int] = set()
        prev_end = h.first_section_offset
        for i in range(h.section_count):
            base = h.directory_offset + i * DIR_ENTRY_SIZE
            buf = self._slice(base, DIR_ENTRY_SIZE)
            sid = _u32(buf, 0)
            kind = _u16(buf, 4)
            flags = _u16(buf, 6)
            offset = _u64(buf, 8)
            size = _u64(buf, 16)
            count = _u64(buf, 24)
            crc_c = _u32(buf, 32)
            crc_i = _u32(buf, 36)
            alignment = _u32(buf, 40)
            payload_version = _u32(buf, 44)

            if sid in seen_ids:
                raise QbinError("duplicate_section", f"duplicate section id {sid}", section_id=sid)
            seen_ids.add(sid)
            if flags & ~0x3:
                raise QbinError("bad_directory", f"section {sid} has reserved flags 0x{flags:x}", section_id=sid)
            if flags & 0x4:
                raise QbinError("bad_directory", f"section {sid} is compressed (reserved)", section_id=sid)
            if alignment < 64 or alignment > MAX_ALIGNMENT or (alignment & (alignment - 1)) != 0:
                raise QbinError(
                    "bad_directory",
                    f"section {sid} has invalid alignment {alignment}",
                    section_id=sid,
                )
            if offset % max(64, alignment) != 0:
                raise QbinError(
                    "misaligned_section",
                    f"section {sid} offset 0x{offset:x} is not aligned to {max(64, alignment)}",
                    section_id=sid,
                    offset=offset,
                )
            if offset < h.first_section_offset:
                raise QbinError(
                    "bad_section_bounds",
                    f"section {sid} offset 0x{offset:x} precedes first_section_offset 0x{h.first_section_offset:x}",
                    section_id=sid,
                    offset=offset,
                )
            if offset < prev_end:
                raise QbinError(
                    "section_overlap",
                    f"section {sid} at 0x{offset:x} overlaps previous section ending at 0x{prev_end:x}",
                    section_id=sid,
                    offset=offset,
                )
            if offset + size > h.footer_offset:
                raise QbinError(
                    "bad_section_bounds",
                    f"section {sid} [0x{offset:x}, 0x{offset + size:x}) exceeds footer offset 0x{h.footer_offset:x}",
                    section_id=sid,
                    offset=offset,
                )
            if sid in SECTION_NAMES:
                if kind != EXPECTED_KIND.get(sid):
                    raise QbinError(
                        "bad_directory",
                        f"section {sid} ({SECTION_NAMES[sid]}) has kind {kind}, expected {EXPECTED_KIND.get(sid)}",
                        section_id=sid,
                    )
                if payload_version != 1:
                    raise QbinError(
                        "unsupported_feature",
                        f"section {sid} payload_version {payload_version} is unsupported (expected 1)",
                        section_id=sid,
                    )
                if sid == 1 and count > (1 << 20):
                    raise QbinError("limit_exceeded", "metadata record count exceeds limit", section_id=sid)
                if sid == 2 and count > (1 << 24) - 1:
                    raise QbinError("limit_exceeded", "string pool count exceeds limit", section_id=sid)
                if sid == 32 and count > (1 << 24):
                    raise QbinError("limit_exceeded", "tensor count exceeds limit", section_id=sid)
            else:
                if kind == 0:
                    raise QbinError("bad_directory", f"unknown section {sid} has kind 0", section_id=sid)
                if flags & 1:
                    raise QbinError(
                        "unknown_required_section",
                        f"unknown required section id {sid} at offset 0x{offset:x}",
                        section_id=sid,
                        offset=offset,
                    )
                if payload_version != 1 and not self.strict:
                    raise QbinError(
                        "unsupported_feature",
                        f"unknown section {sid} has unsupported payload_version {payload_version}",
                        section_id=sid,
                    )

            entry = SectionEntry(
                id=sid,
                kind=kind,
                flags=flags,
                offset=offset,
                size=size,
                count=count,
                crc32c=crc_c,
                crc32=crc_i,
                alignment=alignment,
                payload_version=payload_version,
            )
            entries.append(entry)
            prev_end = offset + size

        self.sections = entries
        self._sections_by_id = {e.id: e for e in entries}

        # Verify required group presence and section checksums.
        for sid in (1, 2):
            if sid not in self._sections_by_id:
                raise QbinError(
                    "bad_directory",
                    f"required section {sid} ({SECTION_NAMES[sid]}) is missing",
                    section_id=sid,
                )

        if self.verify_checksums:
            for entry in entries:
                if not entry.known:
                    continue
                payload = self._slice(entry.offset, entry.size)
                computed_c = crc32c(payload)
                if computed_c != entry.crc32c:
                    raise QbinError(
                        "bad_section_crc",
                        f"section {entry.id} ({entry.name}) CRC32C mismatch: "
                        f"stored 0x{entry.crc32c:08x}, computed 0x{computed_c:08x}",
                        section_id=entry.id,
                        offset=entry.offset,
                    )
                computed_i = crc32(payload)
                if computed_i != entry.crc32:
                    raise QbinError(
                        "bad_section_crc",
                        f"section {entry.id} ({entry.name}) CRC32 mismatch: "
                        f"stored 0x{entry.crc32:08x}, computed 0x{computed_i:08x}",
                        section_id=entry.id,
                        offset=entry.offset,
                    )

    # -- section accessors ------------------------------------------------

    def section(self, section_id: int) -> Optional[SectionEntry]:
        return self._sections_by_id.get(section_id)

    def section_payload(self, section_id: int) -> bytes:
        entry = self.section(section_id)
        if entry is None:
            raise QbinError("bad_section_bounds", f"section {section_id} is not present", section_id=section_id)
        return self._slice(entry.offset, entry.size)

    def section_bytes(self, section_id: int, offset: int = 0, length: Optional[int] = None) -> bytes:
        entry = self.section(section_id)
        if entry is None:
            raise QbinError("bad_section_bounds", f"section {section_id} is not present", section_id=section_id)
        if offset < 0:
            raise QbinError("bad_section_bounds", "negative section byte offset", section_id=section_id)
        if offset > entry.size:
            return b""
        if length is None:
            length = entry.size - offset
        length = max(0, min(length, entry.size - offset))
        return self._slice(entry.offset + offset, length)

    def tensor_bytes(self, tensor: TensorInfo, offset: int = 0, length: Optional[int] = None) -> bytes:
        data_sec = self.section(33)
        if data_sec is None:
            return b""
        if offset < 0:
            raise QbinError("bad_tensor", "negative tensor byte offset")
        if offset >= tensor.data_size:
            return b""
        if length is None:
            length = tensor.data_size - offset
        length = max(0, min(length, tensor.data_size - offset))
        return self._slice(data_sec.offset + tensor.data_offset + offset, length)

    def string(self, index: int) -> str:
        if 0 <= index < len(self.strings):
            return safe_text(self.strings[index])
        return f"<string #{index} out of range>"

    def string_raw(self, index: int) -> bytes:
        if 0 <= index < len(self.strings):
            return self.strings[index]
        return b""

    def _check_string_id(self, sid: int, code: str, what: str) -> None:
        if sid < 0 or sid >= len(self.strings):
            raise QbinError(code, f"{what}: string id {sid} out of range [0, {len(self.strings)})")

    # -- strings -----------------------------------------------------------

    def _parse_strings(self) -> None:
        sec = self.section(2)
        assert sec is not None
        if sec.size < 40:
            raise QbinError("bad_string_pool", "string pool payload smaller than header", section_id=2)
        p = self._slice(sec.offset, sec.size)
        if p[0:4] != b"QSTR":
            raise QbinError("bad_string_pool", "string pool magic mismatch", section_id=2)
        version = _u16(p, 4)
        if version != 1:
            raise QbinError("bad_string_pool", f"unsupported string pool version {version}", section_id=2)
        count = _u32(p, 8)
        if count == 0:
            raise QbinError("bad_string_pool", "string pool count is 0 (ID 0 must be the empty string)", section_id=2)
        if count != sec.count:
            raise QbinError(
                "bad_string_pool",
                f"string pool header count {count} != section count {sec.count}",
                section_id=2,
            )
        offsets_off = _u64(p, 16)
        data_off = _u64(p, 24)
        data_size = _u64(p, 32)
        if offsets_off != 40:
            raise QbinError("bad_string_pool", f"offsets_off is {offsets_off}, expected 40", section_id=2)
        entries_end = 40 + count * 16
        if data_off != align8(entries_end):
            raise QbinError(
                "bad_string_pool",
                f"data_off {data_off} != align8(40 + count*16) ({align8(entries_end)})",
                section_id=2,
            )
        if data_off > sec.size or data_off + data_size > sec.size:
            raise QbinError("bad_string_pool", "string data extends past section size", section_id=2)
        if entries_end > sec.size:
            raise QbinError("bad_string_pool", "string entry table extends past section size", section_id=2)

        strings: List[bytes] = []
        prev: Optional[bytes] = None
        intervals: List[Tuple[int, int, int]] = []
        for i in range(count):
            base = 40 + i * 16
            off = _u64(p, base)
            slen = _u32(p, base + 8)
            stored_hash = _u32(p, base + 12)
            if off + slen > data_size:
                raise QbinError(
                    "bad_string_pool",
                    f"string #{i} region [{off}, {off + slen}) exceeds data_size {data_size}",
                    section_id=2,
                )
            raw = p[data_off + off : data_off + off + slen]
            if i == 0:
                if slen != 0 or off != 0 or stored_hash != 0:
                    raise QbinError("bad_string_pool", "string #0 must be empty with off=0 hash=0", section_id=2)
            else:
                if slen == 0:
                    raise QbinError("bad_string_pool", f"string #{i} is empty (duplicate empty string)", section_id=2)
                if stored_hash == 0:
                    raise QbinError("bad_string_pool", f"string #{i} has zero CRC32C hash", section_id=2)
            if self.verify_checksums or stored_hash:
                computed = crc32c(raw) if slen else 0
                if computed != stored_hash:
                    raise QbinError(
                        "bad_string_pool",
                        f"string #{i} CRC32C mismatch: stored 0x{stored_hash:08x}, computed 0x{computed:08x}",
                        section_id=2,
                    )
            if prev is not None and not (prev < raw):
                raise QbinError(
                    "bad_string_pool",
                    f"strings are not strictly ascending/unique at entry #{i}",
                    section_id=2,
                )
            prev = raw
            strings.append(raw)
            if slen > 0:
                intervals.append((off, off + slen, i))

        intervals.sort()
        for idx in range(1, len(intervals)):
            prev_start, prev_end, prev_id = intervals[idx - 1]
            start, end, sid = intervals[idx]
            if start < prev_end:
                raise QbinError(
                    "bad_string_pool",
                    f"string #{sid} data overlaps string #{prev_id}",
                    section_id=2,
                )

        self.strings = strings
        self._string_data_abs = sec.offset + data_off
        self._string_data_size = data_size

    # -- metadata ----------------------------------------------------------

    def _parse_metadata(self) -> None:
        sec = self.section(1)
        assert sec is not None
        expected_size = sec.count * 32
        if sec.size != expected_size:
            raise QbinError(
                "bad_meta",
                f"metadata section size {sec.size} != count*32 ({expected_size})",
                section_id=1,
            )
        p = self._slice(sec.offset, sec.size)
        entries: List[MetaEntry] = []
        prev_key: Optional[bytes] = None
        for i in range(sec.count):
            base = i * 32
            key_id = _u32(p, base)
            vtype = p[base + 4]
            value_a = _u64(p, base + 8)
            value_b = _u32(p, base + 16)
            self._check_string_id(key_id, "bad_meta", f"meta record #{i} key")
            key_raw = self.strings[key_id]
            key = safe_text(key_raw)
            if prev_key is not None and not (prev_key < key_raw):
                raise QbinError("bad_meta", f"metadata keys not strictly sorted/unique at record #{i}", section_id=1)
            prev_key = key_raw
            if vtype not in META_TYPES:
                raise QbinError("bad_meta", f"meta '{key}' has unknown value_type {vtype}", section_id=1)
            if vtype == 0:
                value: Any = value_a
            elif vtype == 1:
                value = struct.unpack("<q", struct.pack("<Q", value_a))[0]
            elif vtype == 2:
                value = struct.unpack("<d", struct.pack("<Q", value_a))[0]
            elif vtype == 3:
                if value_a not in (0, 1):
                    raise QbinError("bad_meta", f"meta '{key}' bool value is {value_a}", section_id=1)
                value = bool(value_a)
            elif vtype == 4:
                self._check_string_id(value_a, "bad_meta", f"meta '{key}' string value")
                value = safe_text(self.strings[value_a])
            else:  # bytes
                if value_b > (1 << 24):
                    raise QbinError("bad_meta", f"meta '{key}' byte length exceeds 2^24", section_id=1)
                if value_a == 0 and value_b == 0:
                    value = b""
                elif self._string_data_abs <= value_a and value_a + value_b <= self._string_data_abs + self._string_data_size:
                    value = self._slice(value_a, value_b)
                else:
                    raise QbinError(
                        "bad_meta",
                        f"meta '{key}' bytes [{value_a}, {value_a + value_b}) outside string data blob",
                        section_id=1,
                    )
            entries.append(
                MetaEntry(
                    key=key,
                    key_raw=key_raw,
                    value_type=vtype,
                    type_name=META_TYPES[vtype],
                    value=value,
                    raw_a=value_a,
                    raw_b=value_b,
                )
            )
        self.metadata = entries
        self._meta_by_key = {e.key: e for e in entries}

    def meta(self, key: str, default: Any = None) -> Any:
        entry = self._meta_by_key.get(key)
        if entry is None:
            return default
        return entry.value

    @property
    def model_name(self) -> str:
        name = self.meta("model.name")
        if isinstance(name, str) and name:
            return name
        return self.path.name

    # -- tensors -----------------------------------------------------------

    def _parse_tensors(self) -> None:
        sec = self.section(32)
        data_sec = self.section(33)
        if sec is None:
            if data_sec is not None:
                # Orphan tensor data is legal to skip, but note it in sections.
                self.tensors = []
            return
        if data_sec is None:
            raise QbinError("bad_tensor", "TensorDirectory present without TensorData section", section_id=32)
        if sec.size < 32:
            raise QbinError("bad_tensor", "tensor directory smaller than its header", section_id=32)
        p = self._slice(sec.offset, min(sec.size, 32))
        if p[0:4] != b"QTEN":
            raise QbinError("bad_tensor", "tensor directory magic mismatch", section_id=32)
        version = _u16(p, 4)
        if version != 1:
            raise QbinError("bad_tensor", f"unsupported tensor directory version {version}", section_id=32)
        tensor_count = _u32(p, 8)
        descriptor_size = _u32(p, 12)
        data_section_size = _u64(p, 16)
        if descriptor_size != 128:
            raise QbinError("bad_record_size", f"tensor descriptor_size is {descriptor_size}, expected 128", section_id=32)
        if tensor_count != sec.count:
            raise QbinError(
                "bad_tensor",
                f"tensor directory tensor_count {tensor_count} != section count {sec.count}",
                section_id=32,
            )
        if data_section_size != data_sec.size:
            raise QbinError(
                "bad_tensor",
                f"tensor data_section_size {data_section_size} != TensorData size {data_sec.size}",
                section_id=32,
            )
        expected_dir_size = 32 + tensor_count * 128
        if sec.size != expected_dir_size:
            raise QbinError(
                "bad_tensor",
                f"tensor directory size {sec.size} != 32 + count*128 ({expected_dir_size})",
                section_id=32,
            )
        p = self._slice(sec.offset, sec.size)
        tensors: List[TensorInfo] = []
        names: set[str] = set()
        regions: List[Tuple[int, int, str, str]] = []
        data_base = data_sec.offset
        for i in range(tensor_count):
            base = 32 + i * 128
            name_id = _u32(p, base)
            self._check_string_id(name_id, "bad_tensor", f"tensor #{i} name")
            name_bytes = self.strings[name_id]
            name = safe_text(name_bytes)
            if not name_bytes:
                raise QbinError("bad_tensor", f"tensor #{i} has an empty name", section_id=32)
            if name in names:
                raise QbinError("bad_tensor", f"duplicate tensor name '{name}'", section_id=32)
            names.add(name)
            dtype_code = _u16(p, base + 4)
            layout_code = _u16(p, base + 6)
            rank = p[base + 8]
            quant_scheme = p[base + 9]
            quant_axis = p[base + 10]
            flags = p[base + 11]
            group_size = p[base + 12]
            if dtype_code not in DTYPES:
                raise QbinError("bad_tensor", f"tensor '{name}' has invalid dtype code {dtype_code}", section_id=32)
            if layout_code not in (0, 1):
                raise QbinError("bad_tensor", f"tensor '{name}' has invalid layout {layout_code}", section_id=32)
            if rank < 1 or rank > 8:
                raise QbinError("bad_tensor", f"tensor '{name}' has invalid rank {rank}", section_id=32)
            dims_all = struct.unpack_from("<8Q", p, base + 16)
            for di in range(8):
                if di < rank and dims_all[di] == 0:
                    raise QbinError("bad_tensor", f"tensor '{name}' has zero dimension {di}", section_id=32)
                if di >= rank and dims_all[di] != 0:
                    raise QbinError("bad_tensor", f"tensor '{name}' has nonzero padding dimension {di}", section_id=32)
            shape = tuple(dims_all[:rank])
            elements = 1
            for d in shape:
                elements *= d
                if elements > (1 << 48):
                    raise QbinError("limit_exceeded", f"tensor '{name}' element count exceeds 2^48", section_id=32)
            dtype_name = DTYPES[dtype_code][0]
            if dtype_code == 4:
                expected_data_size = (elements + 1) // 2
            else:
                expected_data_size = elements * DTYPES[dtype_code][1]

            data_offset = _u64(p, base + 80)
            data_size = _u64(p, base + 88)
            scales_offset = _u64(p, base + 96)
            zp_offset = _u64(p, base + 104)
            scale_count = _u32(p, base + 112)
            zp_count = _u32(p, base + 116)
            data_crc = _u32(p, base + 120)

            if data_size != expected_data_size:
                raise QbinError(
                    "bad_tensor",
                    f"tensor '{name}' data_size {data_size} != expected {expected_data_size} for {dtype_name} {format_shape(shape)}",
                    section_id=32,
                )
            if quant_scheme not in QUANT_SCHEMES:
                raise QbinError("bad_quant", f"tensor '{name}' has invalid quant_scheme {quant_scheme}", section_id=32)
            if dtype_code in (3, 4):
                if quant_scheme == 0:
                    raise QbinError("bad_quant", f"quantized tensor '{name}' ({dtype_name}) has scheme none", section_id=32)
                if quant_scheme == 1:
                    expected_scales = 1
                    if quant_axis != 0:
                        # Axis is ignored for per-tensor; writers SHOULD write 0, accept.
                        pass
                elif quant_scheme == 2:
                    if quant_axis >= rank:
                        raise QbinError("bad_quant", f"tensor '{name}' quant_axis {quant_axis} >= rank {rank}", section_id=32)
                    expected_scales = shape[quant_axis]
                else:
                    if quant_axis != rank - 1:
                        raise QbinError(
                            "bad_quant",
                            f"tensor '{name}' per-group quant_axis {quant_axis} must equal rank-1 ({rank - 1})",
                            section_id=32,
                        )
                    if group_size < 16 or group_size > 1024 or (group_size & (group_size - 1)) != 0:
                        raise QbinError("bad_quant", f"tensor '{name}' has invalid quant_group_size {group_size}", section_id=32)
                    last = shape[rank - 1]
                    expected_scales = (last + group_size - 1) // group_size
                if scale_count != expected_scales:
                    raise QbinError(
                        "bad_quant",
                        f"tensor '{name}' scale_count {scale_count} != expected {expected_scales}",
                        section_id=32,
                    )
                if zp_count != scale_count:
                    raise QbinError(
                        "bad_quant",
                        f"tensor '{name}' zero_point_count {zp_count} != scale_count {scale_count}",
                        section_id=32,
                    )
                if not (flags & 4):
                    raise QbinError("bad_quant", f"tensor '{name}' is quantized but lacks has_zero_points flag", section_id=32)
                if scales_offset == 0 or zp_offset == 0:
                    raise QbinError("bad_quant", f"tensor '{name}' quantized offsets must be nonzero", section_id=32)
            else:
                if quant_scheme != 0:
                    raise QbinError(
                        "bad_quant",
                        f"tensor '{name}' dtype {dtype_name} must have quant_scheme 0, got {quant_scheme}",
                        section_id=32,
                    )
                if scale_count != 0 or zp_count != 0:
                    raise QbinError("bad_quant", f"tensor '{name}' unquantized but has scales/zero-points", section_id=32)
                if scales_offset != 0 or zp_offset != 0:
                    raise QbinError("bad_quant", f"tensor '{name}' unquantized but has nonzero scale/zero-point offsets", section_id=32)

            if data_offset % 64 != 0:
                raise QbinError("misaligned_section", f"tensor '{name}' data_offset {data_offset} is not 64-byte aligned", section_id=32)
            regions_here: List[Tuple[int, int, str]] = []
            if data_offset + data_size > data_sec.size:
                raise QbinError(
                    "bad_tensor",
                    f"tensor '{name}' data region [{data_offset}, {data_offset + data_size}) outside TensorData ({data_sec.size})",
                    section_id=32,
                )
            regions_here.append((data_offset, data_offset + data_size, "data"))
            scale_bytes = scale_count * 4
            zp_bytes = zp_count * 4
            if scale_count > 0:
                if scales_offset % 64 != 0:
                    raise QbinError("misaligned_section", f"tensor '{name}' scales_offset is not 64-byte aligned", section_id=32)
                if scales_offset + scale_bytes > data_sec.size:
                    raise QbinError("bad_quant", f"tensor '{name}' scales region outside TensorData", section_id=32)
                regions_here.append((scales_offset, scales_offset + scale_bytes, "scales"))
            if zp_count > 0:
                if zp_offset % 64 != 0:
                    raise QbinError("misaligned_section", f"tensor '{name}' zero_points_offset is not 64-byte aligned", section_id=32)
                if zp_offset + zp_bytes > data_sec.size:
                    raise QbinError("bad_quant", f"tensor '{name}' zero-points region outside TensorData", section_id=32)
                regions_here.append((zp_offset, zp_offset + zp_bytes, "zero_points"))
            regions_here.sort()
            for ri in range(1, len(regions_here)):
                if regions_here[ri][0] < regions_here[ri - 1][1]:
                    raise QbinError(
                        "bad_tensor",
                        f"tensor '{name}' {regions_here[ri][2]} overlaps {regions_here[ri - 1][2]}",
                        section_id=32,
                    )
            for start, end, kind in regions_here:
                regions.append((start, end, name, kind))

            info = TensorInfo(
                index=i,
                name=name,
                dtype_code=dtype_code,
                dtype_name=dtype_name,
                layout_code=layout_code,
                layout="row-major" if layout_code == 0 else "column-major",
                rank=rank,
                dims=shape,
                num_elements=elements,
                quant_scheme=quant_scheme,
                quant_name=QUANT_SCHEMES[quant_scheme],
                quant_axis=quant_axis,
                quant_group_size=group_size,
                flags=flags,
                flag_names=[n for bit, n in TENSOR_FLAG_NAMES.items() if flags & (1 << bit)],
                data_offset=data_offset,
                data_size=data_size,
                scales_offset=scales_offset,
                zero_points_offset=zp_offset,
                scale_count=scale_count,
                zero_point_count=zp_count,
                data_crc32c=data_crc,
            )
            tensors.append(info)

            if self.verify_tensor_data:
                payload = self._slice(data_base + data_offset, data_size)
                computed = crc32c(payload)
                if computed != data_crc:
                    raise QbinError(
                        "bad_tensor",
                        f"tensor '{name}' data CRC32C mismatch: stored 0x{data_crc:08x}, computed 0x{computed:08x}",
                        section_id=32,
                    )
            if self.verify_checksums and quant_scheme != 0:
                self._validate_quant_params(info, data_base)

        # Cross-tensor region overlap check.
        regions.sort()
        for ri in range(1, len(regions)):
            prev_start, prev_end, prev_name, prev_kind = regions[ri - 1]
            start, end, name, kind = regions[ri]
            if start < prev_end:
                raise QbinError(
                    "bad_tensor",
                    f"tensor '{name}' {kind} region overlaps tensor '{prev_name}' {prev_kind}",
                    section_id=32,
                )
        self.tensors = tensors
        self._tensors_by_name = {t.name: t for t in tensors}

    def _validate_quant_params(self, info: TensorInfo, data_base: int) -> None:
        scale_off = data_base + info.scales_offset
        for i in range(info.scale_count):
            value = _f32(self._data, scale_off + i * 4)
            if not math.isfinite(value) or value <= 0.0:
                raise QbinError(
                    "bad_quant",
                    f"tensor '{info.name}' scale #{i} is invalid ({value!r})",
                    section_id=32,
                )
        zp_off = data_base + info.zero_points_offset
        low, high = ((-8, 7) if info.dtype_code == 4 else (-128, 127))
        for i in range(info.zero_point_count):
            value = _i32(self._data, zp_off + i * 4)
            if value < low or value > high:
                raise QbinError(
                    "bad_quant",
                    f"tensor '{info.name}' zero point #{i} ({value}) outside [{low}, {high}]",
                    section_id=32,
                )

    def tensor(self, name: str) -> Optional[TensorInfo]:
        return self._tensors_by_name.get(name)

    def _axis_coord(self, info: TensorInfo, index: int, axis: int) -> int:
        if info.layout_code == 0:
            stride = 1
            for d in info.shape[axis + 1 :]:
                stride *= d
        else:
            stride = 1
            for d in info.shape[:axis]:
                stride *= d
        return (index // stride) % info.shape[axis]

    def _scale_index(self, info: TensorInfo, index: int) -> int:
        if info.quant_scheme == 1:
            return 0
        if info.quant_scheme == 2:
            return self._axis_coord(info, index, info.quant_axis)
        if info.quant_scheme == 3:
            coord = self._axis_coord(info, index, info.quant_axis)
            return coord // info.quant_group_size
        return 0

    def tensor_raw_value(self, info: TensorInfo, index: int) -> float:
        """Return the stored value before dequantization (integer for i8/i4)."""
        if index < 0 or index >= info.num_elements:
            raise IndexError(f"tensor index {index} out of range [0, {info.num_elements})")
        data_sec = self.section(33)
        if data_sec is None:
            raise QbinError("bad_tensor", "TensorData section is missing")
        base = data_sec.offset + info.data_offset
        d = self._data
        if info.dtype_code == 1:
            return _f32(d, base + index * 4)
        if info.dtype_code == 2:
            return _f16(d, base + index * 2)
        if info.dtype_code == 3:
            return struct.unpack_from("<b", d, base + index)[0]
        if info.dtype_code == 4:
            byte = d[base + (index >> 1)]
            nibble = (byte >> 4) if (index & 1) else (byte & 0x0F)
            return nibble - 16 if nibble >= 8 else nibble
        if info.dtype_code == 5:
            return struct.unpack_from("<i", d, base + index * 4)[0]
        if info.dtype_code == 6:
            return d[base + index]
        raise QbinError("bad_tensor", f"unsupported tensor dtype code {info.dtype_code}")

    def tensor_scale(self, info: TensorInfo, index: int) -> float:
        scale_idx = self._scale_index(info, index)
        data_sec = self.section(33)
        if data_sec is None:
            raise QbinError("bad_tensor", "TensorData section is missing")
        return _f32(self._data, data_sec.offset + info.scales_offset + scale_idx * 4)

    def tensor_zero_point(self, info: TensorInfo, index: int) -> int:
        scale_idx = self._scale_index(info, index)
        data_sec = self.section(33)
        if data_sec is None:
            raise QbinError("bad_tensor", "TensorData section is missing")
        return _i32(self._data, data_sec.offset + info.zero_points_offset + scale_idx * 4)

    def tensor_value(self, info: TensorInfo, index: int) -> float:
        raw = self.tensor_raw_value(info, index)
        if not info.is_quantized:
            return float(raw)
        scale = self.tensor_scale(info, index)
        zp = self.tensor_zero_point(info, index)
        return (float(raw) - float(zp)) * scale

    def tensor_values(
        self,
        info_or_name: TensorInfo | str,
        *,
        max_elements: Optional[int] = None,
        stride: Optional[int] = None,
    ) -> List[float]:
        info = self._resolve_tensor(info_or_name)
        total = info.num_elements
        if max_elements is not None and max_elements > 0 and total > max_elements:
            step = max(1, math.ceil(total / max_elements))
        else:
            step = 1
        if stride is not None and stride > 0:
            step = max(step, stride)
        return [self.tensor_value(info, i) for i in range(0, total, step)]

    def _resolve_tensor(self, tensor: TensorInfo | str) -> TensorInfo:
        if isinstance(tensor, TensorInfo):
            return tensor
        info = self.tensor(tensor)
        if info is None:
            raise KeyError(f"unknown tensor '{tensor}'")
        return info

    def tensor_stats(
        self,
        tensor: TensorInfo | str,
        *,
        max_samples: int = 16384,
        bins: int = 24,
        use_cache: bool = True,
    ) -> TensorStats:
        info = self._resolve_tensor(tensor)
        total = info.num_elements
        max_samples = max(1, int(max_samples))
        step = max(1, math.ceil(total / max_samples)) if total > max_samples else 1
        sample_count = (total + step - 1) // step
        if use_cache and info.name in self._stats_cache:
            cached = self._stats_cache[info.name]
            if cached.sampled_elements >= sample_count:
                return cached
        nan_count = 0
        inf_count = 0
        zero_count = 0
        finite: List[float] = []
        for idx in range(0, total, step):
            v = self.tensor_value(info, idx)
            if math.isnan(v):
                nan_count += 1
            elif math.isinf(v):
                inf_count += 1
            else:
                finite.append(v)
                if v == 0.0:
                    zero_count += 1
        mean: Optional[float] = None
        std: Optional[float] = None
        minimum: Optional[float] = None
        maximum: Optional[float] = None
        abs_max: Optional[float] = None
        histogram: List[Dict[str, Any]] = []
        if finite:
            n = len(finite)
            mean = math.fsum(finite) / n
            if n > 1:
                var = math.fsum((x - mean) ** 2 for x in finite) / n
                std = math.sqrt(max(0.0, var))
            else:
                std = 0.0
            minimum = min(finite)
            maximum = max(finite)
            abs_max = max(abs(minimum), abs(maximum))
            bins = max(1, int(bins))
            if minimum == maximum:
                histogram = [{"lo": minimum, "hi": maximum, "count": n}]
            else:
                width = (maximum - minimum) / bins
                counts = [0] * bins
                for x in finite:
                    bi = int((x - minimum) / width)
                    if bi >= bins:
                        bi = bins - 1
                    elif bi < 0:
                        bi = 0
                    counts[bi] += 1
                histogram = [
                    {"lo": minimum + i * width, "hi": minimum + (i + 1) * width, "count": counts[i]}
                    for i in range(bins)
                ]
        scale_min: Optional[float] = None
        scale_max: Optional[float] = None
        if info.is_quantized and info.scale_count > 0:
            data_sec = self.section(33)
            if data_sec is not None:
                scale_off = data_sec.offset + info.scales_offset
                scan = min(info.scale_count, 1_000_000)
                step_scales = max(1, info.scale_count // scan)
                vals = [_f32(self._data, scale_off + i * 4) for i in range(0, info.scale_count, step_scales)]
                vals = [x for x in vals if math.isfinite(x)]
                if vals:
                    scale_min = min(vals)
                    scale_max = max(vals)
        stats = TensorStats(
            name=info.name,
            total_elements=total,
            sampled_elements=sample_count,
            finite_elements=len(finite),
            nan_count=nan_count,
            inf_count=inf_count,
            zero_count=zero_count,
            mean=mean,
            std=std,
            minimum=minimum,
            maximum=maximum,
            abs_max=abs_max,
            histogram=histogram,
            scale_min=scale_min,
            scale_max=scale_max,
        )
        if use_cache:
            prev = self._stats_cache.get(info.name)
            if prev is None or stats.sampled_elements >= prev.sampled_elements:
                self._stats_cache[info.name] = stats
        return stats

    # -- graph -------------------------------------------------------------

    def _parse_graph(self) -> None:
        sec48 = self.section(48)
        if sec48 is None:
            return
        if sec48.size != 32:
            raise QbinError("bad_graph", f"GraphMeta size {sec48.size} != 32", section_id=48)
        p = self.section_payload(48)
        if p[0:4] != b"QGRF":
            raise QbinError("bad_graph", "GraphMeta magic mismatch", section_id=48)
        version = _u16(p, 4)
        if version != 1:
            raise QbinError("bad_graph", f"unsupported graph version {version}", section_id=48)
        flags = _u16(p, 6)
        if flags & ~0x3:
            raise QbinError("bad_graph", f"reserved graph flags set: 0x{flags:x}", section_id=48)
        if not (flags & 1):
            raise QbinError("bad_graph", "graph is not topologically sorted (flag bit0 clear)", section_id=48)
        node_count = _u32(p, 8)
        edge_count = _u32(p, 12)
        attr_count = _u32(p, 16)
        attr_data_size = _u32(p, 20)
        input_count = _u32(p, 24)
        output_count = _u32(p, 28)

        sec49 = self.section(49)
        sec50 = self.section(50)
        sec51 = self.section(51)
        sec52 = self.section(52)
        if sec49 is None or sec50 is None or sec51 is None:
            raise QbinError("bad_graph", "graph meta present without nodes/edges/attrs sections", section_id=48)
        if sec49.count != node_count:
            raise QbinError("bad_graph", f"node_count {node_count} != GraphNodes count {sec49.count}", section_id=49)
        if sec50.count != edge_count:
            raise QbinError("bad_graph", f"edge_count {edge_count} != GraphEdges count {sec50.count}", section_id=50)
        if sec51.count != attr_count:
            raise QbinError("bad_graph", f"attr_count {attr_count} != GraphAttrs count {sec51.count}", section_id=51)
        actual_attr_size = sec52.size if sec52 is not None else 0
        if attr_data_size != actual_attr_size:
            raise QbinError(
                "bad_attr",
                f"GraphMeta attr_data_size {attr_data_size} != GraphAttrData size {actual_attr_size}",
                section_id=48,
            )

        # Nodes
        if sec49.size != node_count * 64:
            raise QbinError("bad_record_size", f"GraphNodes size {sec49.size} != node_count*64", section_id=49)
        np = self.section_payload(49)
        nodes: List[GraphNode] = []
        node_names: set[str] = set()
        tensor_names = {t.name for t in self.tensors}
        for i in range(node_count):
            base = i * 64
            name_id = _u32(np, base)
            self._check_string_id(name_id, "bad_graph", f"graph node #{i} name")
            name_raw = self.strings[name_id]
            if not name_raw:
                raise QbinError("bad_graph", f"graph node #{i} has empty name", section_id=49)
            name = safe_text(name_raw)
            if name in node_names:
                raise QbinError("bad_graph", f"duplicate graph node name '{name}'", section_id=49)
            if name in tensor_names:
                raise QbinError("bad_graph", f"graph node name '{name}' collides with a tensor name", section_id=49)
            node_names.add(name)
            op = _u16(np, base + 4)
            nflags = _u16(np, base + 6)
            in_edge_off = _u32(np, base + 8)
            in_edge_count = _u32(np, base + 12)
            output_count = _u32(np, base + 16)
            attr_off = _u32(np, base + 20)
            attr_count_n = _u32(np, base + 24)
            if in_edge_off + in_edge_count > edge_count:
                raise QbinError("bad_graph", f"node '{name}' incoming edge range out of bounds", section_id=49)
            if attr_off + attr_count_n > attr_count:
                raise QbinError("bad_graph", f"node '{name}' attribute range out of bounds", section_id=49)
            nodes.append(
                GraphNode(
                    id=i,
                    name=name,
                    op=op,
                    op_name=OP_NAMES.get(op, f"OP_{op}"),
                    flags=nflags,
                    in_edge_off=in_edge_off,
                    in_edge_count=in_edge_count,
                    output_count=output_count,
                    attr_off=attr_off,
                    attr_count=attr_count_n,
                )
            )

        # Attributes
        if sec51.size != attr_count * 32:
            raise QbinError("bad_record_size", f"GraphAttrs size {sec51.size} != attr_count*32", section_id=51)
        ap = self.section_payload(51)
        attr_data = self.section_bytes(52) if sec52 is not None else b""
        attrs: List[GraphAttr] = []
        for i in range(attr_count):
            base = i * 32
            key_id = _u32(ap, base)
            self._check_string_id(key_id, "bad_attr", f"graph attr #{i} key")
            key = safe_text(self.strings[key_id])
            vtype = ap[base + 4]
            a = _u64(ap, base + 8)
            b = _u64(ap, base + 16)
            if vtype not in ATTR_TYPES:
                raise QbinError("bad_attr", f"attribute '{key}' has invalid value_type {vtype}", section_id=51)
            value = self._decode_attr_value(key, vtype, a, b, attr_data)
            attrs.append(
                GraphAttr(
                    key=key,
                    value_type=vtype,
                    type_name=ATTR_TYPES[vtype],
                    value=value,
                    raw_a=a,
                    raw_b=b,
                )
            )
        for node in nodes:
            node.attributes = attrs[node.attr_off : node.attr_off + node.attr_count]

        # Edges
        if sec50.size != edge_count * 32:
            raise QbinError("bad_record_size", f"GraphEdges size {sec50.size} != edge_count*32", section_id=50)
        ep = self.section_payload(50)
        edges: List[GraphEdge] = []
        for i in range(edge_count):
            base = i * 32
            src_node = _u32(ep, base)
            src_slot = _u16(ep, base + 4)
            eflags = _u16(ep, base + 6)
            dst_node = _u32(ep, base + 8)
            dst_slot = _u16(ep, base + 12)
            if src_node >= node_count or dst_node >= node_count:
                raise QbinError("bad_graph", f"edge #{i} references node out of range", section_id=50)
            if src_node >= dst_node:
                raise QbinError("bad_graph", f"edge #{i} is not strictly forward ({src_node} -> {dst_node})", section_id=50)
            src_name = nodes[src_node].name
            dst_name = nodes[dst_node].name
            if src_slot >= nodes[src_node].output_count:
                raise QbinError("bad_graph", f"edge #{i} src_slot {src_slot} out of range", section_id=50)
            edge = GraphEdge(
                index=i,
                src_node=src_node,
                src_slot=src_slot,
                dst_node=dst_node,
                dst_slot=dst_slot,
                flags=eflags,
                src_name=src_name,
                dst_name=dst_name,
            )
            edges.append(edge)
        for node in nodes:
            node.incoming = edges[node.in_edge_off : node.in_edge_off + node.in_edge_count]

        meta = GraphMeta(
            version=version,
            flags=flags,
            node_count=node_count,
            edge_count=edge_count,
            attr_count=attr_count,
            attr_data_size=attr_data_size,
            input_count=input_count,
            output_count=output_count,
        )
        self.graph = GraphData(meta=meta, nodes=nodes, edges=edges, attrs=attrs)

    def _decode_attr_value(self, key: str, vtype: int, a: int, b: int, attr_data: bytes) -> Any:
        if vtype == 0:
            return a
        if vtype == 1:
            return struct.unpack("<q", struct.pack("<Q", a))[0]
        if vtype == 2:
            return struct.unpack("<d", struct.pack("<Q", a))[0]
        if vtype == 3:
            if a not in (0, 1):
                raise QbinError("bad_attr", f"attribute '{key}' bool value is {a}", section_id=51)
            return bool(a)
        if vtype == 4:
            self._check_string_id(a, "bad_attr", f"attribute '{key}' string value")
            return safe_text(self.strings[a])
        if vtype == 5:
            if a >= len(self.tensors):
                raise QbinError("bad_attr", f"attribute '{key}' tensor id {a} out of range", section_id=51)
            return int(a)
        # array types
        if b == 0:
            raise QbinError("bad_attr", f"attribute '{key}' array has zero length", section_id=51)
        fmt, elem_size = {6: ("<Q", 8), 7: ("<q", 8), 8: ("<d", 8), 9: ("<I", 4)}[vtype]
        if b > (1 << 24):
            raise QbinError("limit_exceeded", f"attribute '{key}' array too large", section_id=51)
        if a + b * elem_size > len(attr_data):
            raise QbinError(
                "bad_attr",
                f"attribute '{key}' array [{a}, {a + b * elem_size}) outside GraphAttrData",
                section_id=51,
            )
        if vtype in (6, 7, 8) and a % 8 != 0:
            raise QbinError("bad_attr", f"attribute '{key}' array offset {a} is not 8-byte aligned", section_id=51)
        if vtype == 9 and a % 4 != 0:
            raise QbinError("bad_attr", f"attribute '{key}' array offset {a} is not 4-byte aligned", section_id=51)
        limit = min(b, 65536)
        values = [struct.unpack_from(fmt, attr_data, a + i * elem_size)[0] for i in range(limit)]
        if b > limit:
            return values[:64] + [f"… {b - 64} more"]
        return values

    # -- optional tokenizer/index config summaries ------------------------

    def _parse_optional_configs(self) -> None:
        sec16 = self.section(16)
        if sec16 is not None:
            if sec16.size != 64:
                raise QbinError("bad_tokenizer", f"TokenizerConfig size {sec16.size} != 64", section_id=16)
            p = self.section_payload(16)
            if p[0:4] != b"QTOK":
                raise QbinError("bad_tokenizer", "TokenizerConfig magic mismatch", section_id=16)
            version = _u16(p, 4)
            if version != 1:
                raise QbinError("bad_tokenizer", f"unsupported tokenizer version {version}", section_id=16)
            flags = _u16(p, 6)
            self.tokenizer = {
                "version": version,
                "flags": flags,
                "flag_names": [n for bit, n in {
                    0: "BYTE_LEVEL", 1: "HAS_MERGES", 2: "HAS_SCORES",
                    3: "NORMALIZE_NFKC", 4: "PARSE_SPECIAL_DEFAULT",
                    5: "ADD_BOS_DEFAULT", 6: "ADD_EOS_DEFAULT", 7: "BYTE_FALLBACK",
                }.items() if flags & (1 << bit)],
                "vocab_size": _u32(p, 8),
                "merge_count": _u32(p, 12),
                "score_count": _u32(p, 16),
                "special_count": _u32(p, 20),
                "norm_version": _u32(p, 24),
                "pretok_version": _u32(p, 28),
                "unk_id": _u32(p, 32),
                "bos_id": _u32(p, 36),
                "eos_id": _u32(p, 40),
                "pad_id": _u32(p, 44),
                "unk_penalty_q16": struct.unpack("<i", p[48:52])[0],
                "max_token_len": _u32(p, 52),
                "vocab_crc32c": _u32(p, 56),
            }
            if sec16.count != 1:
                raise QbinError("bad_tokenizer", f"TokenizerConfig count {sec16.count} != 1", section_id=16)

        sec64 = self.section(64)
        if sec64 is not None:
            if sec64.size != 64:
                raise QbinError("bad_index", f"IndexConfig size {sec64.size} != 64", section_id=64)
            p = self.section_payload(64)
            if p[0:4] != b"QIDX":
                raise QbinError("bad_index", "IndexConfig magic mismatch", section_id=64)
            version = _u16(p, 4)
            if version != 1:
                raise QbinError("bad_index", f"unsupported index version {version}", section_id=64)
            self.index = {
                "version": version,
                "flags": _u16(p, 6),
                "doc_count": _u32(p, 8),
                "term_count": _u32(p, 12),
                "posting_count": _u32(p, 16),
                "tokenizer_crc": _u32(p, 20),
                "k1": _f32(p, 24),
                "b": _f32(p, 28),
                "avgdl": _f32(p, 32),
                "doc_map_count": _u32(p, 36),
                "postings_size": _u64(p, 40),
                "skip_size": _u64(p, 48),
                "block_size": _u32(p, 56),
            }
            if sec64.count != 1:
                raise QbinError("bad_index", f"IndexConfig count {sec64.count} != 1", section_id=64)

    # -- search ------------------------------------------------------------

    def search(self, query: str, *, limit: int = 200) -> List[SearchHit]:
        q = (query or "").strip()
        if not q:
            return []
        field: Optional[str] = None
        term = q
        if ":" in q:
            prefix, rest = q.split(":", 1)
            if prefix.lower() in ("tensor", "meta", "section", "string", "node", "edge", "graph"):
                field = prefix.lower()
                term = rest.strip()
        term_l = term.lower()
        term_bytes = term.encode("utf-8", errors="ignore")
        hits: List[SearchHit] = []

        def score_text(text: str) -> int:
            t = text.lower()
            if t == term_l:
                return 100
            if t.startswith(term_l):
                return 80
            if term_l and term_l in t:
                return 60
            return 0

        def want(kind: str) -> bool:
            return field is None or field == kind or (field == "graph" and kind in ("node", "edge"))

        # Sections
        if want("section"):
            for sec in self.sections:
                score = 0
                if term.startswith("#") and term[1:].isdigit() and int(term[1:]) == sec.id:
                    score = 100
                elif term.isdigit() and int(term) == sec.id:
                    score = 95
                else:
                    score = max(score_text(sec.name), 60 if sec.name.lower() == term_l else 0)
                if score:
                    hits.append(
                        SearchHit(
                            "section",
                            sec.id,
                            f"Section #{sec.id} {sec.name} ({human_size(sec.size)})",
                            score,
                            f"kind={sec.kind_name} count={sec.count}",
                        )
                    )

        # Metadata
        if want("meta"):
            for entry in self.metadata:
                score = max(score_text(entry.key), score_text(entry.display))
                if score:
                    hits.append(
                        SearchHit(
                            "meta",
                            entry.key,
                            f"Meta {entry.key} = {entry.display}",
                            score,
                            entry.type_name,
                        )
                    )

        # Tensors
        if want("tensor"):
            for tensor in self.tensors:
                score = score_text(tensor.name)
                if score:
                    hits.append(
                        SearchHit(
                            "tensor",
                            tensor.name,
                            f"Tensor {tensor.name} {tensor.shape_text} {tensor.dtype_name}",
                            score,
                            tensor.quant_label,
                        )
                    )

        # Graph nodes / edges
        if want("node") and self.graph is not None:
            for node in self.graph.nodes:
                score = max(score_text(node.name), score_text(node.op_name))
                if score:
                    hits.append(
                        SearchHit(
                            "node",
                            node.id,
                            f"Node #{node.id} {node.name} ({node.op_name})",
                            score,
                            f"{node.in_edge_count} in, {node.output_count} out",
                        )
                    )
        if field == "edge" and self.graph is not None:
            for edge in self.graph.edges:
                score = score_text(edge.label)
                if score:
                    hits.append(
                        SearchHit(
                            "edge",
                            edge.index,
                            f"Edge #{edge.index} {edge.label}",
                            score,
                            "",
                        )
                    )

        # Strings
        if want("string"):
            id_query: Optional[int] = None
            if term.startswith("#") and term[1:].isdigit():
                id_query = int(term[1:])
            elif term.isdigit():
                id_query = int(term)
            string_score_cap = 80
            for idx, raw in enumerate(self.strings):
                score = 0
                if id_query is not None and idx == id_query:
                    score = 100
                if term_bytes:
                    if raw == term_bytes:
                        score = max(score, 95)
                    elif raw.startswith(term_bytes):
                        score = max(score, string_score_cap)
                    elif term_bytes.lower() in raw.lower():
                        score = max(score, 50)
                if score:
                    text = safe_text(raw)
                    if len(text) > 80:
                        text = text[:77] + "…"
                    hits.append(
                        SearchHit(
                            "string",
                            idx,
                            f"String #{idx} \"{text}\"",
                            score,
                            f"{len(raw)} bytes",
                        )
                    )

        hits.sort(key=lambda h: (-h.score, h.kind, str(h.key)))
        return hits[: max(1, limit)]

    # -- hex ---------------------------------------------------------------

    def section_hex(
        self,
        section_id: int,
        *,
        offset: int = 0,
        length: int = 512,
        width: int = 16,
    ) -> Dict[str, Any]:
        entry = self.section(section_id)
        if entry is None:
            raise QbinError("bad_section_bounds", f"section {section_id} is not present", section_id=section_id)
        offset = max(0, min(offset, entry.size))
        data = self.section_bytes(section_id, offset, length)
        return {
            "section_id": section_id,
            "name": entry.name,
            "section_offset": entry.offset,
            "offset": offset,
            "length": len(data),
            "total": entry.size,
            "lines": hex_dump_lines(data, base_offset=entry.offset + offset, width=width),
        }

    def tensor_hex(
        self,
        tensor: TensorInfo | str,
        *,
        offset: int = 0,
        length: int = 512,
        width: int = 16,
    ) -> Dict[str, Any]:
        info = self._resolve_tensor(tensor)
        offset = max(0, min(offset, info.data_size))
        data = self.tensor_bytes(info, offset, length)
        data_sec = self.section(33)
        abs_base = (data_sec.offset if data_sec else 0) + info.data_offset + offset
        return {
            "name": info.name,
            "offset": offset,
            "length": len(data),
            "total": info.data_size,
            "lines": hex_dump_lines(data, base_offset=abs_base, width=width),
        }

    # -- summaries ---------------------------------------------------------

    def summary(self) -> Dict[str, Any]:
        graph = self.graph
        return {
            "path": str(self.path),
            "model_name": self.model_name,
            "file_size": self.header.file_size,
            "file_size_human": human_size(self.header.file_size),
            "version": self.header.version,
            "created_unix": self.header.created_unix,
            "checksums_verified": self.verify_checksums,
            "header_flags": self.header.flag_names,
            "feature_bits": self.header.feature_names,
            "section_count": len(self.sections),
            "string_count": len(self.strings),
            "metadata_count": len(self.metadata),
            "tensor_count": len(self.tensors),
            "tensor_elements": sum(t.num_elements for t in self.tensors),
            "tensor_data_size": sum(t.data_size for t in self.tensors),
            "graph": {
                "present": graph is not None,
                "node_count": len(graph.nodes) if graph else 0,
                "edge_count": len(graph.edges) if graph else 0,
                "attr_count": len(graph.attrs) if graph else 0,
                "input_count": graph.meta.input_count if graph else 0,
                "output_count": graph.meta.output_count if graph else 0,
            },
            "tokenizer": self.tokenizer is not None,
            "index": self.index is not None,
        }

    def metadata_table(self) -> Dict[str, Any]:
        return {e.key: e.value for e in self.metadata if e.value_type != 5}

    def tensor_name_groups(self) -> Dict[str, List[TensorInfo]]:
        groups: Dict[str, List[TensorInfo]] = {}
        for t in self.tensors:
            if "." in t.name:
                prefix = t.name.rsplit(".", 1)[0]
            else:
                prefix = "(root)"
            groups.setdefault(prefix, []).append(t)
        return {k: groups[k] for k in sorted(groups)}

    def graph_layers(self) -> Dict[str, List[GraphNode]]:
        if self.graph is None:
            return {}
        groups: Dict[str, List[GraphNode]] = {}
        for node in self.graph.nodes:
            groups.setdefault(node.op_name, []).append(node)
        return {k: groups[k] for k in sorted(groups)}


# ---------------------------------------------------------------------------
# Hex dump
# ---------------------------------------------------------------------------


def hex_dump_lines(data: bytes, *, base_offset: int = 0, width: int = 16) -> List[str]:
    width = max(1, min(64, int(width)))
    lines: List[str] = []
    for off in range(0, len(data), width):
        chunk = data[off : off + width]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        padded = hex_part.ljust(width * 3 - 1)
        ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{base_offset + off:08x}  {padded}  |{ascii_part}|")
    if not lines:
        lines.append("(no bytes)")
    return lines


def hex_dump(data: bytes, *, base_offset: int = 0, width: int = 16) -> str:
    return "\n".join(hex_dump_lines(data, base_offset=base_offset, width=width))


__all__ = [
    "QbinReader",
    "QbinError",
    "Header",
    "Footer",
    "SectionEntry",
    "MetaEntry",
    "TensorInfo",
    "TensorStats",
    "GraphMeta",
    "GraphNode",
    "GraphEdge",
    "GraphAttr",
    "GraphData",
    "SearchHit",
    "crc32c",
    "crc32",
    "hex_dump",
    "hex_dump_lines",
    "human_size",
    "format_shape",
    "SECTION_NAMES",
    "SECTION_KINDS",
    "DTYPES",
    "OP_NAMES",
]
