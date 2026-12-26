"""Deterministic built-in demo model for ``qwan inspect model``.

The demo is generated in memory (no external files, no network) and produces
a small transformer-like graph with float, int8 and int4 tensors so every
explorer view (graph tree, layers, sections/hex, histograms, activations)
has meaningful content.
"""

from __future__ import annotations

import math
import random
import struct

from .formats import align_up, crc32, crc32c, format_number
from .qbin import (
    ATTR_TYPES,
    GraphAttr,
    GraphData,
    GraphEdge,
    GraphMeta,
    GraphNode,
    HeaderInfo,
    MetaEntry,
    QBinDocument,
    SectionInfo,
    StringEntry,
    StringPool,
    TensorInfo,
)

ATTR_TYPE_CODES = {v: k for k, v in ATTR_TYPES.items()}


class _AttrData:
    def __init__(self) -> None:
        self.buf = bytearray()

    def add(self, fmt: str, values: list, align: int = 8) -> int:
        while len(self.buf) % align:
            self.buf.append(0)
        off = len(self.buf)
        self.buf.extend(struct.pack(fmt, *values))
        return off


def _f32_bytes(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}f", *values)


def _gauss_values(rng: random.Random, count: int, sigma: float) -> list[float]:
    return [rng.gauss(0.0, sigma) for _ in range(count)]


