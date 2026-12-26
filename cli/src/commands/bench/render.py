"""Rich and plain-text rendering for benchmark results, diffs and history.

Includes Unicode sparklines and a compact point/line graph for latency trends.
Rich is imported lazily so data/export code paths work without it; each Rich
renderer falls back to its plain-text counterpart when Rich is unavailable.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, List, Optional, Sequence

from .compare import (
    STATUS_IMPROVED,
    STATUS_NEW,
    STATUS_REGRESSED,
    STATUS_REMOVED,
    STATUS_UNCHANGED,
    CaseComparison,
    MetricDelta,
    RunComparison,
)
from .models import (
    SYNTHETIC_NOTICE,
    CaseResult,
    RunResult,
    TargetCheck,
)
from .suites import SuiteInfo
from .util import (
    format_bytes,
    format_ms,
    format_percent,
    format_rate,
    table_plain,
    truncate,
)

SPARK_GLYPHS = "▁▂▃▄▅▆▇█"


def _finite(values: Iterable[Any]) -> List[float]:
    result: List[float] = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            result.append(number)
    return result


def _resample(values: Sequence[float], width: int) -> List[float]:
    if width <= 0 or not values:
        return []
    if len(values) <= width:
        return list(values)
    buckets: List[float] = []
    count = len(values)
    for index in range(width):
        start = index * count // width
        end = (index + 1) * count // width
        if end <= start:
            end = min(count, start + 1)
        chunk = values[start:end]
        buckets.append(sum(chunk) / len(chunk))
    return buckets


def sparkline(
    values: Iterable[Any],
    width: Optional[int] = None,
    glyphs: str = SPARK_GLYPHS,
) -> str:
    """Return a Unicode sparkline for numeric ``values``.

    Values are averaged into ``width`` buckets when longer than ``width``.
    Empty/all-invalid input returns an empty string; constant data renders as
    the middle glyph repeated.
    """

    numbers = _finite(values)
    if not numbers:
        return ""
    if width is not None:
        if width <= 0:
            return ""
        numbers = _resample(numbers, width)
    if not glyphs:
        glyphs = SPARK_GLYPHS
    low = min(numbers)
    high = max(numbers)
    if high <= low:
        return glyphs[len(glyphs) // 2] * len(numbers)
    span = high - low
    last = len(glyphs) - 1
    chars: List[str] = []
    for value in numbers:
        level = int(round((value - low) / span * last))
        level = max(0, min(last, level))
        chars.append(glyphs[level])
    return "".join(chars)


def render_graph(
    values: Iterable[Any],
    *,
    width: int = 48,
    height: int = 6,
) -> str:
    """Render a compact Unicode point/line graph with min/max axis labels."""

    numbers = _finite(values)
    if not numbers:
        return "(no data)"
    if width < 1:
        raise ValueError("width must be >= 1")
    if height < 2:
        raise ValueError("height must be >= 2")
    samples = _resample(numbers, width)
    low = min(samples)
    high = max(samples)
    span = high - low

    grid = [[" " for _ in samples] for _ in range(height)]
    previous_row: Optional[int] = None
    for column, value in enumerate(samples):
        row = 0 if span <= 0 else int(round((value - low) / span * (height - 1)))
        row = max(0, min(height - 1, row))
        grid[height - 1 - row][column] = "●"
        if previous_row is not None and previous_row != row:
            step = 1 if row > previous_row else -1
            for between in range(previous_row + step, row, step):
                if grid[height - 1 - between][column] == " ":
                    grid[height - 1 - between][column] = "·"
        previous_row = row

    top_label = f"{high:.4g}"
    bottom_label = f"{low:.4g}"
    label_width = max(len(top_label), len(bottom_label))
    lines: List[str] = []
    for index in range(height):
        label = ""
        if index == 0:
            label = top_label
        elif index == height - 1:
            label = bottom_label
        lines.append(f"{label.rjust(label_width)} │ " + "".join(grid[index]))
    lines.append(" " * label_width + " └─" + "─" * len(samples))
    if len(samples) > 1:
        right_label = str(len(samples))
        gap = max(1, len(samples) - len(right_label) - 1)
        lines.append(" " * (label_width + 3) + "1" + " " * gap + right_label)
    return "\n".join(lines)


def case_sparkline(case: CaseResult, width: int = 16) -> str:
    if case.latencies_ms:
        return sparkline(case.latencies_ms, width=width)
    return sparkline(
        [case.latency.p50_ms, case.latency.p95_ms, case.latency.p99_ms],
        width=width,
    )


def _memory_text(case: CaseResult) -> str:
    if not case.memory.measured:
        return "off"
    peak = case.memory.traced_peak_bytes or case.memory.rss_peak_bytes
    return format_bytes(peak)


def _throughput_text(case: CaseResult) -> str:
    return f"{format_rate(case.units_per_second)} {case.unit_label}"


def _target_detail(case: CaseResult) -> str:
    if not case.target_checks:
        return "n/a"
    if case.targets_passed:
        return "pass"
    misses: List[str] = []
    for check in case.target_checks:
        if not check.passed:
            if check.comparison == "max":
                misses.append(f"{check.name} {check.actual:.4g}{check.unit} > {check.limit:.4g}{check.unit}")
            else:
                misses.append(f"{check.name} {check.actual:.4g}{check.unit} < {check.limit:.4g}{check.unit}")
    return "miss (" + "; ".join(misses) + ")"


def _run_header_lines(run: RunResult) -> List[str]:
    cfg = run.config
    target = f", target={cfg.target_seconds:g}s" if cfg.target_seconds > 0 else ""
    lines = [
        f"Benchmark run: {run.run_id}",
        f"Label: {run.label or '-'}",
        f"Backend: {run.backend_label or '-'}"
        + (" [SYNTHETIC DEMO/LOCAL]" if run.synthetic else ""),
        f"Created: {run.created_at}  Duration: {format_ms(run.duration_ms)}",
        f"Config: iterations={cfg.iterations}, warmup={cfg.warmup}, "
        f"seed={cfg.seed}{target}",
    ]
    return lines


def render_run_plain(run: RunResult) -> str:
    lines = _run_header_lines(run)
    if run.synthetic:
        lines.append("")
        lines.append("SYNTHETIC DEMO WARNING: " + SYNTHETIC_NOTICE)
    lines.append("")
    headers = [
        "Case",
        "Suite",
        "Iter",
        "p50",
        "p95",
        "p99",
        "Throughput",
        "Memory",
        "Target",
    ]
    rows: List[List[str]] = []
    for case in run.cases:
        rows.append(
            [
                case.case_id,
                case.suite,
                str(case.iterations),
                format_ms(case.latency.p50_ms),
                format_ms(case.latency.p95_ms),
                format_ms(case.latency.p99_ms),
                _throughput_text(case),
                _memory_text(case),
                _target_detail(case),
            ]
        )
    lines.append(table_plain(headers, rows))
    if run.cases:
        p95_values = [case.latency.p95_ms for case in run.cases]
        lines.append("")
        lines.append(f"p95 by case sparkline: {sparkline(p95_values, width=60)}")
        lines.append("p95 by case graph:")
        lines.append(render_graph(p95_values, width=48, height=5))
        lines.append("")
        lines.append("Per-case latency sample sparklines:")
        for case in run.cases:
            trend = case_sparkline(case, width=32) or "(no samples)"
            lines.append(f"  {case.case_id:<18} {trend}")
    passed = run.targets_passed
    if passed is not None:
        lines.append("")
        lines.append("Target checks: " + ("PASS" if passed else "MISS"))
    return "\n".join(lines)


def _get_rich() -> Optional[Dict[str, Any]]:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text
    except Exception:
        return None
    return {
        "Console": Console,
        "Panel": Panel,
        "Table": Table,
        "Text": Text,
    }


def render_run_rich(run: RunResult, console: Any = None) -> bool:
    """Print a Rich benchmark summary. Returns False if Rich is unavailable."""

    rich = _get_rich()
    if rich is None:
        return False
    Console = rich["Console"]
    Panel = rich["Panel"]
    Table = rich["Table"]
    Text = rich["Text"]
    out = console if console is not None else Console()

    if run.synthetic:
        out.print(Panel(Text(SYNTHETIC_NOTICE, style="bold"), title="Synthetic demo data"))

    summary_lines = _run_header_lines(run)
    out.print(Panel(Text("\n".join(summary_lines)), title="QWAN benchmark"))

    table = Table(title="Results", show_lines=False)
    table.add_column("Case", no_wrap=True)
    table.add_column("Suite", no_wrap=True)
    table.add_column("Iter", justify="right")
    table.add_column("p50", justify="right")
    table.add_column("p95", justify="right")
    table.add_column("p99", justify="right")
    table.add_column("Throughput", justify="right")
    table.add_column("Memory", justify="right")
    table.add_column("Target")
    table.add_column("Trend")
    for case in run.cases:
        table.add_row(
            Text(case.case_id),
            Text(case.suite),
            str(case.iterations),
            format_ms(case.latency.p50_ms),
            format_ms(case.latency.p95_ms),
            format_ms(case.latency.p99_ms),
            _throughput_text(case),
            _memory_text(case),
            _target_detail(case),
            case_sparkline(case, width=14) or "-",
        )
    out.print(table)

    if run.cases:
        p95_values = [case.latency.p95_ms for case in run.cases]
        out.print(
            Text(
                "p95 by case: "
                + sparkline(p95_values, width=60)
                + "   (latency, lower is better)"
            )
        )
        out.print(Text(render_graph(p95_values, width=48, height=5)))
    if run.targets_passed is not None:
        status = "PASS" if run.targets_passed else "MISS"
        out.print(Text("Target checks: " + status, style="bold"))
    return True


def render_run(run: RunResult, console: Any = None, *, plain: bool = False) -> str:
    """Render a run with Rich when available (and not ``plain``), else plain.

    Prints to stdout/Rich console and returns the plain-text rendering so
    callers can also capture it programmatically.
    """

    text = render_run_plain(run)
    if not plain and render_run_rich(run, console=console):
        return text
    print(text)
    return text


def _delta_pct_text(delta: Optional[MetricDelta]) -> str:
    if delta is None or delta.baseline is None or delta.candidate is None:
        return "-"
    if delta.delta_pct is None:
        return "n/a"
    return format_percent(delta.delta_pct)


def _comparison_rows(comparison: RunComparison) -> List[List[str]]:
    rows: List[List[str]] = []
    for item in comparison.cases:
        p50 = item.metrics.get("latency_p50_ms")
        p95 = item.metrics.get("latency_p95_ms")
        p99 = item.metrics.get("latency_p99_ms")
        throughput = item.metrics.get("throughput_units_per_sec")
        memory = item.metrics.get("memory_traced_peak_bytes")
        if item.status in (STATUS_NEW, STATUS_REMOVED) or p95 is None:
            rows.append(
                [
                    item.case_id,
                    item.status,
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                ]
            )
            continue
        rows.append(
            [
                item.case_id,
                item.status,
                f"{format_ms(p95.baseline or 0.0)} / {format_ms(p95.candidate or 0.0)}",
                _delta_pct_text(p95),
                _delta_pct_text(p50),
                _delta_pct_text(p99),
                f"{format_rate(throughput.baseline or 0.0) if throughput else '-'} / "
                f"{format_rate(throughput.candidate or 0.0) if throughput else '-'}",
                _delta_pct_text(throughput),
                f"{format_bytes(int(memory.baseline)) if memory and memory.baseline is not None else '-'} / "
                f"{format_bytes(int(memory.candidate)) if memory and memory.candidate is not None else '-'}",
                _delta_pct_text(memory),
            ]
        )
    return rows


def _comparison_summary_lines(comparison: RunComparison) -> List[str]:
    counts = comparison.counts
    lines = [
        f"Baseline:  {comparison.baseline_run_id}  ({comparison.baseline_label or '-'}, "
        f"{comparison.baseline_backend_label or '-'})",
        f"Candidate: {comparison.candidate_run_id}  ({comparison.candidate_label or '-'}, "
        f"{comparison.candidate_backend_label or '-'})",
        f"Thresholds: regression >= {comparison.thresholds.regression_pct:g}%, "
        f"improvement >= {comparison.thresholds.improvement_pct:g}%",
        "Summary: "
        + ", ".join(
            [
                f"improved={counts.get(STATUS_IMPROVED, 0)}",
                f"regressed={counts.get(STATUS_REGRESSED, 0)}",
                f"unchanged={counts.get(STATUS_UNCHANGED, 0)}",
                f"new={counts.get(STATUS_NEW, 0)}",
                f"removed={counts.get(STATUS_REMOVED, 0)}",
            ]
        )
        + f" -> {'REGRESSION' if comparison.is_regression else 'OK'}",
    ]
    return lines


def render_comparison_plain(comparison: RunComparison) -> str:
    lines: List[str] = []
    if comparison.has_synthetic:
        lines.append("SYNTHETIC DEMO WARNING: " + SYNTHETIC_NOTICE)
        lines.append("")
    lines.extend(_comparison_summary_lines(comparison))
    lines.append("")
    headers = [
        "Case",
        "Status",
        "p95 base / cand",
        "p95 Δ%",
        "p50 Δ%",
        "p99 Δ%",
        "Throughput base / cand",
        "Tput Δ%",
        "Mem base / cand",
        "Mem Δ%",
    ]
    planes = _comparison_rows(comparison)
    lines.append(table_plain(headers, planes))
    if comparison.cases:
        p95_pairs: List[float] = []
        for item in comparison.cases:
            delta = item.metrics.get("latency_p95_ms")
            if delta is not None and delta.baseline is not None and delta.candidate is not None:
                p95_pairs.extend([float(delta.baseline), float(delta.candidate)])
        if p95_pairs:
            lines.append("")
            lines.append(
                "p95 baseline->candidate trace sparkline: "
                + sparkline(p95_pairs, width=60)
            )
    return "\n".join(lines)


def render_comparison_rich(comparison: RunComparison, console: Any = None) -> bool:
    rich = _get_rich()
    if rich is None:
        return False
    Console = rich["Console"]
    Panel = rich["Panel"]
    Table = rich["Table"]
    Text = rich["Text"]
    out = console if console is not None else Console()

    if comparison.has_synthetic:
        out.print(Panel(Text(SYNTHETIC_NOTICE, style="bold"), title="Synthetic demo data"))
    out.print(Panel(Text("\n".join(_comparison_summary_lines(comparison))), title="Run comparison"))

    table = Table(title="Baseline vs candidate")
    headers = [
        "Case",
        "Status",
        "p95 base / cand",
        "p95 Δ%",
        "p50 Δ%",
        "p99 Δ%",
        "Throughput base / cand",
        "Tput Δ%",
        "Mem base / cand",
        "Mem Δ%",
    ]
    for header in headers:
        table.add_column(header, no_wrap=(header == "Case"))
    for row in _comparison_rows(comparison):
        table.add_row(Text(row[0]), *[Text(cell) for cell in row[1:]])
    out.print(table)

    p95_pairs: List[float] = []
    for item in comparison.cases:
        delta = item.metrics.get("latency_p95_ms")
        if delta is not None and delta.baseline is not None and delta.candidate is not None:
            p95_pairs.extend([float(delta.baseline), float(delta.candidate)])
    if p95_pairs:
        out.print(
            Text(
                "p95 baseline->candidate trace: "
                + sparkline(p95_pairs, width=60)
            )
        )
    return True


def render_comparison(
    comparison: RunComparison,
    console: Any = None,
    *,
    plain: bool = False,
) -> str:
    text = render_comparison_plain(comparison)
    if not plain and render_comparison_rich(comparison, console=console):
        return text
    print(text)
    return text


def render_history_plain(runs: Sequence[RunResult]) -> str:
    if not runs:
        return "No benchmark runs recorded in history."
    headers = ["Run ID", "Created", "Label", "Backend", "Cases", "Duration", "Synthetic"]
    rows: List[List[str]] = []
    for run in runs:
        rows.append(
            [
                run.run_id,
                run.created_at,
                run.label or "-",
                run.backend_label or "-",
                str(len(run.cases)),
                format_ms(run.duration_ms),
                "yes" if run.synthetic else "no",
            ]
        )
    return table_plain(headers, rows)


def render_history_rich(runs: Sequence[RunResult], console: Any = None) -> bool:
    rich = _get_rich()
    if rich is None:
        return False
    Console = rich["Console"]
    Table = rich["Table"]
    Text = rich["Text"]
    out = console if console is not None else Console()
    if not runs:
        out.print("No benchmark runs recorded in history.")
        return True
    table = Table(title="Benchmark history")
    for header in ("Run ID", "Created", "Label", "Backend", "Cases", "Duration", "Synthetic"):
        table.add_column(header, no_wrap=(header == "Run ID"))
    for run in runs:
        table.add_row(
            Text(run.run_id),
            run.created_at,
            Text(run.label or "-"),
            Text(run.backend_label or "-"),
            str(len(run.cases)),
            format_ms(run.duration_ms),
            "yes" if run.synthetic else "no",
        )
    out.print(table)
    return True


def render_suites_plain(suites: Sequence[SuiteInfo], workloads: Sequence[Any]) -> str:
    headers = ["Suite", "Title", "Case ID", "Units", "Description"]
    rows: List[List[str]] = []
    for info in suites:
        for case_id in info.case_ids:
            workload = None
            for candidate in workloads:
                if candidate.case_id == case_id:
                    workload = candidate
                    break
            rows.append(
                [
                    info.name,
                    info.title,
                    case_id,
                    f"{workload.unit_label}/iter" if workload is not None else "-",
                    info.description,
                ]
            )
    text = table_plain(headers, rows)
    return (
        "Built-in suites (synthetic demo/local workloads only):\n" + text
    )


def render_suites_rich(
    suites: Sequence[SuiteInfo],
    workloads: Sequence[Any],
    console: Any = None,
) -> bool:
    rich = _get_rich()
    if rich is None:
        return False
    Console = rich["Console"]
    Table = rich["Table"]
    Text = rich["Text"]
    out = console if console is not None else Console()
    table = Table(title="Built-in benchmark suites (synthetic demo/local)")
    for header in ("Suite", "Title", "Case ID", "Units", "Description"):
        table.add_column(header)
    for info in suites:
        for case_id in info.case_ids:
            workload = None
            for candidate in workloads:
                if candidate.case_id == case_id:
                    workload = candidate
                    break
            table.add_row(
                Text(info.name),
                Text(info.title),
                Text(case_id),
                Text(f"{workload.unit_label}/iter" if workload is not None else "-"),
                Text(info.description),
            )
    out.print(table)
    return True


def render_target_checks(checks: Sequence[TargetCheck]) -> str:
    if not checks:
        return "No target checks configured."
    rows = [
        [
            check.name,
            check.metric,
            f"{check.actual:.6g}",
            ("<=" if check.comparison == "max" else ">="),
            f"{check.limit:.6g}",
            check.unit,
            "PASS" if check.passed else "MISS",
        ]
        for check in checks
    ]
    return table_plain(
        ["Check", "Metric", "Actual", "Bound", "Limit", "Unit", "Result"], rows
    )
