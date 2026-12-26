"""Comparison helpers for two qbin banks (A ↔ B)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .qbin_reader import (
    QbinReader,
    human_size,
    format_shape,
)


@dataclass
class FieldChange:
    field: str
    old: Any
    new: Any

    def to_dict(self) -> Dict[str, Any]:
        return {"field": self.field, "old": self.old, "new": self.new}

    def text(self) -> str:
        return f"{self.field}: {self.old!r} -> {self.new!r}"


@dataclass
class SectionDiff:
    section_id: int
    name: str
    status: str  # added | removed | changed
    changes: List[FieldChange] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "section_id": self.section_id,
            "name": self.name,
            "status": self.status,
            "changes": [c.to_dict() for c in self.changes],
        }


@dataclass
class TensorDiff:
    name: str
    status: str  # added | removed | changed
    changes: List[FieldChange] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "changes": [c.to_dict() for c in self.changes],
        }


@dataclass
class MetaDiff:
    key: str
    status: str  # added | removed | changed
    old: Any = None
    new: Any = None

    def to_dict(self) -> Dict[str, Any]:
        return {"key": self.key, "status": self.status, "old": self.old, "new": self.new}


@dataclass
class BankComparison:
    a_path: str
    b_path: str
    identical: bool
    header_changes: List[FieldChange] = field(default_factory=list)
    section_diffs: List[SectionDiff] = field(default_factory=list)
    metadata_diffs: List[MetaDiff] = field(default_factory=list)
    tensor_diffs: List[TensorDiff] = field(default_factory=list)
    graph_changes: List[FieldChange] = field(default_factory=list)
    string_diff: Dict[str, Any] = field(default_factory=dict)
    stats_included: bool = False

    @property
    def total_differences(self) -> int:
        return (
            len(self.header_changes)
            + len(self.section_diffs)
            + len(self.metadata_diffs)
            + len(self.tensor_diffs)
            + len(self.graph_changes)
            + (1 if self.string_diff.get("changed") else 0)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "a_path": self.a_path,
            "b_path": self.b_path,
            "identical": self.identical,
            "total_differences": self.total_differences,
            "header_changes": [c.to_dict() for c in self.header_changes],
            "section_diffs": [d.to_dict() for d in self.section_diffs],
            "metadata_diffs": [d.to_dict() for d in self.metadata_diffs],
            "tensor_diffs": [d.to_dict() for d in self.tensor_diffs],
            "graph_changes": [c.to_dict() for c in self.graph_changes],
            "string_diff": self.string_diff,
            "stats_included": self.stats_included,
        }


def _meta_value(entry: Any) -> Any:
    value = entry.value
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        return f"<{len(raw)} bytes:{raw[:16].hex()}>"
    return value


def _compare_tensor(
    a_t: Any,
    b_t: Any,
    a_reader: QbinReader,
    b_reader: QbinReader,
    include_stats: bool,
    max_stats_samples: int,
) -> List[FieldChange]:
    fields: List[FieldChange] = []
    pairs = [
        ("dtype", a_t.dtype_name, b_t.dtype_name),
        ("shape", list(a_t.shape), list(b_t.shape)),
        ("layout", a_t.layout, b_t.layout),
        ("quant_scheme", a_t.quant_name, b_t.quant_name),
        ("quant_axis", a_t.quant_axis, b_t.quant_axis),
        ("quant_group_size", a_t.quant_group_size, b_t.quant_group_size),
        ("flags", sorted(a_t.flag_names), sorted(b_t.flag_names)),
        ("data_size", a_t.data_size, b_t.data_size),
        ("scale_count", a_t.scale_count, b_t.scale_count),
        ("zero_point_count", a_t.zero_point_count, b_t.zero_point_count),
        ("data_crc32c", f"0x{a_t.data_crc32c:08x}", f"0x{b_t.data_crc32c:08x}"),
    ]
    for name, old, new in pairs:
        if old != new:
            fields.append(FieldChange(name, old, new))
    if include_stats:
        try:
            sa = a_reader.tensor_stats(a_t, max_samples=max_stats_samples)
            sb = b_reader.tensor_stats(b_t, max_samples=max_stats_samples)
        except Exception:
            sa = sb = None
        if sa is not None and sb is not None:
            for name in ("mean", "std", "min", "max"):
                old = getattr(sa, name)
                new = getattr(sb, name)
                if old is None or new is None:
                    if old != new:
                        fields.append(FieldChange(f"stats.{name}", old, new))
                else:
                    if abs(float(old) - float(new)) > 1e-9 * max(1.0, abs(float(old)), abs(float(new))):
                        fields.append(FieldChange(f"stats.{name}", old, new))
    return fields


def compare_readers(
    a: QbinReader,
    b: QbinReader,
    *,
    include_stats: bool = False,
    max_stats_samples: int = 4096,
) -> BankComparison:
    comparison = BankComparison(
        a_path=str(a.path),
        b_path=str(b.path),
        identical=True,
        stats_included=include_stats,
    )

    header_pairs = [
        ("version", a.header.version, b.header.version),
        ("file_size", a.header.file_size, b.header.file_size),
        ("section_count", a.header.section_count, b.header.section_count),
        ("feature_bits", sorted(a.header.feature_names), sorted(b.header.feature_names)),
        ("created_unix", a.header.created_unix, b.header.created_unix),
    ]
    for name, old, new in header_pairs:
        if old != new:
            comparison.header_changes.append(FieldChange(name, old, new))

    # Sections by id.
    a_secs = {s.id: s for s in a.sections}
    b_secs = {s.id: s for s in b.sections}
    for sid in sorted(set(a_secs) | set(b_secs)):
        a_s = a_secs.get(sid)
        b_s = b_secs.get(sid)
        if a_s is None and b_s is not None:
            comparison.section_diffs.append(SectionDiff(sid, b_s.name, "added"))
            continue
        if b_s is None and a_s is not None:
            comparison.section_diffs.append(SectionDiff(sid, a_s.name, "removed"))
            continue
        assert a_s is not None and b_s is not None
        changes: List[FieldChange] = []
        for name in ("kind", "flags", "size", "count", "crc32c", "crc32", "payload_version"):
            old = getattr(a_s, name)
            new = getattr(b_s, name)
            if old != new:
                if name in ("crc32c", "crc32"):
                    old = f"0x{old:08x}"
                    new = f"0x{new:08x}"
                changes.append(FieldChange(name, old, new))
        if changes:
            comparison.section_diffs.append(SectionDiff(sid, a_s.name, "changed", changes))

    # Metadata by key.
    a_meta = {e.key: e for e in a.metadata}
    b_meta = {e.key: e for e in b.metadata}
    for key in sorted(set(a_meta) | set(b_meta)):
        a_m = a_meta.get(key)
        b_m = b_meta.get(key)
        if a_m is None and b_m is not None:
            comparison.metadata_diffs.append(MetaDiff(key, "added", new=_meta_value(b_m)))
        elif b_m is None and a_m is not None:
            comparison.metadata_diffs.append(MetaDiff(key, "removed", old=_meta_value(a_m)))
        elif a_m is not None and b_m is not None:
            va, vb = _meta_value(a_m), _meta_value(b_m)
            if va != vb or a_m.type_name != b_m.type_name:
                comparison.metadata_diffs.append(MetaDiff(key, "changed", old=va, new=vb))

    # Tensors by name.
    a_tensors = {t.name: t for t in a.tensors}
    b_tensors = {t.name: t for t in b.tensors}
    for name in sorted(set(a_tensors) | set(b_tensors)):
        a_t = a_tensors.get(name)
        b_t = b_tensors.get(name)
        if a_t is None and b_t is not None:
            comparison.tensor_diffs.append(TensorDiff(name, "added"))
        elif b_t is None and a_t is not None:
            comparison.tensor_diffs.append(TensorDiff(name, "removed"))
        elif a_t is not None and b_t is not None:
            changes = _compare_tensor(a_t, b_t, a, b, include_stats, max_stats_samples)
            if changes:
                comparison.tensor_diffs.append(TensorDiff(name, "changed", changes))

    # Strings summary.
    a_strings = a.strings
    b_strings = b.strings
    strings_changed = a_strings != b_strings
    comparison.string_diff = {
        "a_count": len(a_strings),
        "b_count": len(b_strings),
        "changed": strings_changed,
    }

    # Graph summary.
    ga, gb = a.graph, b.graph
    if (ga is None) != (gb is None):
        comparison.graph_changes.append(
            FieldChange("graph.present", ga is not None, gb is not None)
        )
    elif ga is not None and gb is not None:
        for name, old, new in (
            ("graph.node_count", len(ga.nodes), len(gb.nodes)),
            ("graph.edge_count", len(ga.edges), len(gb.edges)),
            ("graph.attr_count", len(ga.attrs), len(gb.attrs)),
            ("graph.input_count", ga.meta.input_count, gb.meta.input_count),
            ("graph.output_count", ga.meta.output_count, gb.meta.output_count),
        ):
            if old != new:
                comparison.graph_changes.append(FieldChange(name, old, new))
        a_names = {n.name for n in ga.nodes}
        b_names = {n.name for n in gb.nodes}
        added = sorted(b_names - a_names)
        removed = sorted(a_names - b_names)
        if added:
            comparison.graph_changes.append(FieldChange("graph.nodes_added", [], added))
        if removed:
            comparison.graph_changes.append(FieldChange("graph.nodes_removed", removed, []))
        # Compare node op/attrs for shared names.
        a_by_name = {n.name: n for n in ga.nodes}
        b_by_name = {n.name: n for n in gb.nodes}
        for name in sorted(a_names & b_names):
            na, nb = a_by_name[name], b_by_name[name]
            if na.op_name != nb.op_name:
                comparison.graph_changes.append(
                    FieldChange(f"graph.node[{name}].op", na.op_name, nb.op_name)
                )
            a_attrs = {at.key: at.display for at in na.attributes}
            b_attrs = {at.key: at.display for at in nb.attributes}
            if a_attrs != b_attrs:
                comparison.graph_changes.append(
                    FieldChange(f"graph.node[{name}].attributes", a_attrs, b_attrs)
                )

    semantic_header = [
        c for c in comparison.header_changes if c.field not in ("created_unix", "file_size")
    ]
    comparison.identical = not (
        semantic_header
        or comparison.section_diffs
        or comparison.metadata_diffs
        or comparison.tensor_diffs
        or comparison.graph_changes
        or comparison.string_diff.get("changed")
    )
    return comparison


__all__ = [
    "FieldChange",
    "SectionDiff",
    "TensorDiff",
    "MetaDiff",
    "BankComparison",
    "compare_readers",
]