def build_demo_document() -> QBinDocument:
    rng = random.Random(0x5157414E)  # "QWAN"
    section33 = bytearray()
    packer = struct.Struct("<f")
    ipacker = struct.Struct("<i")

    def alloc(blob: bytes, align: int = 64) -> int:
        while len(section33) % align:
            section33.append(0)
        off = len(section33)
        section33.extend(blob)
        return off

    tensors: list[TensorInfo] = []

    def add_float_tensor(name: str, shape: list[int], values: list[float]) -> None:
        raw = _f32_bytes(values)
        off = alloc(raw)
        tensors.append(TensorInfo(
            id=len(tensors), name=name, name_str=0, dtype=1, layout=0,
            rank=len(shape), quant_scheme=0, quant_axis=0,
            flags=1 if name.endswith(("weight", "gamma", "beta", "emb")) else 0,
            quant_group_size=0, dims=shape, data_offset=off,
            data_size=len(raw), scales_offset=0, zero_points_offset=0,
            scale_count=0, zero_point_count=0,
            data_crc32c=crc32c(raw),
        ))

    def add_quant_tensor(name: str, shape: list[int], dtype: int,
                         q_values: list[int], scales: list[float],
                         zps: list[int], scheme: int, axis: int,
                         group_size: int = 0) -> None:
        if dtype == 3:  # i8
            raw = struct.pack(f"<{len(q_values)}b", *q_values)
        else:  # i4 packed nibbles
            raw_buf = bytearray()
            for i in range(0, len(q_values), 2):
                lo = q_values[i] & 0xF
                hi = (q_values[i + 1] & 0xF) if i + 1 < len(q_values) else 0
                raw_buf.append(lo | (hi << 4))
            raw = bytes(raw_buf)
        data_off = alloc(raw)
        scale_raw = _f32_bytes(scales)
        scale_off = alloc(scale_raw)
        zp_raw = struct.pack(f"<{len(zps)}i", *zps)
        zp_off = alloc(zp_raw)
        tensors.append(TensorInfo(
            id=len(tensors), name=name, name_str=0, dtype=dtype, layout=0,
            rank=len(shape), quant_scheme=scheme, quant_axis=axis,
            flags=1 | 4, quant_group_size=group_size, dims=shape,
            data_offset=data_off, data_size=len(raw),
            scales_offset=scale_off, zero_points_offset=zp_off,
            scale_count=len(scales), zero_point_count=len(zps),
            data_crc32c=crc32c(raw),
        ))

    # Embedding tables and norms.
    add_float_tensor("token_emb.weight", [64, 32], [
        math.sin(i * 0.13) * 0.7 + rng.gauss(0, 0.05) for i in range(64 * 32)
    ])
    add_float_tensor("pos_emb.weight", [32, 32], [
        math.cos(i * 0.21) * 0.5 + rng.gauss(0, 0.04) for i in range(32 * 32)
    ])
    add_float_tensor("norm1.gamma", [32], [1.0 + 0.02 * (i % 7) for i in range(32)])
    add_float_tensor("norm1.beta", [32], [0.01 * ((i % 5) - 2) for i in range(32)])
    for name in ("attn.q.weight", "attn.k.weight", "attn.v.weight", "attn.o.weight"):
        add_float_tensor(name, [32, 32], _gauss_values(rng, 32 * 32, 0.08))

    # int8 per-tensor quantized up projection.
    up_q = [rng.randint(-64, 63) for _ in range(64 * 32)]
    add_quant_tensor("mlp.up.weight", [64, 32], 3, up_q, [0.014], [3], 1, 0)

    # int4 per-group quantized down projection: 32 rows x 64 cols, groups of 32.
    down_q = [rng.randint(-8, 7) for _ in range(32 * 64)]
    down_scales = [0.02 + 0.005 * ((g * 7) % 5) for g in range(64)]
    down_zps = [((g * 3) % 5) - 2 for g in range(64)]
    add_quant_tensor("mlp.down.weight", [32, 64], 4, down_q, down_scales,
                     down_zps, 3, 1, 32)
    add_float_tensor("lm_head.weight", [64, 32], _gauss_values(rng, 64 * 32, 0.09))

    # ------------------------------------------------------------------
    # Graph definition
    # ------------------------------------------------------------------
    nodes_plan: list[tuple[str, str, list[tuple[int, int]], int, list[tuple[str, str, object]]]] = []

    def node(name: str, op: str, inputs: list[tuple[int, int]], outputs: int = 1,
             attrs: list[tuple[str, str, object]] | None = None) -> int:
        idx = len(nodes_plan)
        nodes_plan.append((name, op, inputs, outputs, attrs or []))
        return idx

    inp = node("input_ids", "INPUT", [], attrs=[
        ("dtype", "u64", 5), ("shape", "u32[]", [1, 16]),
    ])
    pos = node("positions", "INPUT", [], attrs=[
        ("dtype", "u64", 5), ("shape", "u32[]", [1, 16]),
    ])
    token_emb = node("token_emb.weight", "CONST", [], attrs=[("tensor", "tensor", 0)])
    pos_emb = node("pos_emb.weight", "CONST", [], attrs=[("tensor", "tensor", 1)])
    emb = node("embedding", "EMBEDDING", [(inp, 0), (token_emb, 0)], attrs=[
        ("vocab_size", "u64", 64), ("dim", "u64", 32), ("padding_idx", "i64", -1),
    ])
    pos_emb_op = node("pos_embedding", "EMBEDDING", [(pos, 0), (pos_emb, 0)], attrs=[
        ("vocab_size", "u64", 32), ("dim", "u64", 32), ("padding_idx", "i64", -1),
    ])
    add0 = node("embed_add", "ADD", [(emb, 0), (pos_emb_op, 0)])
    gamma = node("norm1.gamma", "CONST", [], attrs=[("tensor", "tensor", 2)])
    beta = node("norm1.beta", "CONST", [], attrs=[("tensor", "tensor", 3)])
    norm = node("norm1", "LAYERNORM", [(add0, 0), (gamma, 0), (beta, 0)], attrs=[
        ("axis", "i64", -1), ("eps", "f64", 1e-5),
    ])
    qw = node("attn.q.weight", "CONST", [], attrs=[("tensor", "tensor", 4)])
    kw = node("attn.k.weight", "CONST", [], attrs=[("tensor", "tensor", 5)])
    vw = node("attn.v.weight", "CONST", [], attrs=[("tensor", "tensor", 6)])
    q = node("q_proj", "LINEAR", [(norm, 0), (qw, 0)], attrs=[("has_bias", "bool", False)])
    k = node("k_proj", "LINEAR", [(norm, 0), (kw, 0)], attrs=[("has_bias", "bool", False)])
    v = node("v_proj", "LINEAR", [(norm, 0), (vw, 0)], attrs=[("has_bias", "bool", False)])
    attn = node("attention", "ATTENTION", [(q, 0), (k, 0), (v, 0)], attrs=[
        ("num_heads", "u64", 4), ("num_kv_heads", "u64", 2),
        ("head_dim", "u64", 8), ("scale", "f64", 0.0), ("causal", "bool", True),
    ])
    ow = node("attn.o.weight", "CONST", [], attrs=[("tensor", "tensor", 7)])
    o_proj = node("o_proj", "LINEAR", [(attn, 0), (ow, 0)], attrs=[("has_bias", "bool", False)])
    res0 = node("attn_residual", "ADD", [(norm, 0), (o_proj, 0)])
    upw = node("mlp.up.weight", "CONST", [], attrs=[("tensor", "tensor", 8)])
    up = node("mlp_up", "LINEAR", [(res0, 0), (upw, 0)], attrs=[("has_bias", "bool", False)])
    gelu = node("mlp_gelu", "GELU", [(up, 0)], attrs=[("approximate", "string", "tanh")])
    downw = node("mlp.down.weight", "CONST", [], attrs=[("tensor", "tensor", 9)])
    down = node("mlp_down", "LINEAR", [(gelu, 0), (downw, 0)], attrs=[("has_bias", "bool", False)])
    res1 = node("mlp_residual", "ADD", [(res0, 0), (down, 0)])
    lmw = node("lm_head.weight", "CONST", [], attrs=[("tensor", "tensor", 10)])
    logits = node("logits", "LINEAR", [(res1, 0), (lmw, 0)], attrs=[("has_bias", "bool", False)])
    node("logits_out", "OUTPUT", [(logits, 0)], outputs=0)

    # Build string pool deterministically: sorted unique byte strings.
    all_strings: set[str] = {""}
    for name, _op, _inputs, _outputs, attrs in nodes_plan:
        all_strings.add(name)
        for key, atype, val in attrs:
            all_strings.add(key)
            if atype == "string":
                all_strings.add(str(val))
    for meta_key, meta_val in _demo_meta_items():
        all_strings.add(meta_key)
        if isinstance(meta_val, str):
            all_strings.add(meta_val)
    for t in tensors:
        all_strings.add(t.name)
    all_strings.add("demo-seed")
    sorted_strings = sorted((s.encode("utf-8") for s in all_strings))
    str_map = {raw: i for i, raw in enumerate(sorted_strings)}
    string_entries = []
    string_data = bytearray()
    for raw in sorted_strings:
        off = len(string_data)
        string_data.extend(raw)
        string_entries.append(StringEntry(
            off=off, length=len(raw), hash32=crc32c(raw) if raw else 0, raw=raw,
        ))
    pool = StringPool(count=len(string_entries), data_size=len(string_data),
                      entries=string_entries)
    str_id = lambda text: str_map[text.encode("utf-8")]

    # Assign names/strings to tensors.
    for t in tensors:
        t.name_str = str_id(t.name)

    # Build attributes/edges/nodes.
    attr_data = _AttrData()
    attrs_out: list[GraphAttr] = []
    nodes_out: list[GraphNode] = []
    edges_out: list[GraphEdge] = []
    op_codes = {name: code for code, name in _op_table().items()}

    for nid, (name, op, inputs, outputs, attrs) in enumerate(nodes_plan):
        attr_off = len(attrs_out)
        for key, atype, val in attrs:
            vtype = ATTR_TYPE_CODES[atype]
            if atype == "u64":
                a, b = int(val), 0
            elif atype == "i64":
                a = struct.unpack("<Q", struct.pack("<q", int(val)))[0]
                b = 0
            elif atype == "f64":
                a = struct.unpack("<Q", struct.pack("<d", float(val)))[0]
                b = 0
            elif atype == "bool":
                a, b = (1 if val else 0), 0
            elif atype == "string":
                a, b = str_id(str(val)), 0
            elif atype == "tensor":
                a, b = int(val), 0
            elif atype == "u64[]":
                vals = [int(x) for x in val]  # type: ignore[union-attr]
                a = attr_data.add(f"<{len(vals)}Q", vals, 8)
                b = len(vals)
            elif atype == "i64[]":
                vals = [int(x) for x in val]  # type: ignore[union-attr]
                a = attr_data.add(f"<{len(vals)}q", vals, 8)
                b = len(vals)
            elif atype == "u32[]":
                vals = [int(x) for x in val]  # type: ignore[union-attr]
                a = attr_data.add(f"<{len(vals)}I", vals, 4)
                b = len(vals)
            else:
                raise ValueError(f"unsupported demo attr type {atype}")
            if vtype == 1:
                value = int(val)
            elif vtype == 2:
                value = float(val)
            elif vtype == 3:
                value = bool(val)
            elif vtype == 4:
                value = str(val)
            else:
                value = val
            attrs_out.append(GraphAttr(
                index=len(attrs_out), key_str=str_id(key), key=key,
                value_type=vtype, type_name=atype, a=a, b=b, value=value,
                raw_value=a,
            ))
        in_edge_off = len(edges_out)
        node_obj = GraphNode(
            id=nid, name_str=str_id(name), name=name, op=op_codes[op],
            flags=0, in_edge_off=in_edge_off, in_edge_count=len(inputs),
            output_count=outputs, attr_off=attr_off, attr_count=len(attrs),
        )
        nodes_out.append(node_obj)
        for slot, (src, src_slot) in enumerate(inputs):
            edge = GraphEdge(index=len(edges_out), src_node=src, src_slot=src_slot,
                             dst_node=nid, dst_slot=slot)
            edges_out.append(edge)
            node_obj.incoming.append(edge)
            nodes_out[src].outgoing.append(edge)
        node_obj.attrs = attrs_out[attr_off:attr_off + len(attrs)]

    graph = GraphData(
        meta=GraphMeta(
            version=1, flags=1, node_count=len(nodes_out),
            edge_count=len(edges_out), attr_count=len(attrs_out),
            attr_data_size=len(attr_data.buf),
            input_count=sum(1 for n in nodes_out if n.op == 1),
            output_count=sum(1 for n in nodes_out if n.op == 2),
        ),
        nodes=nodes_out, edges=edges_out, attrs=attrs_out,
        attr_data=bytes(attr_data.buf),
    )

    # Metadata entries sorted by key.
    meta_entries: list[MetaEntry] = []
    for key in sorted(_demo_meta_items()):
        value = _demo_meta_items()[key]
        if isinstance(value, str):
            vtype = 4
            raw_a = str_id(value)
            value_display: object = value
            type_name = "string"
        elif isinstance(value, bool):
            vtype = 3
            raw_a = int(value)
            value_display = value
            type_name = "bool"
        elif isinstance(value, int):
            vtype = 0
            raw_a = value
            value_display = value
            type_name = "u64"
        else:
            vtype = 2
            raw_a = struct.unpack("<Q", struct.pack("<d", float(value)))[0]
            value_display = float(value)
            type_name = "f64"
        meta_entries.append(MetaEntry(
            key_str=str_id(key), key=key, value_type=vtype, type_name=type_name,
            value=value_display, raw_value_a=raw_a, value_b=0,
        ))

    # ------------------------------------------------------------------
    # Synthetic section payloads & document
    # ------------------------------------------------------------------
    payloads: dict[int, bytes] = {}
    counts: dict[int, int] = {}
    blob_flags: set[int] = {33, 52}

    # Strings section payload.
    offsets_off = 40
    data_off = align_up(40 + len(string_entries) * 16, 8)
    sp = bytearray()
    sp.extend(struct.pack("<4sHHIIQQQ", b"QSTR", 1, 0, len(string_entries), 0,
                          offsets_off, data_off, len(string_data)))
    for entry in string_entries:
        sp.extend(struct.pack("<QII", entry.off, entry.length, entry.hash32))
    while len(sp) < data_off:
        sp.append(0)
    sp.extend(string_data)
    payloads[2] = bytes(sp)
    counts[2] = len(string_entries)

    # Meta section payload.
    mp = bytearray()
    for entry in meta_entries:
        mp.extend(struct.pack("<IBBHQIIII", entry.key_str, entry.value_type, 0, 0,
                              entry.raw_value_a, 0, 0, 0, 0))
    payloads[1] = bytes(mp)
    counts[1] = len(meta_entries)

    # Tensor directory payload.
    td = bytearray(struct.pack("<4sHHIIQQ", b"QTEN", 1, 0, len(tensors), 128,
                               len(section33), 0))
    for t in tensors:
        rec = bytearray(128)
        struct.pack_into("<IHH", rec, 0, t.name_str, t.dtype, t.layout)
        rec[8] = t.rank
        rec[9] = t.quant_scheme
        rec[10] = t.quant_axis
        rec[11] = t.flags
        rec[12] = t.quant_group_size
        dims8 = list(t.dims) + [0] * (8 - len(t.dims))
        struct.pack_into("<8Q", rec, 16, *dims8)
        struct.pack_into("<QQQQIIII", rec, 80, t.data_offset, t.data_size,
                         t.scales_offset, t.zero_points_offset,
                         t.scale_count, t.zero_point_count,
                         t.data_crc32c, 0)
        td.extend(rec)
    payloads[32] = bytes(td)
    counts[32] = len(tensors)
    payloads[33] = bytes(section33)
    counts[33] = 0

    # Graph tables payloads.
    gm = struct.pack("<4sHHIIIIII", b"QGRF", 1, graph.meta.flags,
                     graph.meta.node_count, graph.meta.edge_count,
                     graph.meta.attr_count, graph.meta.attr_data_size,
                     graph.meta.input_count, graph.meta.output_count)
    payloads[48] = gm
    counts[48] = 1
    nb = bytearray()
    for n in nodes_out:
        nb.extend(struct.pack("<IHHIIIIIIQQQQ", n.name_str, n.op, n.flags,
                              n.in_edge_off, n.in_edge_count, n.output_count,
                              n.attr_off, n.attr_count, 0, 0, 0, 0, 0))
    payloads[49] = bytes(nb)
    counts[49] = len(nodes_out)
    eb = bytearray()
    for e in edges_out:
        eb.extend(struct.pack("<IHHIHHIIQ", e.src_node, e.src_slot, 0,
                              e.dst_node, e.dst_slot, 0, 0, 0, 0))
    payloads[50] = bytes(eb)
    counts[50] = len(edges_out)
    ab = bytearray()
    for a in attrs_out:
        ab.extend(struct.pack("<IBBHQQQ", a.key_str, a.value_type, 0, 0,
                              a.a, a.b, 0))
    payloads[51] = bytes(ab)
    counts[51] = len(attrs_out)
    payloads[52] = graph.attr_data
    counts[52] = 0

    kind_map = {1: 1, 2: 2, 32: 4, 33: 4, 48: 5, 49: 5, 50: 5, 51: 5, 52: 5}
    sections: list[SectionInfo] = []
    first_section = align_up(128 + 9 * 64, 64)
    offset = first_section
    for sid in (1, 2, 32, 33, 48, 49, 50, 51, 52):
        payload = payloads[sid]
        flags = 2 if sid in blob_flags else 0
        sections.append(SectionInfo(
            id=sid, kind=kind_map[sid], flags=flags, offset=offset,
            size=len(payload), count=counts[sid],
            crc32c_val=crc32c(payload), crc32_val=crc32(payload), alignment=64,
            payload_version=1, payload=payload,
        ))
        offset = align_up(offset + len(payload), 64)

    header = HeaderInfo(
        section_count=len(sections), flags=3 | 4 | 8, file_size=offset + 64,
        footer_offset=offset, created_unix=0, feature_bits=0x1F,
        first_section_offset=first_section, directory_size=len(sections) * 64,
    )

    doc = QBinDocument(
        path=None, header=header, sections=sections, strings=pool,
        meta=meta_entries, tensors=tensors, graph=graph, raw=None,
        is_demo=True,
    )
    return doc


