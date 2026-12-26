"""Parser and in-memory model for QWAN Binary v2 (``.qbin``) files.

This module implements the parts of docs/spec/qbin-v2.md needed by the
``qwan inspect model`` explorer: header/footer/directory validation, string
pool, metadata, tensor directory + payload decoding, graph tables/attributes,
and section previews.  All parsing is defensive: any malformed offset, size,
count or checksum becomes a :class:`QBinError` with a stable code.
"""

from __future__ import annotations

import math
import os
import struct
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Sequence

from .errors import QBinError, QBinIOError
from .formats import (
    DTYPE_NAMES,
    LAYOUT_NAMES,
    QUANT_NAMES,
    align64,
    align_up,
    compute_histogram,
    crc32,
    crc32c,
    decode_f16,
    downsample_stride,
    dtype_name,
    format_bytes,
    format_number,
    layout_name,
    quant_name,
    shape_size,
    signed_nibble,
)

HEADER_MAGIC = b"QWBIN2\x00\x00"
FOOTER_MAGIC = b"QWFTR2\x00\x00"
END_MAGIC = b"QEND2\x00\x00\x00"
LEGACY_MAGICS = (b"QWANBIN\x00", b"QWANB11\x00")

SECTION_NAMES: dict[int, str] = {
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

SECTION_KINDS: dict[int, int] = {
    1: 1,
    2: 2,
    16: 3, 17: 3, 18: 3, 19: 3,
    32: 4, 33: 4,
    48: 5, 49: 5, 50: 5, 51: 5, 52: 5,
    64: 6, 65: 6, 66: 6, 67: 6, 68: 6, 69: 6, 70: 6,
    80: 7, 82: 7, 83: 7, 84: 7,
    96: 8, 97: 8, 98: 8, 99: 8, 100: 8, 101: 8, 102: 8, 103: 8,
}

KIND_NAMES = {
    1: "Metadata",
    2: "Strings",
    3: "Tokenizer",
    4: "Tensors",
    5: "Graph",
    6: "Index",
    7: "Pattern tables",
    8: "Reasoning / symbols",
}

SECTION_GROUPS = {
    "Meta": 1, "Strings": 2, "Tokenizer": 3, "Tensors": 4, "Graph": 5,
    "Index": 6, "Pattern": 7, "Reasoning": 8,
}

OP_NAMES: dict[int, str] = {
    0: "NONE", 1: "INPUT", 2: "OUTPUT", 3: "CONST", 4: "MATMUL",
    5: "LINEAR", 6: "EMBEDDING", 7: "LAYERNORM", 8: "RMSNORM", 9: "RELU",
    10: "GELU", 11: "SILU", 12: "SOFTMAX", 13: "ATTENTION",
    14: "CROSS_ENTROPY", 15: "MSE", 16: "ADD", 17: "MUL", 18: "RESHAPE",
    19: "TRANSPOSE", 20: "CONCAT", 21: "CAST", 22: "QUANTIZE",
    23: "DEQUANTIZE",
}

META_TYPES = {
    0: "u64", 1: "i64", 2: "f64", 3: "bool", 4: "string", 5: "bytes",
}

ATTR_TYPES = {
    0: "u64", 1: "i64", 2: "f64", 3: "bool", 4: "string", 5: "tensor",
    6: "u64[]", 7: "i64[]", 8: "f64[]", 9: "u32[]",
}

MAX_SAFE_COUNT = 1 << 26  # guard against absurd allocations in a viewer


def _fail(code: str, message: str, *, section_id: int | None = None,
          offset: int | None = None) -> None:
    raise QBinError(code, message, section_id=section_id, offset=offset)


def _require(condition: bool, code: str, message: str, *,
             section_id: int | None = None, offset: int | None = None) -> None:
    if not condition:
        _fail(code, message, section_id=section_id, offset=offset)


@dataclass
class HeaderInfo:
    magic: bytes = HEADER_MAGIC
    version_major: int = 2
    version_minor: int = 0
    header_size: int = 128
    section_count: int = 0
    flags: int = 3
    checksum_alg: int = 1
    header_crc32c: int = 0
    directory_offset: int = 128
    directory_size: int = 0
    directory_crc32c: int = 0
    reserved0: int = 0
    file_size: int = 0
    footer_offset: int = 0
    created_unix: int = 0
    feature_bits: int = 0
    first_section_offset: int = 0
    reserved1: int = 0
    reserved2: int = 0
    reserved3: int = 0
    reserved4: int = 0

    @property
    def flag_names(self) -> list[str]:
        names = []
        if self.flags & 1:
            names.append("LE")
        if self.flags & 2:
            names.append("ZERO_COPY_CLEAN")
        if self.flags & 4:
            names.append("STRICT_CHECKSUMS")
        if self.flags & 8:
            names.append("DETERMINISTIC_BUILD")
        unknown = self.flags & ~0xF
        if unknown:
            names.append(f"unknown(0x{unknown:x})")
        return names

    def rows(self) -> list[tuple[str, str]]:
        return [
            ("magic", repr(self.magic)),
            ("version", f"{self.version_major}.{self.version_minor}"),
            ("header_size", str(self.header_size)),
            ("section_count", str(self.section_count)),
            ("flags", f"0x{self.flags:08x} ({', '.join(self.flag_names)})"),
            ("checksum_alg", f"{self.checksum_alg} (CRC32C)"),
            ("header_crc32c", f"0x{self.header_crc32c:08x}"),
            ("directory_offset", f"{self.directory_offset} (0x{self.directory_offset:x})"),
            ("directory_size", f"{self.directory_size} ({self.section_count} x 64)"),
            ("directory_crc32c", f"0x{self.directory_crc32c:08x}"),
            ("file_size", f"{self.file_size} ({format_bytes(self.file_size)})"),
            ("footer_offset", f"{self.footer_offset} (0x{self.footer_offset:x})"),
            ("created_unix", str(self.created_unix)),
            ("feature_bits", f"0x{self.feature_bits:016x}"),
            ("first_section_offset", f"{self.first_section_offset} (0x{self.first_section_offset:x})"),
        ]


@dataclass
class FooterInfo:
    magic: bytes = FOOTER_MAGIC
    footer_size: int = 64
    checksum_alg: int = 1
    directory_offset: int = 128
    directory_size: int = 0
    directory_crc32c: int = 0
    footer_crc32c: int = 0
    file_size: int = 0
    file_crc32c: int = 0
    reserved: int = 0
    end_magic: bytes = END_MAGIC

    def rows(self) -> list[tuple[str, str]]:
        return [
            ("magic", repr(self.magic)),
            ("footer_size", str(self.footer_size)),
            ("checksum_alg", str(self.checksum_alg)),
            ("directory_offset", str(self.directory_offset)),
            ("directory_size", str(self.directory_size)),
            ("directory_crc32c", f"0x{self.directory_crc32c:08x}"),
            ("footer_crc32c", f"0x{self.footer_crc32c:08x}"),
            ("file_size", str(self.file_size)),
            ("file_crc32c", f"0x{self.file_crc32c:08x}"),
            ("end_magic", repr(self.end_magic)),
        ]


@dataclass
class SectionInfo:
    id: int
    kind: int
    flags: int
    offset: int
    size: int
    count: int
    crc32c_val: int
    crc32_val: int
    alignment: int
    payload_version: int
    reserved0: int = 0
    reserved1: int = 0
    payload: bytes | None = None  # used by synthetic demo sections

    @property
    def name(self) -> str:
        return SECTION_NAMES.get(self.id, f"Unknown_{self.id}")

    @property
    def kind_name(self) -> str:
        return KIND_NAMES.get(self.kind, f"kind {self.kind}")

    @property
    def known(self) -> bool:
        return self.id in SECTION_NAMES

    @property
    def flag_names(self) -> list[str]:
        names = []
        if self.flags & 1:
            names.append("REQUIRED")
        if self.flags & 2:
            names.append("BLOB")
        if self.flags & 4:
            names.append("COMPRESSED")
        rest = self.flags & ~0x7
        if rest:
            names.append(f"unknown(0x{rest:x})")
        return names

    def rows(self) -> list[tuple[str, str]]:
        return [
            ("id", str(self.id)),
            ("name", self.name),
            ("kind", f"{self.kind} ({self.kind_name})"),
            ("flags", f"0x{self.flags:04x} ({', '.join(self.flag_names) or '-'})"),
            ("offset", f"{self.offset} (0x{self.offset:x})"),
            ("size", f"{self.size} ({format_bytes(self.size)})"),
            ("count", str(self.count)),
            ("alignment", str(self.alignment)),
            ("payload_version", str(self.payload_version)),
            ("crc32c", f"0x{self.crc32c_val:08x}"),
            ("crc32", f"0x{self.crc32_val:08x}"),
        ]


@dataclass
class StringEntry:
    off: int
    length: int
    hash32: int
    raw: bytes = b""

    @property
    def text(self) -> str:
        return self.raw.decode("utf-8", errors="replace")


@dataclass
class StringPool:
    count: int = 0
    data_size: int = 0
    entries: list[StringEntry] = field(default_factory=list)

    def get(self, index: int) -> bytes:
        if 0 <= index < len(self.entries):
            return self.entries[index].raw
        return b""

    def text(self, index: int) -> str:
        if 0 <= index < len(self.entries):
            return self.entries[index].text
        return f"<bad-string-id {index}>"

    def __len__(self) -> int:
        return len(self.entries)


@dataclass
class MetaEntry:
    key_str: int
    key: str
    value_type: int
    type_name: str
    value: Any
    raw_value_a: int = 0
    value_b: int = 0

    def display_value(self) -> str:
        if isinstance(self.value, bytes):
            preview = self.value[:64]
            text = preview.hex()
            if len(preview) < len(self.value):
                text += "..."
            return f"<{len(self.value)} bytes> {text}"
        if isinstance(self.value, float):
            return format_number(self.value)
        return str(self.value)


@dataclass
class TensorInfo:
    id: int
    name: str
    name_str: int
    dtype: int
    layout: int
    rank: int
    quant_scheme: int
    quant_axis: int
    flags: int
    quant_group_size: int
    dims: list[int]
    data_offset: int
    data_size: int
    scales_offset: int
    zero_points_offset: int
    scale_count: int
    zero_point_count: int
    data_crc32c: int

    @property
    def dtype_name(self) -> str:
        return dtype_name(self.dtype)

    @property
    def layout_name(self) -> str:
        return layout_name(self.layout)

    @property
    def quant_name(self) -> str:
        return quant_name(self.quant_scheme)

    @property
    def elems(self) -> int:
        return shape_size(self.dims)

    @property
    def shape_text(self) -> str:
        return "[" + ", ".join(str(d) for d in self.dims[: self.rank]) + "]"

    @property
    def flag_names(self) -> list[str]:
        names = []
        if self.flags & 1:
            names.append("constant")
        if self.flags & 2:
            names.append("trainable")
        if self.flags & 4:
            names.append("has_zero_points")
        if self.flags & 8:
            names.append("tied")
        return names

    def rows(self) -> list[tuple[str, str]]:
        rows = [
            ("id", str(self.id)),
            ("name", self.name),
            ("dtype", f"{self.dtype_name} ({self.dtype})"),
            ("shape", self.shape_text),
            ("rank / layout", f"{self.rank} / {self.layout_name}"),
            ("elements", str(self.elems)),
            ("payload bytes", f"{self.data_size} ({format_bytes(self.data_size)})"),
            ("data offset", f"0x{self.data_offset:x}"),
            ("quantization", self.quant_name),
        ]
        if self.quant_scheme:
            rows.extend([
                ("quant axis", str(self.quant_axis)),
                ("group size", str(self.quant_group_size)),
                ("scale count", str(self.scale_count)),
                ("zero-point count", str(self.zero_point_count)),
                ("scales offset", f"0x{self.scales_offset:x}"),
                ("zero-points offset", f"0x{self.zero_points_offset:x}"),
            ])
        rows.extend([
            ("flags", ", ".join(self.flag_names) or "-"),
            ("data crc32c", f"0x{self.data_crc32c:08x}"),
        ])
        return rows


@dataclass
class GraphAttr:
    index: int
    key_str: int
    key: str
    value_type: int
    type_name: str
    a: int
    b: int
    value: Any
    raw_value: Any = None

    def display_value(self) -> str:
        value = self.value
        if isinstance(value, float):
            return format_number(value)
        if isinstance(value, list):
            shown = ", ".join(str(v) for v in value[:12])
            if len(value) > 12:
                shown += f", ... ({len(value)} elements)"
            return f"[{shown}]"
        return str(value)


@dataclass
class GraphNode:
    id: int
    name_str: int
    name: str
    op: int
    flags: int
    in_edge_off: int
    in_edge_count: int
    output_count: int
    attr_off: int
    attr_count: int
    incoming: list["GraphEdge"] = field(default_factory=list)
    outgoing: list["GraphEdge"] = field(default_factory=list)
    attrs: list[GraphAttr] = field(default_factory=list)

    @property
    def op_name(self) -> str:
        return OP_NAMES.get(self.op, f"OP_{self.op}")

    def attr_map(self) -> dict[str, GraphAttr]:
        return {attr.key: attr for attr in self.attrs}


@dataclass
class GraphEdge:
    index: int
    src_node: int
    src_slot: int
    dst_node: int
    dst_slot: int
    flags: int = 0


@dataclass
class GraphMeta:
    magic: bytes = b"QGRF"
    version: int = 1
    flags: int = 1
    node_count: int = 0
    edge_count: int = 0
    attr_count: int = 0
    attr_data_size: int = 0
    input_count: int = 0
    output_count: int = 0

    @property
    def flag_names(self) -> list[str]:
        names = []
        if self.flags & 1:
            names.append("TOPOLOGICALLY_SORTED")
        if self.flags & 2:
            names.append("HAS_DYNAMIC_SHAPES")
        return names

    def rows(self) -> list[tuple[str, str]]:
        return [
            ("version", str(self.version)),
            ("flags", f"0x{self.flags:x} ({', '.join(self.flag_names) or '-'})"),
            ("nodes", str(self.node_count)),
            ("edges", str(self.edge_count)),
            ("attributes", str(self.attr_count)),
            ("attribute data bytes", str(self.attr_data_size)),
            ("inputs / outputs", f"{self.input_count} / {self.output_count}"),
        ]


@dataclass
class GraphData:
    meta: GraphMeta = field(default_factory=GraphMeta)
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    attrs: list[GraphAttr] = field(default_factory=list)
    attr_data: bytes = b""

    def node(self, node_id: int) -> GraphNode | None:
        if 0 <= node_id < len(self.nodes):
            return self.nodes[node_id]
        return None

    def roots(self) -> list[int]:
        roots = [n.id for n in self.nodes if not n.incoming]
        if not roots and self.nodes:
            consumed: set[int] = set()
            for node in self.nodes:
                for edge in node.incoming:
                    consumed.add(edge.src_node)
            roots = [n.id for n in self.nodes if n.id not in consumed]
        return roots

    def children_of(self, node_id: int) -> list[tuple[int, GraphEdge]]:
        """Return unique child node ids with the first edge connecting them."""
        seen: dict[int, GraphEdge] = {}
        node = self.node(node_id)
        if not node:
            return []
        for edge in node.outgoing:
            seen.setdefault(edge.dst_node, edge)
        return sorted(seen.items())


@dataclass
class SearchHit:
    kind: str
    title: str
    subtitle: str
    tab: str
    target: Any


@dataclass
class QBinDocument:
    path: str | None
    header: HeaderInfo | None = None
    footer: FooterInfo | None = None
    sections: list[SectionInfo] = field(default_factory=list)
    strings: StringPool = field(default_factory=StringPool)
    meta: list[MetaEntry] = field(default_factory=list)
    tensors: list[TensorInfo] = field(default_factory=list)
    graph: GraphData | None = None
    raw: bytes | None = None
    is_demo: bool = False
    loaded_fully: bool = True
    warnings: list[str] = field(default_factory=list)

    # -- lookups ---------------------------------------------------------
    def section(self, section_id: int) -> SectionInfo | None:
        for sec in self.sections:
            if sec.id == section_id:
                return sec
        return None

    def section_name(self, section_id: int) -> str:
        return SECTION_NAMES.get(section_id, f"Unknown_{section_id}")

    def meta_dict(self) -> dict[str, Any]:
        return {entry.key: entry.value for entry in self.meta}

    def tensor_by_name(self, name: str) -> TensorInfo | None:
        for tensor in self.tensors:
            if tensor.name == name:
                return tensor
        return None

    def node_by_name(self, name: str) -> GraphNode | None:
        if not self.graph:
            return None
        for node in self.graph.nodes:
            if node.name == name:
                return node
        return None

    # -- payload access --------------------------------------------------
    def section_data(self, section_id: int, limit: int | None = None) -> bytes:
        sec = self.section(section_id)
        if sec is None:
            return b""
        data = self._slice_section(sec, 0, sec.size)
        return data if limit is None else data[:limit]

    def _slice_section(self, sec: SectionInfo, rel_off: int, length: int) -> bytes:
        _require(rel_off >= 0 and length >= 0 and rel_off + length <= sec.size,
                 "bad_section_bounds",
                 f"slice [{rel_off}, {rel_off + length}) outside section payload",
                 section_id=sec.id, offset=sec.offset + rel_off)
        if self.raw is not None:
            start = sec.offset + rel_off
            return self.raw[start:start + length]
        if sec.payload is not None:
            return sec.payload[rel_off:rel_off + length]
        return b""

    def hex_preview(self, section: SectionInfo, *, max_bytes: int = 512,
                    lines: int = 24) -> list[str]:
        data = self.section_data(section.id, limit=min(section.size, max_bytes))
        return hexdump_local(data, max_bytes=max_bytes, max_lines=lines)

    # -- tensor values ---------------------------------------------------
    def _tensor_scales(self, tensor: TensorInfo) -> tuple[list[float], list[int]]:
        sec = self.section(33)
        if sec is None:
            _fail("bad_tensor", "TensorData section 33 missing", section_id=33)
        scales: list[float] = []
        zps: list[int] = []
        if tensor.quant_scheme == 0:
            return scales, zps
        _require(tensor.scale_count <= t_count_limit(tensor),
                 "bad_quant", "scale count exceeds element count",
                 section_id=33)
        raw_scales = self._slice_section(
            sec, tensor.scales_offset, tensor.scale_count * 4)
        for i in range(tensor.scale_count):
            (scale,) = struct.unpack_from("<f", raw_scales, i * 4)
            _require(math.isfinite(scale) and scale > 0.0, "bad_quant",
                     f"invalid scale[{i}]={scale}", section_id=33)
            scales.append(scale)
        if tensor.zero_point_count:
            raw_zp = self._slice_section(
                sec, tensor.zero_points_offset, tensor.zero_point_count * 4)
            for i in range(tensor.zero_point_count):
                (zp,) = struct.unpack_from("<i", raw_zp, i * 4)
                zps.append(zp)
        return scales, zps

    def _channel_for(self, tensor: TensorInfo, index: int) -> int:
        scheme = tensor.quant_scheme
        if scheme == 1:
            return 0
        dims = tensor.dims
        axis = tensor.quant_axis
        if not (0 <= axis < len(dims)):
            _fail("bad_quant", f"quant axis {axis} out of range", section_id=33)
        if tensor.layout == 0:
            stride = 1
            for d in dims[axis + 1:]:
                stride *= d
        else:
            stride = 1
            for d in dims[:axis]:
                stride *= d
        coord = (index // stride) % dims[axis]
        if scheme == 3:
            group = tensor.quant_group_size or 1
            coord //= group
        return coord

    def tensor_values(self, tensor: TensorInfo, *, limit: int | None = 250_000,
                      start: int = 0) -> tuple[list[float], int, bool]:
        """Decode tensor values (dequantized when quantized).

        Returns ``(values, total_elements, sampled)``.  With ``limit`` a
        deterministic stride sample is returned when the tensor is larger.
        """
        sec = self.section(33)
        if sec is None:
            _fail("bad_tensor", "TensorData section 33 missing", section_id=33)
        elems = tensor.elems
        if elems <= 0 or elems > (1 << 48):
            _fail("bad_tensor", f"invalid element count {elems} for {tensor.name}")
        start = max(0, min(start, elems))
        available = elems - start
        stride = downsample_stride(available, limit) if limit is not None else 1
        count = (available + stride - 1) // stride
        indices = range(start, elems, stride)
        raw = self._slice_section(sec, tensor.data_offset, tensor.data_size)
        dtype = tensor.dtype
        scales: list[float] = []
        zps: list[int] = []
        if tensor.quant_scheme:
            scales, zps = self._tensor_scales(tensor)
        values: list[float] = []
        if dtype == 1:
            need = elems * 4
            _require(tensor.data_size >= need, "bad_tensor", "f32 data too small")
            unpack = struct.Struct("<f").unpack_from
            for idx in indices:
                values.append(unpack(raw, idx * 4)[0])
        elif dtype == 2:
            need = elems * 2
            _require(tensor.data_size >= need, "bad_tensor", "f16 data too small")
            for idx in indices:
                values.append(decode_f16(raw[idx * 2:idx * 2 + 2]))
        elif dtype == 5:
            need = elems * 4
            _require(tensor.data_size >= need, "bad_tensor", "i32 data too small")
            unpack = struct.Struct("<i").unpack_from
            for idx in indices:
                values.append(float(unpack(raw, idx * 4)[0]))
        elif dtype == 6:
            need = elems
            _require(tensor.data_size >= need, "bad_tensor", "u8 data too small")
            for idx in indices:
                values.append(float(raw[idx]))
        elif dtype == 3:
            need = elems
            _require(tensor.data_size >= need, "bad_tensor", "i8 data too small")
            for idx in indices:
                q = struct.unpack_from("<b", raw, idx)[0]
                values.append(self._dequant(tensor, q, idx, scales, zps))
        elif dtype == 4:
            need = (elems + 1) // 2
            _require(tensor.data_size >= need, "bad_tensor", "i4 data too small")
            for idx in indices:
                byte = raw[idx // 2]
                nibble = byte & 0xF if idx % 2 == 0 else (byte >> 4) & 0xF
                q = signed_nibble(nibble)
                values.append(self._dequant(tensor, q, idx, scales, zps))
        else:
            _fail("bad_tensor", f"unsupported dtype {dtype} for {tensor.name}")
        return values, elems, stride > 1 or start > 0

    def _dequant(self, tensor: TensorInfo, q: int, index: int,
                 scales: list[float], zps: list[int]) -> float:
        if tensor.quant_scheme == 0:
            return float(q)
        if not scales:
            _fail("bad_quant", f"tensor {tensor.name} missing scales", section_id=33)
        ch = self._channel_for(tensor, index)
        scale = scales[min(ch, len(scales) - 1)]
        zp = zps[min(ch, len(zps) - 1)] if zps else 0
        return (q - zp) * scale

    def tensor_histogram(self, tensor: TensorInfo, *, bins: int = 24,
                         limit: int | None = 250_000):
        values, total, sampled = self.tensor_values(tensor, limit=limit)
        hist = compute_histogram(values, bins=bins, total=total)
        hist.sampled = len(values)
        # ``sampled`` flag is inferred by callers via sampled < total.
        return hist

    def tensor_preview(self, tensor: TensorInfo, *, max_values: int = 64) -> list[str]:
        if tensor.elems == 0:
            return []
        try:
            values, total, _ = self.tensor_values(tensor, limit=max_values)
        except QBinError as exc:
            return [f"<cannot decode: {exc}>"]
        chunks = [format_number(v) for v in values[:max_values]]
        lines = []
        per_line = 8
        for i in range(0, len(chunks), per_line):
            lines.append("  ".join(f"{c:>11}" for c in chunks[i:i + per_line]))
        if total > len(values):
            lines.append(f"... showing {len(values)} of {total} elements")
        return lines

    # -- graph helpers ---------------------------------------------------
    def graph_tree_roots(self) -> list[int]:
        if not self.graph:
            return []
        return self.graph.roots()

    def graph_attr_tensor(self, node: GraphNode) -> TensorInfo | None:
        for attr in node.attrs:
            if attr.key == "tensor" and isinstance(attr.value, int):
                if 0 <= attr.value < len(self.tensors):
                    return self.tensors[attr.value]
        return None

    # -- search ----------------------------------------------------------
    def search(self, query: str, limit: int = 200) -> list[SearchHit]:
        q = query.strip().lower()
        if not q:
            return []
        hits: list[SearchHit] = []

        def add(kind: str, title: str, subtitle: str, tab: str, target: Any) -> None:
            if len(hits) < limit:
                hits.append(SearchHit(kind, title, subtitle, tab, target))

        for entry in self.meta:
            if q in entry.key.lower() or q in entry.display_value().lower():
                add("meta", entry.key, entry.display_value(), "sections", None)
        for sec in self.sections:
            text = f"{sec.id} {sec.name} {sec.kind_name} 0x{sec.offset:x}"
            if q in text.lower():
                add("section", f"{sec.id} {sec.name}", f"offset 0x{sec.offset:x} size {sec.size}", "sections", sec.id)
        for idx, text in enumerate(self.strings.entries):
            if q in text.text.lower():
                add("string", f"#{idx} {text.text!r}", f"len={text.length} off={text.off}", "sections", 2)
        for tensor in self.tensors:
            text = f"{tensor.name} {tensor.dtype_name} {tensor.shape_text} {tensor.quant_name}"
            if q in text.lower():
                add("tensor", tensor.name, f"{tensor.dtype_name} {tensor.shape_text}", "tensors", tensor.id)
        if self.graph:
            for node in self.graph.nodes:
                attr_text = " ".join(f"{a.key}={a.display_value()}" for a in node.attrs)
                if q in node.name.lower() or q in node.op_name.lower() or q in attr_text.lower():
                    add("node", node.name, f"#{node.id} {node.op_name}", "graph", node.id)
            for edge in self.graph.edges:
                src = self.graph.node(edge.src_node)
                dst = self.graph.node(edge.dst_node)
                label = f"{src.name if src else edge.src_node}:{edge.src_slot} -> {dst.name if dst else edge.dst_node}:{edge.dst_slot}"
                if q in label.lower():
                    add("edge", f"edge #{edge.index}", label, "graph", edge.index)
        return hits

    # -- summaries -------------------------------------------------------
    def summary_rows(self) -> list[tuple[str, str]]:
        rows = [
            ("source", self.path or "<demo model>"),
            ("mode", "deterministic demo" if self.is_demo else "qbin v2"),
            ("sections", str(len(self.sections))),
            ("strings", str(len(self.strings))),
            ("metadata entries", str(len(self.meta))),
            ("tensors", str(len(self.tensors))),
            ("graph nodes / edges", f"{len(self.graph.nodes) if self.graph else 0} / {len(self.graph.edges) if self.graph else 0}"),
        ]
        meta = self.meta_dict()
        for key in ("format.version", "model.name", "compiler.name", "compiler.version"):
            if key in meta:
                rows.append((key, str(meta[key])))
        if self.header and not self.is_demo:
            rows.append(("file size", f"{self.header.file_size} ({format_bytes(self.header.file_size)})"))
            rows.append(("created_unix", str(self.header.created_unix)))
        return rows


def t_count_limit(tensor: TensorInfo) -> int:
    """Maximum plausible scale count for a tensor (defensive bound)."""
    elems = tensor.elems
    return max(1, min(elems, MAX_SAFE_COUNT))


def hexdump_local(data: bytes, *, max_bytes: int = 512, width: int = 16,
                  max_lines: int = 24) -> list[str]:
    from .formats import hexdump

    lines = hexdump(data, width=width, max_bytes=max_bytes)
    if len(lines) > max_lines:
        extra = len(lines) - max_lines
        lines = lines[:max_lines] + [f"... ({extra} more lines)"]
    return lines


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _parse_header(data: bytes) -> HeaderInfo:
    if len(data) < 128:
        _fail("truncated", f"file too small for QWAN binary v2 header ({len(data)} bytes)")
    fmt = "<8sHHIIIIIQQIIQQQQQQQQQ"
    unpacked = struct.unpack_from(fmt, data, 0)
    (
        magic, major, minor, header_size, section_count, flags, checksum_alg,
        header_crc, dir_off, dir_size, dir_crc, reserved0, file_size,
        footer_off, created_unix, feature_bits, first_section_off,
        reserved1, reserved2, reserved3, reserved4,
    ) = unpacked
    if magic in LEGACY_MAGICS:
        _fail("unsupported_version",
              "legacy QWAN v1/v1.1 file; migrate with docs/spec/migration-v1-to-v2.md")
    _require(magic == HEADER_MAGIC, "bad_magic", f"bad header magic {magic!r}")
    _require(major == 2, "unsupported_version", f"unsupported major version {major}")
    _require(minor == 0, "unsupported_version",
             f"unsupported minor version 2.{minor} (strict mode supports 2.0)")
    _require(header_size == 128, "bad_record_size", f"header_size={header_size}, expected 128")
    _require(section_count <= 4096, "limit_exceeded", f"section_count={section_count} > 4096")
    _require(checksum_alg == 1, "unsupported_feature", f"checksum_alg={checksum_alg}")
    _require((flags & 1) != 0, "unsupported_feature", "flags bit0 (LE) must be set")
    _require((flags & 2) != 0, "unsupported_feature", "flags bit1 (ZERO_COPY_CLEAN) must be set")
    _require((flags & ~0xF) == 0, "unsupported_feature", f"unknown header flags bits 0x{flags & ~0xF:x}")
    _require((feature_bits & ~0xFF) == 0, "unsupported_feature",
             f"unknown feature_bits 0x{feature_bits:x}")
    _require(dir_off == 128, "bad_section_bounds", f"directory_offset={dir_off}, expected 128")
    _require(dir_size == section_count * 64, "bad_section_bounds",
             f"directory_size={dir_size}, expected {section_count * 64}")
    expected_first = align64(128 + dir_size)
    _require(first_section_off == expected_first, "misaligned_section",
             f"first_section_offset={first_section_off}, expected {expected_first}")
    _require(file_size >= 192, "truncated", f"file_size={file_size} too small")
    _require(footer_off + 64 == file_size, "bad_footer",
             f"footer_offset={footer_off} inconsistent with file_size={file_size}")
    # Header CRC32C with bytes 28..31 zeroed.
    hdr = bytearray(data[:128])
    hdr[28:32] = b"\x00\x00\x00\x00"
    actual_crc = crc32c(bytes(hdr))
    _require(actual_crc == header_crc, "bad_header_crc",
             f"header CRC32C 0x{actual_crc:08x} != stored 0x{header_crc:08x}")
    return HeaderInfo(
        magic=magic, version_major=major, version_minor=minor,
        header_size=header_size, section_count=section_count, flags=flags,
        checksum_alg=checksum_alg, header_crc32c=header_crc,
        directory_offset=dir_off, directory_size=dir_size,
        directory_crc32c=dir_crc, reserved0=reserved0, file_size=file_size,
        footer_offset=footer_off, created_unix=created_unix,
        feature_bits=feature_bits, first_section_offset=first_section_off,
        reserved1=reserved1, reserved2=reserved2, reserved3=reserved3,
        reserved4=reserved4,
    )


def _parse_footer(data: bytes, header: HeaderInfo, verify_file_crc: bool) -> FooterInfo:
    start = header.footer_offset
    if start < 0 or start + 64 > len(data):
        _fail("truncated", "footer extends past end of file", offset=start)
    fmt = "<8sIIQQIIQII8s"
    (
        magic, footer_size, checksum_alg, dir_off, dir_size, dir_crc,
        footer_crc, file_size, file_crc, reserved, end_magic,
    ) = struct.unpack_from(fmt, data, start)
    _require(magic == FOOTER_MAGIC, "bad_footer", f"bad footer magic {magic!r}", offset=start)
    _require(footer_size == 64, "bad_footer", f"footer_size={footer_size}", offset=start)
    _require(checksum_alg == 1, "bad_footer", f"footer checksum_alg={checksum_alg}", offset=start)
    _require(end_magic == END_MAGIC, "bad_footer", f"bad end magic {end_magic!r}", offset=start + 56)
    _require(dir_off == header.directory_offset and dir_size == header.directory_size
             and dir_crc == header.directory_crc32c and file_size == header.file_size,
             "bad_footer", "footer fields do not match header", offset=start)
    raw_footer = bytearray(data[start:start + 64])
    raw_footer[36:40] = b"\x00\x00\x00\x00"
    actual_footer_crc = crc32c(bytes(raw_footer))
    _require(actual_footer_crc == footer_crc, "bad_footer",
             f"footer CRC32C 0x{actual_footer_crc:08x} != stored 0x{footer_crc:08x}",
             offset=start)
    if verify_file_crc:
        actual_file_crc = crc32c(data[:start])
        _require(actual_file_crc == file_crc, "bad_file_crc",
                 f"file CRC32C 0x{actual_file_crc:08x} != stored 0x{file_crc:08x}",
                 offset=start + 48)
    return FooterInfo(
        magic=magic, footer_size=footer_size, checksum_alg=checksum_alg,
        directory_offset=dir_off, directory_size=dir_size,
        directory_crc32c=dir_crc, footer_crc32c=footer_crc, file_size=file_size,
        file_crc32c=file_crc, reserved=reserved, end_magic=end_magic,
    )


def _parse_directory(data: bytes, header: HeaderInfo) -> list[SectionInfo]:
    start = header.directory_offset
    end = start + header.directory_size
    _require(end <= header.footer_offset, "bad_section_bounds",
             "directory extends past footer", offset=start)
    raw_dir = data[start:end]
    actual_dir_crc = crc32c(raw_dir)
    _require(actual_dir_crc == header.directory_crc32c, "bad_directory_crc",
             f"directory CRC32C 0x{actual_dir_crc:08x} != stored 0x{header.directory_crc32c:08x}",
             offset=start)
    fmt = "<IHHQQQIIIIQQ"
    entries: list[SectionInfo] = []
    ids: set[int] = set()
    prev_offset = -1
    prev_end = header.first_section_offset
    max_align = 1 << 20
    for i in range(header.section_count):
        vals = struct.unpack_from(fmt, raw_dir, i * 64)
        (
            sid, kind, flags, offset, size, count, crc_c, crc_i,
            alignment, payload_version, reserved0, reserved1,
        ) = vals
        entry_off = start + i * 64
        _require(sid not in ids, "duplicate_section",
                 f"duplicate section id {sid}", offset=entry_off)
        ids.add(sid)
        _require(kind in KIND_NAMES, "bad_record_size",
                 f"unknown section kind {kind} for id {sid}", section_id=sid, offset=entry_off)
        if sid in SECTION_KINDS:
            _require(kind == SECTION_KINDS[sid], "bad_record_size",
                     f"section {sid} kind {kind} != expected {SECTION_KINDS[sid]}",
                     section_id=sid, offset=entry_off)
        else:
            _require((flags & 1) == 0, "unknown_required_section",
                     f"unknown required section id {sid}", section_id=sid, offset=entry_off)
        _require((flags & ~0x3) == 0, "unsupported_feature",
                 f"invalid section flags 0x{flags:x}", section_id=sid, offset=entry_off)
        if sid in SECTION_NAMES:
            _require(payload_version <= 1, "unsupported_feature",
                     f"payload_version {payload_version} unsupported for section {sid}",
                     section_id=sid, offset=entry_off)
        _require(alignment >= 64 and alignment <= max_align
                 and (alignment & (alignment - 1)) == 0, "misaligned_section",
                 f"invalid alignment {alignment}", section_id=sid, offset=entry_off)
        req_align = max(64, alignment)
        _require(offset % req_align == 0, "misaligned_section",
                 f"offset 0x{offset:x} not aligned to {req_align}",
                 section_id=sid, offset=entry_off)
        _require(offset >= header.first_section_offset, "bad_section_bounds",
                 f"section offset 0x{offset:x} overlaps header/directory",
                 section_id=sid, offset=entry_off)
        _require(offset + size <= header.footer_offset and offset + size >= offset,
                 "bad_section_bounds",
                 f"section [{offset}, {offset + size}) outside payload area",
                 section_id=sid, offset=entry_off)
        _require(offset >= prev_offset, "bad_section_bounds",
                 "sections not sorted by ascending offset", section_id=sid, offset=entry_off)
        if entries:
            _require(offset >= prev_end, "section_overlap",
                     f"section {sid} overlaps previous section ending at 0x{prev_end:x}",
                     section_id=sid, offset=entry_off)
        entries.append(SectionInfo(
            id=sid, kind=kind, flags=flags, offset=offset, size=size,
            count=count, crc32c_val=crc_c, crc32_val=crc_i,
            alignment=alignment, payload_version=payload_version,
            reserved0=reserved0, reserved1=reserved1,
        ))
        prev_offset = offset
        prev_end = offset + size
    return entries


def _verify_section_crcs(data: bytes, sections: Iterable[SectionInfo]) -> None:
    for sec in sections:
        if not sec.known:
            continue
        payload = data[sec.offset:sec.offset + sec.size]
        actual_c = crc32c(payload)
        actual_i = crc32(payload)
        _require(actual_c == sec.crc32c_val, "bad_section_crc",
                 f"section {sec.id} {sec.name} CRC32C 0x{actual_c:08x} != stored 0x{sec.crc32c_val:08x}",
                 section_id=sec.id, offset=sec.offset)
        _require(actual_i == sec.crc32_val, "bad_section_crc",
                 f"section {sec.id} {sec.name} CRC32 0x{actual_i:08x} != stored 0x{sec.crc32_val:08x}",
                 section_id=sec.id, offset=sec.offset)


def parse_string_pool(doc: QBinDocument, data: bytes) -> StringPool:
    sec = doc.section(2)
    pool = StringPool()
    if sec is None:
        return pool
    payload = data[sec.offset:sec.offset + sec.size]
    _require(len(payload) >= 40, "bad_string_pool", "string pool smaller than header",
             section_id=2, offset=sec.offset)
    magic, version, flags, count, reserved, offsets_off, data_off, data_size = struct.unpack_from(
        "<4sHHIIQQQ", payload, 0)
    _require(magic == b"QSTR", "bad_string_pool", f"bad string pool magic {magic!r}", section_id=2)
    _require(version == 1, "bad_string_pool", f"unsupported string pool version {version}", section_id=2)
    _require(count == sec.count, "bad_string_pool",
             f"string count {count} != section count {sec.count}", section_id=2)
    _require(count <= (1 << 24) - 1, "limit_exceeded", f"string count {count} exceeds limit",
             section_id=2)
    _require(offsets_off == 40, "bad_string_pool", f"offsets_off={offsets_off}, expected 40",
             section_id=2)
    expected_data_off = align_up(40 + count * 16, 8)
    _require(data_off == expected_data_off, "bad_string_pool",
             f"data_off={data_off}, expected {expected_data_off}", section_id=2)
    _require(data_off + data_size <= len(payload), "bad_string_pool",
             "string data blob extends past section payload", section_id=2)
    entries: list[StringEntry] = []
    blob = payload[data_off:data_off + data_size]
    prev_raw: bytes | None = None
    for i in range(count):
        off, length, hash32 = struct.unpack_from("<QII", payload, 40 + i * 16)
        _require(off + length <= data_size and off + length >= off, "bad_string_pool",
                 f"string entry {i} outside data blob", section_id=2)
        _require(length <= (1 << 24) - 1, "limit_exceeded",
                 f"string {i} length {length} exceeds limit", section_id=2)
        raw = blob[off:off + length]
        if hash32:
            actual = crc32c(raw)
            _require(actual == hash32, "bad_string_pool",
                     f"string entry {i} hash32 mismatch 0x{actual:08x} != 0x{hash32:08x}",
                     section_id=2)
        if i == 0:
            _require(length == 0 and off == 0, "bad_string_pool",
                     "string entry 0 must be empty string at offset 0", section_id=2)
        if prev_raw is not None:
            _require(prev_raw < raw, "bad_string_pool",
                     f"string entries not strictly sorted/unique at id {i}", section_id=2)
        prev_raw = raw
        entries.append(StringEntry(off=off, length=length, hash32=hash32, raw=raw))
    pool.count = count
    pool.data_size = data_size
    pool.entries = entries
    return pool


def parse_meta(doc: QBinDocument, data: bytes) -> list[MetaEntry]:
    sec = doc.section(1)
    if sec is None:
        return []
    _require(sec.size == sec.count * 32, "bad_meta",
             f"Meta size {sec.size} != count*32 ({sec.count * 32})", section_id=1)
    _require(sec.count <= (1 << 20), "limit_exceeded", "meta record limit exceeded", section_id=1)
    payload = data[sec.offset:sec.offset + sec.size]
    entries: list[MetaEntry] = []
    prev_key: bytes | None = None
    for i in range(sec.count):
        key_str, value_type, flags, reserved, value_a, value_b, r2, r3, r4 = struct.unpack_from(
            "<IBBHQIIII", payload, i * 32)
        _require(flags == 0, "bad_meta", f"meta[{i}] reserved flags nonzero", section_id=1)
        key_bytes = doc.strings.get(key_str)
        _require(0 <= key_str < len(doc.strings), "bad_string_id",
                 f"meta[{i}] key_str {key_str} out of range", section_id=1)
        if prev_key is not None:
            _require(prev_key < key_bytes, "bad_meta",
                     f"meta keys not sorted/unique at record {i}", section_id=1)
        prev_key = key_bytes
        tname = META_TYPES.get(value_type)
        _require(tname is not None, "bad_meta",
                 f"meta[{i}] unknown value_type {value_type}", section_id=1)
        if value_type == 0:
            value: Any = value_a
        elif value_type == 1:
            value = struct.unpack("<q", struct.pack("<Q", value_a))[0]
        elif value_type == 2:
            value = struct.unpack("<d", struct.pack("<Q", value_a))[0]
        elif value_type == 3:
            value = bool(value_a)
        elif value_type == 4:
            _require(0 <= value_a < len(doc.strings), "bad_string_id",
                     f"meta[{i}] string value id {value_a} out of range", section_id=1)
            value = doc.strings.text(value_a)
        else:  # bytes, absolute offset into string pool data blob
            _require(value_b <= (1 << 24), "bad_meta", "meta byte value too large", section_id=1)
            pool_sec = doc.section(2)
            if pool_sec is None:
                _fail("bad_meta", "meta bytes value without string pool", section_id=1)
            # data_off is at payload offset 24
            byte_off = struct.unpack_from("<Q", data, pool_sec.offset + 24)[0]
            pool_data_size = struct.unpack_from("<Q", data, pool_sec.offset + 32)[0]
            rel = value_a - (pool_sec.offset + byte_off)
            _require(0 <= rel and rel + value_b <= pool_data_size, "bad_meta",
                     f"meta[{i}] bytes range outside string pool data", section_id=1)
            value = data[pool_sec.offset + byte_off + rel:
                         pool_sec.offset + byte_off + rel + value_b]
        entries.append(MetaEntry(
            key_str=key_str, key=key_bytes.decode("utf-8", errors="replace"),
            value_type=value_type, type_name=tname, value=value,
            raw_value_a=value_a, value_b=value_b,
        ))
    return entries


def parse_tensors(doc: QBinDocument, data: bytes) -> list[TensorInfo]:
    sec = doc.section(32)
    if sec is None:
        return []
    _require(sec.size >= 32, "bad_tensor", "TensorDirectory smaller than header", section_id=32)
    payload = data[sec.offset:sec.offset + sec.size]
    magic, version, flags, tensor_count, desc_size, data_sec_size, reserved = struct.unpack_from(
        "<4sHHIIQQ", payload, 0)
    _require(magic == b"QTEN", "bad_tensor", f"bad TensorDirectory magic {magic!r}", section_id=32)
    _require(version == 1, "bad_tensor", f"unsupported tensor directory version {version}", section_id=32)
    _require(desc_size == 128, "bad_tensor", f"descriptor_size={desc_size}", section_id=32)
    _require(tensor_count == sec.count, "bad_tensor",
             f"tensor_count {tensor_count} != section count {sec.count}", section_id=32)
    _require(tensor_count <= (1 << 24), "limit_exceeded", "tensor count limit exceeded", section_id=32)
    _require(32 + tensor_count * 128 <= sec.size, "bad_tensor",
             "TensorDirectory size smaller than header + descriptors", section_id=32)
    data_sec = doc.section(33)
    if data_sec is not None:
        _require(data_sec_size == data_sec.size, "bad_tensor",
                 f"data_section_size {data_sec_size} != section 33 size {data_sec.size}",
                 section_id=32)
    elif tensor_count:
        _fail("bad_tensor", "tensor descriptors present without TensorData section", section_id=32)
    tensors: list[TensorInfo] = []
    seen_names: set[bytes] = set()
    for i in range(tensor_count):
        base = 32 + i * 128
        name_str = struct.unpack_from("<I", payload, base + 0)[0]
        dtype = struct.unpack_from("<H", payload, base + 4)[0]
        layout = struct.unpack_from("<H", payload, base + 6)[0]
        rank = payload[base + 8]
        qscheme = payload[base + 9]
        qaxis = payload[base + 10]
        tflags = payload[base + 11]
        qgroup = payload[base + 12]
        dims = list(struct.unpack_from("<8Q", payload, base + 16))
        (data_offset, data_size, scales_offset, zero_points_offset,
         scale_count, zero_point_count, data_crc, reserved1) = struct.unpack_from(
            "<QQQQIIII", payload, base + 80)
        _require(dtype in DTYPE_NAMES, "bad_tensor",
                 f"tensor[{i}] invalid dtype {dtype}", section_id=32)
        _require(layout in LAYOUT_NAMES, "bad_tensor",
                 f"tensor[{i}] invalid layout {layout}", section_id=32)
        _require(1 <= rank <= 8, "bad_tensor",
                 f"tensor[{i}] invalid rank {rank}", section_id=32)
        _require(qscheme in QUANT_NAMES, "bad_quant",
                 f"tensor[{i}] invalid quant scheme {qscheme}", section_id=32)
        _require(all(d > 0 for d in dims[:rank]) and all(d == 0 for d in dims[rank:]),
                 "bad_tensor", f"tensor[{i}] invalid dims {dims} for rank {rank}", section_id=32)
        elem_count = 1
        for d in dims[:rank]:
            elem_count *= d
        _require(elem_count <= (1 << 48), "limit_exceeded",
                 f"tensor[{i}] element count exceeds 2^48", section_id=32)
        if dtype in (1, 5):
            expected_size = elem_count * 4
        elif dtype == 2:
            expected_size = elem_count * 2
        elif dtype in (3, 6):
            expected_size = elem_count
        else:
            expected_size = (elem_count + 1) // 2
        _require(data_size == expected_size, "bad_tensor",
                 f"tensor[{i}] data_size {data_size} != expected {expected_size}",
                 section_id=32)
        if dtype in (1, 2, 5, 6):
            _require(qscheme == 0, "bad_quant",
                     f"tensor[{i}] dtype {dtype_name(dtype)} cannot be quantized", section_id=32)
        else:
            _require(qscheme in (1, 2, 3), "bad_quant",
                     f"tensor[{i}] quantized tensor requires scheme 1..3", section_id=32)
            _require((tflags & 4) != 0, "bad_quant",
                     f"tensor[{i}] quantized tensor missing has_zero_points flag", section_id=32)
        if qscheme == 1:
            _require(scale_count == 1 and zero_point_count == 1, "bad_quant",
                     f"tensor[{i}] per-tensor needs one scale and zero point", section_id=32)
        elif qscheme == 2:
            _require(0 <= qaxis < rank, "bad_quant",
                     f"tensor[{i}] per-channel axis {qaxis} out of range", section_id=32)
            _require(scale_count == dims[qaxis] and zero_point_count == dims[qaxis],
                     "bad_quant", f"tensor[{i}] per-channel counts != dims[axis]", section_id=32)
        elif qscheme == 3:
            _require(qaxis == rank - 1, "bad_quant",
                     f"tensor[{i}] per-group axis must be rank-1", section_id=32)
            _require(16 <= qgroup <= 1024 and (qgroup & (qgroup - 1)) == 0, "bad_quant",
                     f"tensor[{i}] invalid group size {qgroup}", section_id=32)
            expected_count = (dims[qaxis] + qgroup - 1) // qgroup
            _require(scale_count == expected_count and zero_point_count == expected_count,
                     "bad_quant", f"tensor[{i}] per-group counts mismatch", section_id=32)
        if data_sec is not None:
            _require(data_offset % 64 == 0 and data_offset + data_size <= data_sec.size,
                     "bad_tensor", f"tensor[{i}] data region outside section 33",
                     section_id=32)
            if qscheme:
                _require(scales_offset % 64 == 0
                         and scales_offset + scale_count * 4 <= data_sec.size,
                         "bad_quant", f"tensor[{i}] scales outside section 33", section_id=32)
                if zero_point_count:
                    _require(zero_points_offset % 64 == 0
                             and zero_points_offset + zero_point_count * 4 <= data_sec.size,
                             "bad_quant", f"tensor[{i}] zero points outside section 33",
                             section_id=32)
            actual_crc = crc32c(data[data_sec.offset + data_offset:
                                    data_sec.offset + data_offset + data_size])
            _require(actual_crc == data_crc, "bad_tensor",
                     f"tensor[{i}] data CRC32C 0x{actual_crc:08x} != 0x{data_crc:08x}",
                     section_id=32)
        name_bytes = doc.strings.get(name_str)
        _require(0 <= name_str < len(doc.strings) and len(name_bytes) > 0, "bad_string_id",
                 f"tensor[{i}] invalid name string id {name_str}", section_id=32)
        _require(name_bytes not in seen_names, "bad_tensor",
                 f"tensor[{i}] duplicate name {name_bytes!r}", section_id=32)
        seen_names.add(name_bytes)
        tensors.append(TensorInfo(
            id=i, name=name_bytes.decode("utf-8", errors="replace"),
            name_str=name_str, dtype=dtype, layout=layout, rank=rank,
            quant_scheme=qscheme, quant_axis=qaxis, flags=tflags,
            quant_group_size=qgroup, dims=dims[:rank],
            data_offset=data_offset, data_size=data_size,
            scales_offset=scales_offset, zero_points_offset=zero_points_offset,
            scale_count=scale_count, zero_point_count=zero_point_count,
            data_crc32c=data_crc,
        ))
    return tensors


def _parse_attr_value(doc: QBinDocument, payload: bytes, attr_data: bytes,
                      idx: int, key_str: int, vtype: int, a: int, b: int) -> tuple[Any, Any]:
    _require(vtype in ATTR_TYPES, "bad_attr",
             f"attr[{idx}] unknown value_type {vtype}", section_id=51)
    tname = ATTR_TYPES[vtype]
    if vtype == 0:
        return a, a
    if vtype == 1:
        value = struct.unpack("<q", struct.pack("<Q", a))[0]
        return value, a
    if vtype == 2:
        value = struct.unpack("<d", struct.pack("<Q", a))[0]
        return value, a
    if vtype == 3:
        _require(a in (0, 1), "bad_attr", f"attr[{idx}] bool value {a}", section_id=51)
        return bool(a), a
    if vtype == 4:
        _require(0 <= a < len(doc.strings), "bad_string_id",
                 f"attr[{idx}] string id {a} out of range", section_id=51)
        return doc.strings.text(a), a
    if vtype == 5:
        return a, a  # tensor id, validated on use/display
    # arrays
    _require(b >= 1 and b <= (1 << 24), "bad_attr",
             f"attr[{idx}] invalid array length {b}", section_id=51)
    sizes = {6: 8, 7: 8, 8: 8, 9: 4}
    align = 8 if vtype in (6, 7, 8) else 4
    _require(a % align == 0, "bad_attr", f"attr[{idx}] blob offset not aligned", section_id=51)
    elem_size = sizes[vtype]
    _require(a + b * elem_size <= len(attr_data), "bad_attr",
             f"attr[{idx}] array outside GraphAttrData", section_id=52)
    raw = attr_data[a:a + b * elem_size]
    if vtype == 6:
        values = list(struct.unpack_from(f"<{b}Q", raw, 0))
    elif vtype == 7:
        values = list(struct.unpack_from(f"<{b}q", raw, 0))
    elif vtype == 8:
        values = list(struct.unpack_from(f"<{b}d", raw, 0))
    else:
        values = list(struct.unpack_from(f"<{b}I", raw, 0))
    return values, raw


def parse_graph(doc: QBinDocument, data: bytes) -> GraphData | None:
    sec_meta = doc.section(48)
    if sec_meta is None:
        if any(doc.section(i) for i in (49, 50, 51, 52)):
            _fail("bad_graph", "graph tables present without GraphMeta section 48")
        return None
    _require(sec_meta.size == 32, "bad_graph", "GraphMeta size must be 32", section_id=48)
    payload = data[sec_meta.offset:sec_meta.offset + sec_meta.size]
    magic, version, gflags, node_count, edge_count, attr_count, attr_data_size, input_count, output_count = struct.unpack_from(
        "<4sHHIIIIII", payload, 0)
    _require(magic == b"QGRF", "bad_graph", f"bad GraphMeta magic {magic!r}", section_id=48)
    _require(version == 1, "bad_graph", f"unsupported GraphMeta version {version}", section_id=48)
    _require((gflags & 1) != 0, "bad_graph", "GraphMeta must set TOPOLOGICALLY_SORTED", section_id=48)
    _require((gflags & ~0x3) == 0, "bad_graph", f"unknown GraphMeta flags 0x{gflags:x}", section_id=48)
    _require(node_count <= (1 << 24), "limit_exceeded", "node count limit exceeded", section_id=48)
    _require(edge_count <= (1 << 26), "limit_exceeded", "edge count limit exceeded", section_id=48)
    _require(attr_count <= (1 << 26), "limit_exceeded", "attr count limit exceeded", section_id=48)
    graph = GraphData(meta=GraphMeta(
        magic=magic, version=version, flags=gflags, node_count=node_count,
        edge_count=edge_count, attr_count=attr_count,
        attr_data_size=attr_data_size, input_count=input_count,
        output_count=output_count,
    ))

    sec_nodes = doc.section(49)
    sec_edges = doc.section(50)
    sec_attrs = doc.section(51)
    sec_attr_data = doc.section(52)
    for sid, count, rec_size, name in (
        (49, node_count, 64, "GraphNodes"),
        (50, edge_count, 32, "GraphEdges"),
        (51, attr_count, 32, "GraphAttrs"),
    ):
        sec = doc.section(sid)
        if count == 0:
            if sec is not None:
                _require(sec.count == 0, "bad_graph",
                         f"{name} count {sec.count} != 0", section_id=sid)
            continue
        if sec is None:
            _fail("bad_graph", f"missing {name} section {sid}", section_id=sid)
        _require(sec.count == count, "bad_graph",
                 f"{name} section count {sec.count} != meta count {count}", section_id=sid)
        _require(sec.size >= count * rec_size, "bad_graph",
                 f"{name} payload too small", section_id=sid)
    if sec_attr_data is not None:
        _require(sec_attr_data.size == attr_data_size, "bad_graph",
                 f"GraphAttrData size {sec_attr_data.size} != meta {attr_data_size}",
                 section_id=52)
        graph.attr_data = data[sec_attr_data.offset:sec_attr_data.offset + sec_attr_data.size]
    elif attr_data_size:
        _fail("bad_graph", "attr_data_size nonzero without section 52", section_id=52)

    # Nodes
    if node_count:
        assert sec_nodes is not None
        node_payload = data[sec_nodes.offset:sec_nodes.offset + node_count * 64]
        seen_names: set[bytes] = set()
        for i in range(node_count):
            base = i * 64
            name_str = struct.unpack_from("<I", node_payload, base + 0)[0]
            op = struct.unpack_from("<H", node_payload, base + 4)[0]
            nflags = struct.unpack_from("<H", node_payload, base + 6)[0]
            (in_edge_off, in_edge_count, out_count, attr_off, n_attr_count,
             reserved0) = struct.unpack_from("<IIIIII", node_payload, base + 8)
            _require(op in OP_NAMES and op != 0, "bad_graph",
                     f"node[{i}] invalid op code {op}", section_id=49)
            _require(nflags == 0, "bad_graph",
                     f"node[{i}] reserved flags nonzero", section_id=49)
            _require(0 <= name_str < len(doc.strings), "bad_string_id",
                     f"node[{i}] name string id {name_str} invalid", section_id=49)
            name_bytes = doc.strings.get(name_str)
            _require(len(name_bytes) > 0, "bad_graph",
                     f"node[{i}] empty name", section_id=49)
            _require(name_bytes not in seen_names, "bad_graph",
                     f"node[{i}] duplicate node name {name_bytes!r}", section_id=49)
            seen_names.add(name_bytes)
            _require(in_edge_off + in_edge_count <= edge_count, "bad_graph",
                     f"node[{i}] incoming edge range outside edge table", section_id=49)
            _require(attr_off + n_attr_count <= attr_count, "bad_graph",
                     f"node[{i}] attribute range outside attribute table", section_id=49)
            graph.nodes.append(GraphNode(
                id=i, name_str=name_str, name=name_bytes.decode("utf-8", errors="replace"),
                op=op, flags=nflags, in_edge_off=in_edge_off,
                in_edge_count=in_edge_count, output_count=out_count,
                attr_off=attr_off, attr_count=n_attr_count,
            ))

    # Edges
    if edge_count:
        assert sec_edges is not None
        edge_payload = data[sec_edges.offset:sec_edges.offset + edge_count * 32]
        seen_dst_slots: set[tuple[int, int]] = set()
        for i in range(edge_count):
            base = i * 32
            src_node, src_slot, eflags, dst_node, dst_slot, reserved0 = struct.unpack_from(
                "<IHHIHH", edge_payload, base)
            _require(eflags == 0, "bad_graph", f"edge[{i}] reserved flags nonzero", section_id=50)
            _require(0 <= src_node < node_count and 0 <= dst_node < node_count, "bad_graph",
                     f"edge[{i}] endpoint out of range", section_id=50)
            _require(src_node < dst_node, "bad_graph",
                     f"edge[{i}] not forward (src {src_node} >= dst {dst_node})", section_id=50)
            src = graph.nodes[src_node]
            dst = graph.nodes[dst_node]
            _require(src_slot < max(1, src.output_count), "bad_graph",
                     f"edge[{i}] src_slot {src_slot} >= outputs {src.output_count}", section_id=50)
            _require((dst_node, dst_slot) not in seen_dst_slots, "bad_graph",
                     f"edge[{i}] duplicate destination slot {dst_node}:{dst_slot}", section_id=50)
            seen_dst_slots.add((dst_node, dst_slot))
            edge = GraphEdge(index=i, src_node=src_node, src_slot=src_slot,
                             dst_node=dst_node, dst_slot=dst_slot, flags=eflags)
            graph.edges.append(edge)
            dst.incoming.append(edge)
            src.outgoing.append(edge)
        # Incoming edge slices must match node ranges.
        for node in graph.nodes:
            expected = list(range(node.in_edge_off, node.in_edge_off + node.in_edge_count))
            actual = [e.index for e in node.incoming]
            _require(actual == expected, "bad_graph",
                     f"node {node.id} incoming edges not contiguous at declared range",
                     section_id=50)

    # Attributes
    if attr_count:
        assert sec_attrs is not None
        attr_payload = data[sec_attrs.offset:sec_attrs.offset + attr_count * 32]
        for i in range(attr_count):
            base = i * 32
            key_str, vtype, aflags, reserved = struct.unpack_from("<IBBH", attr_payload, base)
            a, b, c = struct.unpack_from("<QQQ", attr_payload, base + 8)
            _require(aflags == 0 and c == 0, "bad_attr",
                     f"attr[{i}] reserved fields nonzero", section_id=51)
            _require(0 <= key_str < len(doc.strings), "bad_string_id",
                     f"attr[{i}] key string id {key_str} invalid", section_id=51)
            key = doc.strings.text(key_str)
            value, raw_value = _parse_attr_value(
                doc, attr_payload, graph.attr_data, i, key_str, vtype, a, b)
            graph.attrs.append(GraphAttr(
                index=i, key_str=key_str, key=key, value_type=vtype,
                type_name=ATTR_TYPES[vtype], a=a, b=b, value=value,
                raw_value=raw_value,
            ))
        for node in graph.nodes:
            node.attrs = graph.attrs[node.attr_off:node.attr_off + node.attr_count]

    # Structural graph requirements (softened for partial/demo files only when empty).
    if node_count:
        _require(any(n.op == 1 for n in graph.nodes), "bad_graph",
                 "graph has no INPUT node", section_id=49)
        _require(any(n.op == 2 for n in graph.nodes), "bad_graph",
                 "graph has no OUTPUT node", section_id=49)
    return graph


def _check_declared_sections(doc: QBinDocument) -> None:
    """Check grouped feature dependencies declared by present sections."""
    sec_ids = {sec.id for sec in doc.sections}
    # Graph group: graph meta requires nodes/edges tables when counts are > 0.
    if doc.graph is not None and doc.graph.meta.node_count:
        _require(49 in sec_ids and 50 in sec_ids, "bad_graph",
                 "GraphMeta present without GraphNodes/GraphEdges", section_id=48)
    # Tensors group: 32 with tensors requires 33.
    tsec = doc.section(32)
    if tsec is not None and tsec.count:
        _require(33 in sec_ids, "bad_tensor",
                 "tensor descriptors present without TensorData", section_id=32)
    # String pool / Meta required for all non-empty files; minimal spec allows
    # files without tensor/graph/index/tokenizer sections but all files must
    # contain Strings and Meta.
    if not doc.sections and not doc.is_demo:
        return
    _require(2 in sec_ids, "bad_string_pool", "missing required Strings section 2", section_id=2)
    _require(1 in sec_ids, "bad_meta", "missing required Meta section 1", section_id=1)


def parse_qbin_bytes(data: bytes, *, path: str | None = None,
                     verify_section_crcs: bool = True,
                     verify_file_crc: bool = True) -> QBinDocument:
    header = _parse_header(data)
    footer = _parse_footer(data, header, verify_file_crc=verify_file_crc)
    sections = _parse_directory(data, header)
    if verify_section_crcs:
        _verify_section_crcs(data, sections)
    doc = QBinDocument(path=path, header=header, footer=footer,
                       sections=sections, raw=data)
    doc.strings = parse_string_pool(doc, data)
    doc.meta = parse_meta(doc, data)
    doc.tensors = parse_tensors(doc, data)
    doc.graph = parse_graph(doc, data)
    _check_declared_sections(doc)
    return doc


def load_qbin(path: str, *, verify_section_crcs: bool = True,
              verify_file_crc: bool = True) -> QBinDocument:
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise QBinIOError("io_error", f"cannot stat {path}: {exc}") from exc
    if size < 192:
        raise QBinError("truncated", f"{path} is only {size} bytes; minimum qbin v2 size is 192")
    if size > (1 << 31):
        raise QBinError("limit_exceeded",
                        f"{path} is {format_bytes(size)}; explorer refuses files over 2 GiB")
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise QBinIOError("io_error", f"cannot read {path}: {exc}") from exc
    return parse_qbin_bytes(data, path=path, verify_section_crcs=verify_section_crcs,
                            verify_file_crc=verify_file_crc)


__all__ = [
    "HEADER_MAGIC", "FOOTER_MAGIC", "END_MAGIC", "SECTION_NAMES",
    "SECTION_KINDS", "KIND_NAMES", "OP_NAMES", "META_TYPES", "ATTR_TYPES",
    "HeaderInfo", "FooterInfo", "SectionInfo", "StringEntry", "StringPool",
    "MetaEntry", "TensorInfo", "GraphAttr", "GraphNode", "GraphEdge",
    "GraphMeta", "GraphData", "SearchHit", "QBinDocument", "parse_qbin_bytes",
    "load_qbin", "parse_string_pool", "parse_meta", "parse_tensors",
    "parse_graph", "hexdump_local",
]
