"""Headless report builders/exporters for the model explorer."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .compare import BankComparison
from .qbin_reader import (
    QbinReader,
    format_shape,
    human_size,
    safe_text,
)


def _utc(ts: int) -> str:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return f"unix:{ts}"


def build_report(
    reader: QbinReader,
    *,
    include_stats: bool = True,
    max_stats_samples: int = 8192,
    comparison: Optional[BankComparison] = None,
    max_strings: int = 256,
) -> Dict[str, Any]:
    tensors_report: List[Dict[str, Any]] = []
    for tensor in reader.tensors:
        item = tensor.to_dict()
        if include_stats:
            try:
                stats = reader.tensor_stats(tensor, max_samples=max_stats_samples)
                item["stats"] = stats.to_dict()
            except Exception as exc:  # keep report generation robust
                item["stats_error"] = f"{type(exc).__name__}: {exc}"
        tensors_report.append(item)

    graph_report: Optional[Dict[str, Any]] = None
    if reader.graph is not None:
        graph_report = {
            "meta": reader.graph.meta.to_dict(),
            "nodes": [n.to_dict() for n in reader.graph.nodes],
            "edges": [e.to_dict() for e in reader.graph.edges],
            "attr_count": len(reader.graph.attrs),
        }

    string_samples = []
    for idx, raw in enumerate(reader.strings[: max(0, max_strings)]):
        text = safe_text(raw)
        string_samples.append(
            {
                "id": idx,
                "length": len(raw),
                "text": text[:300] + ("…" if len(text) > 300 else ""),
            }
        )

    report: Dict[str, Any] = {
        "schema": "qwan.explorer.report.v1",
        "generated_at_unix": int(time.time()),
        "model": {
            "name": reader.model_name,
            "path": str(reader.path),
        },
        "summary": reader.summary(),
        "header": reader.header.to_dict(),
        "footer": reader.footer.to_dict(),
        "sections": [s.to_dict() for s in reader.sections],
        "metadata": [m.to_dict() for m in reader.metadata],
        "strings": {
            "count": len(reader.strings),
            "shown": len(string_samples),
            "sample": string_samples,
        },
        "tensors": tensors_report,
        "graph": graph_report,
        "tokenizer": reader.tokenizer,
        "index": reader.index,
        "checksums_verified": reader.verify_checksums,
    }
    if comparison is not None:
        report["comparison"] = comparison.to_dict()
    return report


def report_to_json(report: Dict[str, Any]) -> str:
    return json.dumps(report, indent=2, ensure_ascii=False) + "\n"


def _md_cell(value: Any) -> str:
    if value is None:
        return "—"
    text = str(value)
    text = text.replace("|", "\\|").replace("\n", " ")
    return text


def _md_table(headers: List[str], rows: List[List[Any]]) -> List[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(_md_cell(c) for c in row) + " |")
    return lines


def _fmt_float(v: Optional[float]) -> str:
    if v is None:
        return "—"
    if v == 0:
        return "0"
    if abs(v) >= 1e6 or abs(v) < 1e-4:
        return f"{v:.6e}"
    return f"{v:.6g}"


def report_to_markdown(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    model = report.get("model", {})
    summary = report.get("summary", {})
    header = report.get("header", {})
    lines.append(f"# QWAN Model Explorer Report — {model.get('name', 'model')}")
    lines.append("")
    lines.append(f"- **Path:** `{model.get('path', '')}`")
    lines.append(f"- **Format version:** {header.get('version', summary.get('version', '?'))}")
    lines.append(f"- **File size:** {summary.get('file_size_human', header.get('file_size', '?'))} ({header.get('file_size', '?')} bytes)")
    lines.append(f"- **Created:** {_utc(header.get('created_unix', 0))} (unix {header.get('created_unix', 0)})")
    lines.append(f"- **Checksums verified:** {report.get('checksums_verified', False)}")
    lines.append(f"- **Header flags:** {', '.join(header.get('flag_names', [])) or '—'}")
    lines.append(f"- **Features:** {', '.join(header.get('feature_names', [])) or '—'}")
    lines.append(f"- **Sections:** {summary.get('section_count', 0)}")
    lines.append(f"- **Strings:** {summary.get('string_count', 0)}")
    lines.append(f"- **Metadata keys:** {summary.get('metadata_count', 0)}")
    lines.append(f"- **Tensors:** {summary.get('tensor_count', 0)} ({summary.get('tensor_elements', 0)} elements, {human_size(summary.get('tensor_data_size', 0))} payload)")
    graph = summary.get("graph", {})
    if graph.get("present"):
        lines.append(
            f"- **Graph:** {graph.get('node_count', 0)} nodes, {graph.get('edge_count', 0)} edges, "
            f"{graph.get('input_count', 0)} inputs, {graph.get('output_count', 0)} outputs"
        )
    else:
        lines.append("- **Graph:** none")
    lines.append(f"- **Tokenizer:** {'present' if summary.get('tokenizer') else 'absent'}")
    lines.append(f"- **Index:** {'present' if summary.get('index') else 'absent'}")
    lines.append("")

    footer = report.get("footer", {})
    lines.append("## Integrity")
    lines.append("")
    lines.extend(
        _md_table(
            ["Field", "Value"],
            [
                ["header_crc32c", header.get("header_crc32c", "")],
                ["directory_crc32c", header.get("directory_crc32c", "")],
                ["footer_crc32c", footer.get("footer_crc32c", "")],
                ["file_crc32c", footer.get("file_crc32c", "")],
                ["header_size", header.get("header_size", "")],
                ["directory_offset", header.get("directory_offset", "")],
                ["directory_size", header.get("directory_size", "")],
                ["first_section_offset", header.get("first_section_offset", "")],
                ["footer_offset", header.get("footer_offset", "")],
            ],
        )
    )
    lines.append("")

    lines.append("## Sections")
    lines.append("")
    rows = []
    for s in report.get("sections", []):
        rows.append(
            [
                s.get("id"),
                s.get("name"),
                s.get("kind_name"),
                s.get("count"),
                human_size(s.get("size", 0)),
                f"0x{s.get('offset', 0):x}",
                s.get("alignment"),
                ", ".join(s.get("flag_names", [])) or "—",
                s.get("crc32c"),
            ]
        )
    lines.extend(_md_table(["ID", "Name", "Kind", "Count", "Size", "Offset", "Align", "Flags", "CRC32C"], rows))
    lines.append("")

    lines.append("## Metadata")
    lines.append("")
    meta_rows = []
    for m in report.get("metadata", []):
        meta_rows.append([f"`{m.get('key')}`", m.get("type"), m.get("display")])
    if meta_rows:
        lines.extend(_md_table(["Key", "Type", "Value"], meta_rows))
    else:
        lines.append("_No metadata records._")
    lines.append("")

    lines.append("## Tensors")
    lines.append("")
    tensors = report.get("tensors", [])
    if tensors:
        rows = []
        for t in tensors:
            rows.append(
                [
                    f"`{t.get('name')}`",
                    t.get("dtype"),
                    t.get("shape"),
                    t.get("quant_label"),
                    t.get("elements"),
                    human_size(t.get("data_size", 0)),
                    ", ".join(t.get("flags", [])) or "—",
                    t.get("data_crc32c"),
                ]
            )
        lines.extend(
            _md_table(["Name", "Dtype", "Shape", "Quantization", "Elements", "Data", "Flags", "Data CRC32C"], rows)
        )
        lines.append("")
        for t in tensors:
            stats = t.get("stats")
            if not stats:
                continue
            lines.append(f"### `{t.get('name')}`")
            lines.append("")
            rows = [
                ["elements (total / sampled)", f"{stats.get('total_elements')} / {stats.get('sampled_elements')}"],
                ["finite / nan / inf", f"{stats.get('finite_elements')} / {stats.get('nan_count')} / {stats.get('inf_count')}"],
                ["min", _fmt_float(stats.get("min"))],
                ["max", _fmt_float(stats.get("max"))],
                ["mean", _fmt_float(stats.get("mean"))],
                ["std", _fmt_float(stats.get("std"))],
                ["abs max", _fmt_float(stats.get("abs_max"))],
                ["zeros", stats.get("zero_count")],
            ]
            if stats.get("scale_min") is not None:
                rows.append(["scale min / max", f"{_fmt_float(stats.get('scale_min'))} / {_fmt_float(stats.get('scale_max'))}"])
            lines.extend(_md_table(["Statistic", "Value"], rows))
            lines.append("")
    else:
        lines.append("_No tensors in this bank._")
        lines.append("")

    graph_report = report.get("graph")
    lines.append("## Graph")
    lines.append("")
    if not graph_report:
        lines.append("_No graph in this bank._")
        lines.append("")
    else:
        meta = graph_report.get("meta", {})
        lines.extend(
            _md_table(
                ["Field", "Value"],
                [
                    ["nodes", meta.get("node_count")],
                    ["edges", meta.get("edge_count")],
                    ["attributes", meta.get("attr_count")],
                    ["inputs", meta.get("input_count")],
                    ["outputs", meta.get("output_count")],
                    ["topologically sorted", meta.get("topologically_sorted")],
                    ["dynamic shapes", meta.get("has_dynamic_shapes")],
                ],
            )
        )
        lines.append("")
        lines.append("### Nodes")
        lines.append("")
        rows = []
        for n in graph_report.get("nodes", []):
            attrs = ", ".join(f"{a.get('key')}={a.get('display')}" for a in n.get("attributes", []))
            rows.append([n.get("id"), f"`{n.get('name')}`", n.get("op_name"), n.get("in_edge_count"), n.get("output_count"), attrs or "—"])
        if rows:
            lines.extend(_md_table(["ID", "Name", "Op", "Inputs", "Outputs", "Attributes"], rows))
        else:
            lines.append("_No nodes._")
        lines.append("")
        lines.append("### Edges")
        lines.append("")
        edges = graph_report.get("edges", [])
        if edges:
            shown = edges[:5000]
            rows = []
            for e in shown:
                rows.append(
                    [
                        e.get("index"),
                        f"#{e.get('src_node')}:{e.get('src_slot')} `{e.get('src_name')}`",
                        f"#{e.get('dst_node')}:{e.get('dst_slot')} `{e.get('dst_name')}`",
                    ]
                )
            lines.extend(_md_table(["Index", "Source", "Destination"], rows))
            if len(edges) > len(shown):
                lines.append("")
                lines.append(f"_{len(edges) - len(shown)} additional edges omitted from markdown; see JSON report._")
        else:
            lines.append("_No edges._")
        lines.append("")

    tokenizer = report.get("tokenizer")
    if tokenizer:
        lines.append("## Tokenizer")
        lines.append("")
        lines.extend(
            _md_table(
                ["Field", "Value"],
                [
                    ["vocab_size", tokenizer.get("vocab_size")],
                    ["merge_count", tokenizer.get("merge_count")],
                    ["special_count", tokenizer.get("special_count")],
                    ["unk_id / bos_id / eos_id / pad_id", f"{tokenizer.get('unk_id')} / {tokenizer.get('bos_id')} / {tokenizer.get('eos_id')} / {tokenizer.get('pad_id')}"],
                    ["max_token_len", tokenizer.get("max_token_len")],
                    ["flags", ", ".join(tokenizer.get("flag_names", [])) or "—"],
                ],
            )
        )
        lines.append("")

    index = report.get("index")
    if index:
        lines.append("## Retrieval Index")
        lines.append("")
        lines.extend(
            _md_table(
                ["Field", "Value"],
                [
                    ["doc_count", index.get("doc_count")],
                    ["term_count", index.get("term_count")],
                    ["posting_count", index.get("posting_count")],
                    ["block_size", index.get("block_size")],
                    ["k1 / b / avgdl", f"{_fmt_float(index.get('k1'))} / {_fmt_float(index.get('b'))} / {_fmt_float(index.get('avgdl'))}"],
                ],
            )
        )
        lines.append("")

    strings = report.get("strings", {})
    lines.append("## Strings")
    lines.append("")
    lines.append(f"Total strings: **{strings.get('count', 0)}** (showing {strings.get('shown', 0)})")
    lines.append("")
    samples = strings.get("sample", [])
    if samples:
        rows = [[s.get("id"), s.get("length"), f"`{_md_cell(s.get('text', ''))}`"] for s in samples]
        lines.extend(_md_table(["ID", "Bytes", "Text"], rows))
    lines.append("")

    comparison = report.get("comparison")
    if comparison:
        lines.append("## Comparison (A ↔ B)")
        lines.append("")
        lines.append(f"- **A:** `{comparison.get('a_path')}`")
        lines.append(f"- **B:** `{comparison.get('b_path')}`")
        lines.append(f"- **Identical:** {comparison.get('identical')} ({comparison.get('total_differences', 0)} differences)")
        lines.append("")
        for title, key in (
            ("Header changes", "header_changes"),
            ("Section diffs", "section_diffs"),
            ("Metadata diffs", "metadata_diffs"),
            ("Tensor diffs", "tensor_diffs"),
            ("Graph changes", "graph_changes"),
        ):
            items = comparison.get(key, [])
            if not items:
                continue
            lines.append(f"### {title}")
            lines.append("")
            if key == "metadata_diffs":
                rows = [[d.get("key"), d.get("status"), d.get("old"), d.get("new")] for d in items]
                lines.extend(_md_table(["Key", "Status", "Old", "New"], rows))
            elif key == "tensor_diffs":
                rows = []
                for d in items:
                    changes = "; ".join(f"{c.get('field')}: {c.get('old')} -> {c.get('new')}" for c in d.get("changes", []))
                    rows.append([f"`{d.get('name')}`", d.get("status"), changes or "—"])
                lines.extend(_md_table(["Tensor", "Status", "Changes"], rows))
            elif key == "section_diffs":
                rows = []
                for d in items:
                    changes = "; ".join(f"{c.get('field')}: {c.get('old')} -> {c.get('new')}" for c in d.get("changes", []))
                    rows.append([d.get("section_id"), d.get("name"), d.get("status"), changes or "—"])
                lines.extend(_md_table(["ID", "Section", "Status", "Changes"], rows))
            else:
                rows = [[c.get("field"), c.get("old"), c.get("new")] for c in items]
                lines.extend(_md_table(["Field", "A", "B"], rows))
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_report(
    reader: QbinReader,
    path: str | Path,
    *,
    fmt: Optional[str] = None,
    include_stats: bool = True,
    max_stats_samples: int = 8192,
    comparison: Optional[BankComparison] = None,
) -> Path:
    out = Path(path)
    if fmt is None:
        fmt_l = "json" if out.suffix.lower() == ".json" else "markdown"
    else:
        fmt_l = str(fmt).lower()
        if fmt_l in ("md", "markdown"):
            fmt_l = "markdown"
        elif fmt_l == "json":
            pass
        else:
            raise ValueError(f"unsupported report format: {fmt!r} (use 'markdown' or 'json')")
    report = build_report(
        reader,
        include_stats=include_stats,
        max_stats_samples=max_stats_samples,
        comparison=comparison,
    )
    if fmt_l == "markdown":
        text = report_to_markdown(report)
    else:
        text = report_to_json(report)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


__all__ = [
    "build_report",
    "report_to_json",
    "report_to_markdown",
    "write_report",
]