def _demo_meta_items() -> dict[str, object]:
    return {
        "build.created_unix": 0,
        "compiler.name": "qwan-compile",
        "compiler.version": "2.0.0",
        "format.version": "2.0",
        "graph.hash": "demo-graph-0001",
        "model.name": "qwan-demo-tiny",
    }


def _op_table() -> dict[int, str]:
    from .qbin import OP_NAMES

    return dict(OP_NAMES)


def demo_activation_shape(node_name: str, op_name: str | None = None,
                          attrs: dict | None = None) -> list[int]:
    """Pick a deterministic plausible activation shape for a demo node."""
    attrs = attrs or {}
    if op_name == "INPUT":
        shape = attrs.get("shape")
        if isinstance(shape, list) and shape:
            return [int(d) if int(d) > 0 else 1 for d in shape]
    if op_name == "CONST":
        return [8, 16]
    if op_name == "ATTENTION":
        return [4, 8, 8]
    if op_name == "LAYERNORM":
        return [1, 16, 32]
    if op_name == "LINEAR":
        if "mlp_up" in node_name or "up" in node_name:
            return [1, 16, 64]
        if "lm" in node_name or "logits" in node_name:
            return [1, 16, 64]
        return [1, 16, 32]
    if op_name in ("ADD", "MUL"):
        return [1, 16, 32]
    if op_name == "OUTPUT":
        return [1, 16, 64]
    return [8, 16]


def demo_activation_values(seed_text: str, shape: list[int], *, max_values: int = 4096) -> list[float]:
    """Generate deterministic activation-like values from a node name."""
    total = 1
    for dim in shape:
        total *= max(1, int(dim))
    total = min(total, max_values)
    seed = 2166136261
    for ch in seed_text.encode("utf-8"):
        seed = ((seed ^ ch) * 16777619) & 0xFFFFFFFF
    rng = random.Random(seed)
    values: list[float] = []
    row = max(1, shape[-1]) if shape else 16
    for i in range(total):
        col = i % row
        cycle = 0.5 * math.sin(col * 0.35) + 0.25 * math.cos(i * 0.017 + (seed % 17))
        v = cycle + rng.gauss(0.0, 0.18)
        if i % 7 == 0:
            v = max(v, 0.0)
        values.append(round(v, 6))
    return values


def demo_activation_text(seed_text: str, shape: list[int]) -> str:
    values = demo_activation_values(seed_text, shape, max_values=512)
    return " ".join(format_number(v) for v in values[:32])


__all__ = [
    "build_demo_document", "demo_activation_shape", "demo_activation_values",
    "demo_activation_text",
]
