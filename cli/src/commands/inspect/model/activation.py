"""Activation preview sources: user-provided files, tensor samples, demo data."""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Any

from .demo import demo_activation_shape, demo_activation_values
from .errors import ActivationError, QBinError
from .formats import (
    ValueStats,
    compute_stats,
    format_number,
    heatmap_ramp_char,
    heatmap_rows,
    parse_shape_text,
    shape_size,
)
from .qbin import QBinDocument, TensorInfo


@dataclass
class ActivationEntry:
    name: str
    source: str
    shape: list[int]
    values: list[float]
    node_id: int | None = None
    op_name: str | None = None
    tensor_id: int | None = None
    subtitle: str = ""

    @property
    def total(self) -> int:
        return max(shape_size(self.shape), len(self.values))

    def stats(self) -> ValueStats:
        return compute_stats(self.values)

    def heatmap(self, *, max_cols: int = 32, max_rows: int = 12) -> list[str]:
        grid = heatmap_rows(self.values, self.shape, max_cols=max_cols,
                            max_rows=max_rows)
        lines, _lo, _hi = heatmap_ramp_char(grid)
        return lines


@dataclass
class ActivationCatalog:
    entries: list[ActivationEntry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def names(self) -> list[str]:
        return [entry.name for entry in self.entries]

    def get(self, name: str) -> ActivationEntry | None:
        for entry in self.entries:
            if entry.name == name:
                return entry
        return None

    def add(self, entry: ActivationEntry) -> None:
        if self.get(entry.name) is not None:
            base = entry.name
            i = 2
            while self.get(f"{base} ({i})") is not None:
                i += 1
            entry.name = f"{base} ({i})"
        self.entries.append(entry)


def _flatten_nested(value: Any) -> tuple[list[float], list[int]]:
    if isinstance(value, list):
        if not value:
            return [], [0]
        if isinstance(value[0], list):
            vals: list[float] = []
            sub_shape: list[int] | None = None
            for item in value:
                if not isinstance(item, list):
                    raise ActivationError("ragged nested activation arrays are not supported")
                sub_vals, sub = _flatten_nested(item)
                if sub_shape is None:
                    sub_shape = sub
                elif sub_shape != sub:
                    raise ActivationError("ragged nested activation arrays are not supported")
                vals.extend(sub_vals)
            return vals, [len(value)] + (sub_shape or [])
        vals = []
        for item in value:
            if isinstance(item, list):
                raise ActivationError("ragged nested activation arrays are not supported")
            if not isinstance(item, (int, float)) or isinstance(item, bool):
                raise ActivationError(f"activation value {item!r} is not numeric")
            vals.append(float(item))
        return vals, [len(value)]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [float(value)], []
    raise ActivationError(f"activation value {value!r} is not numeric")


def _coerce_entry(raw: Any, fallback_name: str, source: str) -> ActivationEntry:
    if isinstance(raw, dict):
        name = str(raw.get("name") or fallback_name)
        raw_values = raw.get("values", raw.get("data"))
        if raw_values is None:
            raise ActivationError(f"activation '{name}' missing 'values'/'data'")
        shape_raw = raw.get("shape")
        if isinstance(shape_raw, str):
            try:
                shape = parse_shape_text(shape_raw)
            except ValueError as exc:
                raise ActivationError(f"{name}: {exc}") from exc
        elif isinstance(shape_raw, list):
            shape = [int(x) for x in shape_raw]
        else:
            shape = []
        if isinstance(raw_values, list):
            if raw_values and isinstance(raw_values[0], list):
                values, inferred = _flatten_nested(raw_values)
                if not shape:
                    shape = inferred
            else:
                try:
                    values = [float(x) for x in raw_values]
                except (TypeError, ValueError) as exc:
                    raise ActivationError(f"{name}: non-numeric value in values") from exc
        elif isinstance(raw_values, (int, float)):
            values = [float(raw_values)]
        else:
            raise ActivationError(f"{name}: values must be a list or number")
        if not shape:
            shape = [len(values)] if values else [1]
        if any(d <= 0 for d in shape):
            raise ActivationError(f"{name}: shape dimensions must be positive")
        product = shape_size(shape)
        if product != len(values):
            if len(values) == 0:
                raise ActivationError(f"{name}: empty values for shape {shape}")
            # Be forgiving: if a prefix matches, truncate shape, else flatten.
            if product < len(values):
                raise ActivationError(
                    f"{name}: {len(values)} values do not fit shape {shape}")
            raise ActivationError(
                f"{name}: shape {shape} expects {product} values, got {len(values)}")
        return ActivationEntry(name=name, source=source, shape=shape,
                               values=values, subtitle=f"sample activation ({source})")
    if isinstance(raw, list):
        if raw and isinstance(raw[0], list):
            values, shape = _flatten_nested(raw)
        else:
            try:
                values = [float(x) for x in raw]
            except (TypeError, ValueError) as exc:
                raise ActivationError("non-numeric entry in activation list") from exc
            shape = [len(values)] if values else [1]
        if not values:
            raise ActivationError("empty activation sample")
        return ActivationEntry(name=fallback_name, source=source, shape=shape,
                               values=values)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return ActivationEntry(name=fallback_name, source=source, shape=[1],
                               values=[float(raw)])
    raise ActivationError(f"unsupported activation entry type {type(raw).__name__}")


def load_activation_file(path: str) -> list[ActivationEntry]:
    if not os.path.exists(path):
        raise ActivationError(f"activation file not found: {path}")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        raise ActivationError(f"cannot read activation file {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ActivationError(f"activation file {path} is not UTF-8 text: {exc}") from exc
    suffix = os.path.splitext(path)[1].lower()
    source = f"file {os.path.basename(path)}"
    if suffix == ".json" or text.lstrip()[:1] in ("{", "["):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            # Fall through to whitespace numbers only if it really looks numeric.
            if text.lstrip()[:1] in ("{", "["):
                raise ActivationError(f"invalid JSON in {path}: {exc}") from exc
            data = None
        if data is not None:
            entries: list[ActivationEntry] = []
            if isinstance(data, dict):
                if "activations" in data and isinstance(data["activations"], list):
                    for i, item in enumerate(data["activations"]):
                        entries.append(_coerce_entry(item, f"activation_{i + 1}", source))
                elif "values" in data or "data" in data:
                    entries.append(_coerce_entry(data, os.path.basename(path), source))
                else:
                    # Mapping of name -> sample.
                    for key, item in data.items():
                        if isinstance(item, dict):
                            item.setdefault("name", str(key))
                            entries.append(_coerce_entry(item, str(key), source))
                        elif isinstance(item, list):
                            entries.append(_coerce_entry(
                                {"name": str(key), "values": item}, str(key), source))
                    if not entries:
                        raise ActivationError(
                            f"{path}: JSON object has no recognizable activation fields")
            elif isinstance(data, list):
                if data and isinstance(data[0], dict) and ("values" in data[0] or "data" in data[0]):
                    for i, item in enumerate(data):
                        entries.append(_coerce_entry(item, f"activation_{i + 1}", source))
                else:
                    entries.append(_coerce_entry(data, os.path.basename(path), source))
            else:
                raise ActivationError(f"{path}: unsupported JSON root type")
            if not entries:
                raise ActivationError(f"{path}: no activations found")
            return entries
    # Plain text: optional "# shape: 2,3" or "shape: 2x3" header; numbers separated
    # by whitespace / commas / semicolons.
    shape: list[int] | None = None
    numeric_parts: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#") or line.lower().startswith("shape"):
            cleaned = line.lstrip("#").strip()
            if cleaned.lower().startswith("shape"):
                cleaned = cleaned.split(":", 1)[1] if ":" in cleaned else cleaned[5:]
                try:
                    shape = parse_shape_text(cleaned)
                except ValueError as exc:
                    raise ActivationError(f"{path}: bad shape header: {exc}") from exc
            continue
        if line.lower().startswith("name:"):
            continue
        numeric_parts.append(line)
    tokens = " ".join(numeric_parts).replace(",", " ").replace(";", " ").split()
    try:
        values = [float(tok) for tok in tokens]
    except ValueError as exc:
        raise ActivationError(f"{path}: non-numeric token in activation data") from exc
    if not values:
        raise ActivationError(f"{path}: no numeric activation values found")
    if shape is None:
        shape = [1, len(values)] if len(values) > 1 else [1]
    if shape_size(shape) != len(values):
        if shape_size(shape) < len(values):
            raise ActivationError(
                f"{path}: shape {shape} smaller than {len(values)} values")
        # Pad missing values with NaN so shape stays meaningful.
        values.extend([math.nan] * (shape_size(shape) - len(values)))
    return [ActivationEntry(name=os.path.basename(path), source=source,
                            shape=shape, values=values,
                            subtitle=f"sample activation ({source})")]


def _tensor_entry(doc: QBinDocument, tensor: TensorInfo, *, limit: int = 8192) -> ActivationEntry:
    try:
        values, total, _sampled = doc.tensor_values(tensor, limit=limit)
    except QBinError as exc:
        values, total = [], tensor.elems
        note = f"decode error: {exc.code}"
    else:
        note = f"tensor #{tensor.id} {tensor.dtype_name} {tensor.shape_text}"
    display_shape = list(tensor.dims)
    if len(display_shape) == 0:
        display_shape = [max(1, len(values))]
    if values and shape_size(display_shape) != len(values):
        # Preview truncated by sampling limit: present as a flat preview slice.
        display_shape = [len(values)]
    return ActivationEntry(
        name=f"tensor:{tensor.name}", source="tensor", shape=display_shape,
        values=values, tensor_id=tensor.id, subtitle=note,
    )


def build_activation_catalog(
    doc: QBinDocument,
    *,
    activation_path: str | None = None,
    activation_tensor: str | None = None,
    limit: int = 4096,
) -> ActivationCatalog:
    catalog = ActivationCatalog()
    if activation_path:
        for entry in load_activation_file(activation_path):
            catalog.add(entry)
        catalog.notes.append(f"loaded {len(catalog.entries)} sample(s) from {activation_path}")

    if activation_tensor:
        tensor = doc.tensor_by_name(activation_tensor)
        if tensor is not None:
            catalog.add(_tensor_entry(doc, tensor, limit=8192))
        else:
            catalog.notes.append(f"tensor '{activation_tensor}' not found; skipped")

    graph = doc.graph
    if graph and graph.nodes:
        for node in graph.nodes:
            attrs = {a.key: a.value for a in node.attrs}
            shape = demo_activation_shape(node.name, node.op_name, attrs)
            seed = f"{node.name}:{node.op_name}:{node.id}"
            values = demo_activation_values(seed, shape, max_values=limit)
            catalog.add(ActivationEntry(
                name=f"node:{node.name}", source="demo", shape=shape,
                values=values, node_id=node.id, op_name=node.op_name,
                subtitle=f"deterministic demo activation for node #{node.id} ({node.op_name})",
            ))
    elif not catalog.entries:
        for i, shape in enumerate(([1, 16, 32], [1, 16, 64], [16, 16])):
            name = f"demo_layer_{i + 1}"
            values = demo_activation_values(name, shape, max_values=limit)
            catalog.add(ActivationEntry(
                name=name, source="demo", shape=shape, values=values,
                subtitle="deterministic demo activation",
            ))

    if not catalog.entries:
        catalog.notes.append("no graph/tensor activations; enable demo data")
    return catalog


def activation_metadata_rows(entry: ActivationEntry) -> list[tuple[str, str]]:
    stats = entry.stats()
    rows = [
        ("name", entry.name),
        ("source", entry.source),
        ("shape", "[" + ", ".join(str(d) for d in entry.shape) + "]"),
        ("elements", str(entry.total)),
        ("previewed values", str(len(entry.values))),
        ("subtitle", entry.subtitle),
    ]
    rows.extend(stats.as_rows())
    return rows


__all__ = [
    "ActivationEntry", "ActivationCatalog", "load_activation_file",
    "build_activation_catalog", "activation_metadata_rows",
]
