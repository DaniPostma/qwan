"""JSON, CSV and Markdown export for benchmark runs and comparisons."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

from .compare import RunComparison
from .models import SYNTHETIC_NOTICE, CaseResult, RunResult
from .render import case_sparkline, render_graph, sparkline
from .util import format_bytes, format_ms, format_percent, format_rate

SUPPORTED_FORMATS = ("json", "csv", "md", "markdown")


def _to_serialisable(obj: Any) -> Any:
    if isinstance(obj, RunResult):
        return obj.to_dict()
    if isinstance(obj, RunComparison):
        return obj.to_dict()
    if isinstance(obj, CaseResult):
        return obj.to_dict()
    if isinstance(obj, (list, tuple)):
        return [_to_serialisable(item) for item in obj]
    return obj


def to_json(obj: Any, *, indent: int = 2) -> str:
    """Serialise a run, comparison, or list of runs to pretty JSON."""

    payload = _to_serialisable(obj)
    return json.dumps(payload, indent=indent, ensure_ascii=False) + "\n"


RUN_CSV_HEADERS: List[str] = [
    "run_id",
    "label",
    "created_at",
    "synthetic",
    "backend_label",
    "case_id",
    "suite",
    "title",
    "iterations",
    "warmup_iterations",
    "min_ms",
    "max_ms",
    "mean_ms",
    "p50_ms",
    "p90_ms",
    "p95_ms",
    "p99_ms",
    "stdev_ms",
    "total_ms",
    "iterations_per_second",
    "units_per_iteration",
    "unit_label",
    "units_per_second",
    "memory_rss_delta_bytes",
    "memory_traced_peak_bytes",
    "memory_traced_delta_bytes",
    "target_status",
    "target_checks",
    "started_at",
    "finished_at",
    "seed",
]


def _run_csv_fields(run: RunResult) -> tuple[List[str], List[List[Any]]]:
    headers = list(RUN_CSV_HEADERS)
    rows: List[List[Any]] = []
    for case in run.cases:
        checks = ";".join(
            f"{check.name}={'pass' if check.passed else 'miss'}({check.actual:.6g}{check.unit})"
            for check in case.target_checks
        )
        rows.append(
            [
                run.run_id,
                run.label,
                run.created_at,
                "true" if run.synthetic else "false",
                run.backend_label,
                case.case_id,
                case.suite,
                case.title,
                case.iterations,
                case.warmup_iterations,
                f"{case.latency.min_ms:.6f}",
                f"{case.latency.max_ms:.6f}",
                f"{case.latency.mean_ms:.6f}",
                f"{case.latency.p50_ms:.6f}",
                f"{case.latency.p90_ms:.6f}",
                f"{case.latency.p95_ms:.6f}",
                f"{case.latency.p99_ms:.6f}",
                f"{case.latency.stdev_ms:.6f}",
                f"{case.latency.total_ms:.6f}",
                f"{case.iterations_per_second:.6f}",
                f"{case.units_per_iteration:.6f}",
                case.unit_label,
                f"{case.units_per_second:.6f}",
                case.memory.rss_delta_bytes,
                case.memory.traced_peak_bytes,
                case.memory.traced_delta_bytes,
                case.target_status,
                checks,
                case.started_at,
                case.finished_at,
                case.seed,
            ]
        )
    return headers, rows


def _write_csv(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(list(headers))
    for row in rows:
        writer.writerow(list(row))
    return buffer.getvalue()


def to_csv(run: RunResult) -> str:
    """Serialise each case in a run to one CSV row."""

    headers, rows = _run_csv_fields(run)
    return _write_csv(headers, rows)


def runs_to_csv(runs: Sequence[RunResult]) -> str:
    """Serialise multiple runs to one CSV with a single header row."""

    rows: List[List[Any]] = []
    for run in runs:
        _, run_rows = _run_csv_fields(run)
        rows.extend(run_rows)
    return _write_csv(RUN_CSV_HEADERS, rows)


def runs_to_markdown(runs: Sequence[RunResult]) -> str:
    """Render a concise Markdown history listing."""

    if not runs:
        return "# QWAN Benchmark History\n\nNo benchmark runs recorded.\n"
    lines = ["# QWAN Benchmark History", ""]
    for run in runs:
        suffix = " (synthetic)" if run.synthetic else ""
        lines.append(
            f"- `{run.run_id}` — {run.created_at} — {run.label or '-'} — "
            f"{run.backend_label or '-'} — {len(run.cases)} cases — "
            f"{format_ms(run.duration_ms)}{suffix}"
        )
    lines.append("")
    return "\n".join(lines)


def comparison_to_csv(comparison: RunComparison) -> str:
    """Serialise baseline/candidate metric deltas to CSV rows."""

    headers = [
        "case_id",
        "suite",
        "status",
        "metric",
        "baseline",
        "candidate",
        "delta",
        "delta_pct",
        "unit",
        "lower_is_better",
        "metric_status",
    ]
    rows: List[List[Any]] = []
    for case in comparison.cases:
        if not case.metrics:
            rows.append([case.case_id, case.suite, case.status, "", "", "", "", "", "", "", ""])
            continue
        for name, delta in case.metrics.items():
            rows.append(
                [
                    case.case_id,
                    case.suite,
                    case.status,
                    name,
                    "" if delta.baseline is None else f"{delta.baseline:.6f}",
                    "" if delta.candidate is None else f"{delta.candidate:.6f}",
                    "" if delta.delta is None else f"{delta.delta:.6f}",
                    "" if delta.delta_pct is None else f"{delta.delta_pct:.4f}",
                    delta.unit,
                    "true" if delta.lower_is_better else "false",
                    delta.status,
                ]
            )
    return _write_csv(headers, rows)


def _md_cell(value: Any) -> str:
    text = str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> List[str]:
    lines = [
        "| " + " | ".join(_md_cell(header) for header in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_md_cell(cell) for cell in row) + " |")
    return lines


def to_markdown(run: RunResult) -> str:
    """Render a run as a self-contained Markdown report."""

    lines: List[str] = [f"# QWAN Benchmark Run `{run.run_id}`", ""]
    if run.synthetic:
        lines.extend([f"> **Synthetic demo warning:** {SYNTHETIC_NOTICE}", ""])
    lines.extend(
        [
            f"- **Label:** {run.label or '-'}",
            f"- **Backend:** `{run.backend_label or '-'}`"
            + (" (synthetic demo/local)" if run.synthetic else ""),
            f"- **Created:** {run.created_at}",
            f"- **Finished:** {run.finished_at}",
            f"- **Duration:** {format_ms(run.duration_ms)}",
            f"- **Cases:** {len(run.cases)}",
            "",
            "## Configuration",
            "",
        ]
    )
    cfg = run.config
    config_rows = [
        ["iterations", cfg.iterations],
        ["warmup", cfg.warmup],
        ["target_seconds", cfg.target_seconds],
        ["max_iterations", cfg.max_iterations],
        ["seed", cfg.seed],
        ["suites", ", ".join(cfg.suites) if cfg.suites else "(all)"],
        ["cases", ", ".join(cfg.cases) if cfg.cases else "(all)"],
        ["measure_memory", cfg.measure_memory],
        ["target_p95_ms", cfg.target_p95_ms if cfg.target_p95_ms is not None else "-"],
        ["target_throughput", cfg.target_throughput if cfg.target_throughput is not None else "-"],
    ]
    lines.extend(_md_table(["Setting", "Value"], config_rows))
    lines.extend(["", "## Results", ""])

    result_rows: List[List[str]] = []
    for case in run.cases:
        memory = (
            format_bytes(case.memory.traced_peak_bytes or case.memory.rss_peak_bytes)
            if case.memory.measured
            else "off"
        )
        result_rows.append(
            [
                case.case_id,
                case.suite,
                case.iterations,
                format_ms(case.latency.p50_ms),
                format_ms(case.latency.p95_ms),
                format_ms(case.latency.p99_ms),
                format_ms(case.latency.mean_ms),
                f"{format_rate(case.units_per_second)} {case.unit_label}",
                memory,
                case.target_status,
            ]
        )
    lines.extend(
        _md_table(
            [
                "Case",
                "Suite",
                "Iterations",
                "p50",
                "p95",
                "p99",
                "Mean",
                "Throughput",
                "Peak memory",
                "Targets",
            ],
            result_rows,
        )
    )

    if run.cases:
        p95_values = [case.latency.p95_ms for case in run.cases]
        lines.extend(
            [
                "",
                "## Latency trend",
                "",
                "```text",
                "p95 by case: " + (sparkline(p95_values, width=60) or "-"),
                render_graph(p95_values, width=48, height=5),
                "",
            ]
        )
        for case in run.cases:
            trend = case_sparkline(case, width=40) or "(no samples)"
            lines.append(f"{case.case_id:<20} {trend}")
        lines.append("```")

    all_checks = [
        (case, check)
        for case in run.cases
        for check in case.target_checks
    ]
    if all_checks:
        lines.extend(["", "## Target checks", ""])
        check_rows = [
            [
                case.case_id,
                check.name,
                f"{check.actual:.6g}",
                ("<= " if check.comparison == "max" else ">= ") + f"{check.limit:.6g}",
                check.unit,
                "PASS" if check.passed else "MISS",
            ]
            for case, check in all_checks
        ]
        lines.extend(_md_table(["Case", "Check", "Actual", "Bound", "Unit", "Result"], check_rows))

    lines.extend(
        [
            "",
            "## Environment",
            "",
        ]
    )
    env = run.metadata.get("environment") if isinstance(run.metadata, dict) else None
    if isinstance(env, dict):
        lines.extend(
            _md_table(
                ["Key", "Value"],
                [[str(key), str(value)] for key, value in env.items()],
            )
        )
    else:
        lines.append("No environment metadata recorded.")
    lines.append("")
    return "\n".join(lines)


def comparison_to_markdown(comparison: RunComparison) -> str:
    """Render a baseline/candidate comparison as Markdown."""

    lines: List[str] = ["# QWAN Benchmark Comparison", ""]
    if comparison.has_synthetic:
        lines.extend([f"> **Synthetic demo warning:** {SYNTHETIC_NOTICE}", ""])
    lines.extend(
        [
            f"- **Baseline run:** `{comparison.baseline_run_id}` ({comparison.baseline_label or '-'})",
            f"- **Candidate run:** `{comparison.candidate_run_id}` ({comparison.candidate_label or '-'})",
            f"- **Baseline created:** {comparison.baseline_created_at}",
            f"- **Candidate created:** {comparison.candidate_created_at}",
            f"- **Thresholds:** regression >= {comparison.thresholds.regression_pct:g}%, "
            f"improvement >= {comparison.thresholds.improvement_pct:g}%",
            f"- **Verdict:** {'REGRESSION' if comparison.is_regression else 'OK'}",
            "",
            "## Summary",
            "",
        ]
    )
    counts = comparison.counts
    lines.extend(
        _md_table(
            ["Improved", "Regressed", "Unchanged", "New", "Removed"],
            [
                [
                    counts.get("improved", 0),
                    counts.get("regressed", 0),
                    counts.get("unchanged", 0),
                    counts.get("new", 0),
                    counts.get("removed", 0),
                ]
            ],
        )
    )
    lines.extend(["", "## Per-case diff", ""])
    rows: List[List[str]] = []
    for case in comparison.cases:
        p95 = case.metrics.get("latency_p95_ms")
        tput = case.metrics.get("throughput_units_per_sec")
        mem = case.metrics.get("memory_traced_peak_bytes")
        if p95 is None:
            rows.append([case.case_id, case.status, "-", "-", "-", "-", "-", "-", "-", "-"])
            continue
        rows.append(
            [
                case.case_id,
                case.status,
                format_ms(p95.baseline or 0.0) if p95.baseline is not None else "-",
                format_ms(p95.candidate or 0.0) if p95.candidate is not None else "-",
                format_percent(p95.delta_pct) if p95.delta_pct is not None else "n/a",
                format_rate(tput.baseline or 0.0)
                if tput is not None and tput.baseline is not None
                else "-",
                format_rate(tput.candidate or 0.0)
                if tput is not None and tput.candidate is not None
                else "-",
                format_percent(tput.delta_pct)
                if tput is not None and tput.delta_pct is not None
                else "n/a",
                format_bytes(int(mem.baseline))
                if mem is not None and mem.baseline is not None
                else "-",
                format_percent(mem.delta_pct)
                if mem is not None and mem.delta_pct is not None
                else "n/a",
            ]
        )
    lines.extend(
        _md_table(
            [
                "Case",
                "Status",
                "p95 base",
                "p95 cand",
                "p95 Δ%",
                "Tput base",
                "Tput cand",
                "Tput Δ%",
                "Mem base",
                "Mem Δ%",
            ],
            rows,
        )
    )
    lines.append("")
    return "\n".join(lines)


def detect_format(path: Union[str, Path]) -> str:
    suffix = Path(path).suffix.lower().lstrip(".")
    if suffix == "markdown":
        return "md"
    if suffix in ("json", "csv", "md"):
        return suffix
    raise ValueError(
        f"cannot infer export format from {path!s}; use .json, .csv or .md "
        "or pass format explicitly"
    )


def _normalise_format(fmt: str) -> str:
    key = fmt.lower().strip().lstrip(".")
    if key == "markdown":
        key = "md"
    if key not in ("json", "csv", "md"):
        raise ValueError(f"unsupported export format {fmt!r}; expected json, csv or md")
    return key


normalise_format = _normalise_format


def format_run(run: RunResult, fmt: str = "json") -> str:
    key = _normalise_format(fmt)
    if key == "json":
        return to_json(run)
    if key == "csv":
        return to_csv(run)
    return to_markdown(run)


def format_comparison(comparison: RunComparison, fmt: str = "json") -> str:
    key = _normalise_format(fmt)
    if key == "json":
        return to_json(comparison)
    if key == "csv":
        return comparison_to_csv(comparison)
    return comparison_to_markdown(comparison)


def _write_text(path: Union[str, Path], text: str) -> Path:
    target = Path(path)
    if target.parent and str(target.parent) not in ("", "."):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def export_run(
    run: RunResult,
    path: Union[str, Path],
    fmt: Optional[str] = None,
) -> Path:
    key = _normalise_format(fmt) if fmt else detect_format(path)
    return _write_text(path, format_run(run, key))


def export_comparison(
    comparison: RunComparison,
    path: Union[str, Path],
    fmt: Optional[str] = None,
) -> Path:
    key = _normalise_format(fmt) if fmt else detect_format(path)
    return _write_text(path, format_comparison(comparison, key))


def export_json(obj: Any, path: Union[str, Path]) -> Path:
    return _write_text(path, to_json(obj))


def export_csv(run: RunResult, path: Union[str, Path]) -> Path:
    return _write_text(path, to_csv(run))


def export_markdown(run: RunResult, path: Union[str, Path]) -> Path:
    return _write_text(path, to_markdown(run))
