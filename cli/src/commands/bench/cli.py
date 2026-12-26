"""Argparse command surface for ``qwan bench``.

Commands: ``run``, ``compare``, ``history``, ``export``, ``suites``.
The module is self-contained (no dependency on a specific top-level dispatcher)
and exposes :func:`register`, :func:`build_parser`, :func:`handle_args` and
:func:`main` for integration.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import export
from .compare import ComparisonThresholds, compare_runs
from .history import DEFAULT_HISTORY_RELATIVE, HistoryError, HistoryStore
from .models import (
    SYNTHETIC_NOTICE,
    BenchmarkConfig,
    RunResult,
)
from .render import (
    render_comparison,
    render_comparison_plain,
    render_history_plain,
    render_history_rich,
    render_run,
    render_run_plain,
    render_suites_plain,
    render_suites_rich,
)
from .runner import BenchmarkError, BenchmarkRunner
from .suites import WORKLOADS, list_suites, select_workloads
from .tui import run_tui


def _error(message: str) -> None:
    print(f"Error: {message}", file=sys.stderr)


def _print_text(text: str) -> None:
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _history_store(args: argparse.Namespace) -> HistoryStore:
    path = getattr(args, "history", None)
    max_runs = int(getattr(args, "max_history", 100) or 100)
    if path is not None:
        return HistoryStore(Path(path), max_runs=max_runs)
    return HistoryStore.default(max_runs=max_runs)


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        config = BenchmarkConfig(
            iterations=int(args.iterations),
            warmup=int(args.warmup),
            target_seconds=float(args.target_seconds),
            max_iterations=int(args.max_iterations),
            seed=int(args.seed),
            suites=tuple(args.suite or ()),
            cases=tuple(args.case or ()),
            measure_memory=bool(args.measure_memory),
            target_p95_ms=args.target_p95_ms,
            target_throughput=args.target_throughput,
        ).validate()
    except ValueError as exc:
        _error(str(exc))
        return 2

    store = _history_store(args)
    save_history = not args.no_history
    fmt = args.format
    machine_format = fmt in ("json", "csv", "md", "markdown")

    if args.tui:
        try:
            run = run_tui(
                config,
                history_store=store if save_history else None,
                save_history=save_history,
                label=args.label,
            )
        except (BenchmarkError, ValueError, HistoryError) as exc:
            _error(str(exc))
            return 1
        except Exception as exc:  # TUI/backend failure surfaces a clean error
            _error(f"TUI benchmark failed: {exc}")
            return 1
        if run is None:
            _error("benchmark did not produce a result")
            return 1
        if machine_format:
            _print_text(export.format_run(run, fmt))
    else:
        runner = BenchmarkRunner()
        try:
            run = runner.run(config, label=args.label)
        except (BenchmarkError, ValueError) as exc:
            _error(str(exc))
            return 1
        if save_history:
            try:
                store.save_run(run)
            except HistoryError as exc:
                print(f"Warning: could not save history: {exc}", file=sys.stderr)
        if machine_format:
            _print_text(export.format_run(run, fmt))
        elif fmt == "plain":
            print(render_run_plain(run))
            if save_history:
                print(f"Saved to history: {store.path}")
        else:
            render_run(run)
            if save_history:
                print(f"Saved to history: {store.path}")

    if args.baseline:
        try:
            baseline = store.resolve(args.baseline, exclude_run_id=run.run_id)
        except HistoryError as exc:
            baseline = None
            print(f"Warning: {exc}", file=sys.stderr)
        if baseline is None:
            print("Warning: no baseline run available for comparison.", file=sys.stderr)
        else:
            try:
                thresholds = ComparisonThresholds(
                    regression_pct=float(args.regression_pct),
                    improvement_pct=float(args.improvement_pct),
                ).validate()
            except ValueError as exc:
                _error(str(exc))
                return 2
            comparison = compare_runs(baseline, run, thresholds)
            if machine_format:
                print(
                    "Warning: --baseline diff is only rendered for --format table/plain; "
                    "use 'bench compare' with --format json/csv/md for exports.",
                    file=sys.stderr,
                )
            elif fmt == "plain":
                print(render_comparison_plain(comparison))
            else:
                render_comparison(comparison)
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    try:
        thresholds = ComparisonThresholds(
            regression_pct=float(args.regression_pct),
            improvement_pct=float(args.improvement_pct),
        ).validate()
    except ValueError as exc:
        _error(str(exc))
        return 2
    store = _history_store(args)
    try:
        candidate = store.resolve(args.candidate)
        if candidate is None:
            _error(f"no candidate benchmark run found in {store.path}")
            return 1
        baseline = store.resolve(args.baseline, exclude_run_id=candidate.run_id)
        if baseline is None:
            _error(
                f"no baseline benchmark run matching {args.baseline!r} found in {store.path}"
            )
            return 1
    except HistoryError as exc:
        _error(str(exc))
        return 1

    comparison = compare_runs(baseline, candidate, thresholds)
    fmt = args.format
    if fmt == "table":
        render_comparison(comparison)
    elif fmt == "plain":
        print(render_comparison_plain(comparison))
    else:
        _print_text(export.format_comparison(comparison, fmt))

    if args.fail_on_regression and comparison.is_regression:
        return 1
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    store = _history_store(args)
    try:
        if args.clear:
            store.clear()
            print("Benchmark history cleared.")
            return 0
        if args.prune is not None:
            removed = store.prune(int(args.prune))
            print(f"Removed {removed} run(s) from history.")
            return 0
        runs = store.list_runs(limit=args.limit)
    except (HistoryError, ValueError) as exc:
        _error(str(exc))
        return 1

    fmt = args.format
    if fmt == "json":
        _print_text(export.to_json(runs))
    elif fmt == "csv":
        _print_text(export.runs_to_csv(runs))
    elif fmt in ("md", "markdown"):
        _print_text(export.runs_to_markdown(runs))
    elif fmt == "plain":
        print(render_history_plain(runs))
    else:
        if not render_history_rich(runs):
            print(render_history_plain(runs))
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    store = _history_store(args)
    try:
        run = store.resolve(args.run)
        if run is None:
            _error(f"no benchmark run matching {args.run!r} found in {store.path}")
            return 1
        comparison = None
        if args.baseline is not None:
            baseline = store.resolve(args.baseline, exclude_run_id=run.run_id)
            if baseline is None:
                _error(
                    f"no baseline benchmark run matching {args.baseline!r} found in {store.path}"
                )
                return 1
            thresholds = ComparisonThresholds(
                regression_pct=float(args.regression_pct),
                improvement_pct=float(args.improvement_pct),
            ).validate()
            comparison = compare_runs(baseline, run, thresholds)
    except HistoryError as exc:
        _error(str(exc))
        return 1
    except ValueError as exc:
        _error(str(exc))
        return 2

    try:
        if args.format:
            fmt = export.normalise_format(args.format)
        elif args.output:
            fmt = export.detect_format(args.output)
        else:
            fmt = "json"
    except ValueError as exc:
        _error(str(exc))
        return 2

    if comparison is not None:
        text = export.format_comparison(comparison, fmt)
    else:
        text = export.format_run(run, fmt)

    if args.output:
        try:
            if comparison is not None:
                target = export.export_comparison(comparison, args.output, fmt)
            else:
                target = export.export_run(run, args.output, fmt)
        except (OSError, ValueError) as exc:
            _error(str(exc))
            return 1
        print(f"Exported to {target}")
    else:
        _print_text(text)
    return 0


def _cmd_suites(args: argparse.Namespace) -> int:
    infos = list_suites()
    workloads = list(WORKLOADS)
    fmt = args.format
    if fmt == "json":
        payload = {
            "synthetic_notice": SYNTHETIC_NOTICE,
            "suites": [
                {
                    **info.to_dict(),
                    "workloads": [
                        {
                            "case_id": workload.case_id,
                            "suite": workload.suite,
                            "title": workload.title,
                            "description": workload.description,
                            "unit_label": workload.unit_label,
                            "units_per_iteration": workload.units_per_iteration,
                            "params": dict(workload.params),
                            "synthetic": workload.synthetic,
                            "backend_label": workload.backend_label,
                        }
                        for workload in workloads
                        if workload.suite == info.name
                    ],
                }
                for info in infos
            ],
        }
        _print_text(export.to_json(payload))
    elif fmt in ("md", "markdown"):
        _print_text("```text\n" + render_suites_plain(infos, workloads) + "\n```\n")
    elif fmt == "plain":
        print(render_suites_plain(infos, workloads))
    else:
        if not render_suites_rich(infos, workloads):
            print(render_suites_plain(infos, workloads))
    return 0


_HANDLERS: Dict[str, Callable[[argparse.Namespace], int]] = {
    "run": _cmd_run,
    "compare": _cmd_compare,
    "history": _cmd_history,
    "export": _cmd_export,
    "suites": _cmd_suites,
}


def handle_args(args: argparse.Namespace) -> int:
    """Dispatch parsed ``bench`` arguments and return a process exit code."""

    handler = getattr(args, "bench_handler", None)
    if handler is None:
        handler = _HANDLERS.get(getattr(args, "bench_action", "") or "")
    if handler is None:
        _error("missing bench subcommand (run, compare, history, export, suites)")
        return 2
    return int(handler(args))


def _add_run_parser(subparsers: Any) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "run",
        help="Run synthetic or custom benchmark workloads",
        description=(
            "Run benchmark workloads. Built-in suites are synthetic demo/local "
            "workloads and are labelled as such."
        ),
    )
    parser.add_argument(
        "--suite",
        action="append",
        default=None,
        metavar="SUITE",
        help="Suite to run (repeatable): compile, load, tokenize, matmul, generate, retrieval",
    )
    parser.add_argument(
        "--case",
        action="append",
        default=None,
        metavar="CASE_ID",
        help="Specific case id to run (repeatable)",
    )
    parser.add_argument("--iterations", type=int, default=10, help="Measured iterations per case (default: 10)")
    parser.add_argument("--warmup", type=int, default=2, help="Warmup iterations per case (default: 2)")
    parser.add_argument(
        "--target",
        type=float,
        default=0.0,
        dest="target_seconds",
        help="Target measured seconds per case; 0 disables (repeats up to --max-iterations)",
    )
    parser.add_argument("--max-iterations", type=int, default=1000, help="Cap for target-driven iteration count (default: 1000)")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic base seed (default: 42)")
    parser.add_argument("--no-memory", action="store_false", dest="measure_memory", default=True, help="Disable memory probing")
    parser.add_argument("--target-p95-ms", type=float, default=None, help="Optional p95 latency target in milliseconds")
    parser.add_argument(
        "--target-throughput",
        type=float,
        default=None,
        help="Optional minimum throughput target in workload units/second",
    )
    parser.add_argument("--label", default=None, help="Human-readable run label")
    parser.add_argument("--history", type=Path, default=None, help=f"History file (default: {DEFAULT_HISTORY_RELATIVE})")
    parser.add_argument("--no-history", action="store_true", help="Do not save this run to history")
    parser.add_argument(
        "--format",
        choices=("table", "plain", "json", "csv", "markdown", "md"),
        default="table",
        help="Output format (default: table; Rich falls back to plain)",
    )
    parser.add_argument("--tui", action="store_true", help="Launch live Textual results table")
    parser.add_argument("--baseline", default=None, help="Compare against baseline run ref (table/plain output only)")
    parser.add_argument("--regression-pct", type=float, default=5.0, help="Baseline regression threshold percent (default: 5)")
    parser.add_argument("--improvement-pct", type=float, default=5.0, help="Baseline improvement threshold percent (default: 5)")
    parser.set_defaults(bench_handler=_cmd_run)
    return parser


def _add_compare_parser(subparsers: Any) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "compare",
        help="Compare two stored benchmark runs (baseline vs candidate)",
        description="Compare a candidate benchmark run against a baseline run from history.",
    )
    parser.add_argument("--history", type=Path, default=None, help=f"History file (default: {DEFAULT_HISTORY_RELATIVE})")
    parser.add_argument("--baseline", default="previous", help="Baseline run id/prefix or latest/previous (default: previous)")
    parser.add_argument("--candidate", default="latest", help="Candidate run id/prefix or latest (default: latest)")
    parser.add_argument("--regression-pct", type=float, default=5.0, help="Regression threshold percent (default: 5)")
    parser.add_argument("--improvement-pct", type=float, default=5.0, help="Improvement threshold percent (default: 5)")
    parser.add_argument(
        "--format",
        choices=("table", "plain", "json", "csv", "markdown", "md"),
        default="table",
        help="Output format (default: table)",
    )
    parser.add_argument("--fail-on-regression", action="store_true", help="Exit non-zero when any case regresses")
    parser.set_defaults(bench_handler=_cmd_compare)
    return parser


def _add_history_parser(subparsers: Any) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "history",
        help="List, prune or clear stored benchmark runs",
        description="Inspect stored benchmark history.",
    )
    parser.add_argument("--history", type=Path, default=None, help=f"History file (default: {DEFAULT_HISTORY_RELATIVE})")
    parser.add_argument("--limit", type=int, default=20, help="Maximum runs to show newest-first (default: 20)")
    parser.add_argument(
        "--format",
        choices=("table", "plain", "json", "csv", "markdown", "md"),
        default="table",
        help="Output format (default: table)",
    )
    parser.add_argument("--clear", action="store_true", help="Delete all stored runs")
    parser.add_argument("--prune", type=int, default=None, metavar="KEEP", help="Keep only the newest KEEP runs")
    parser.set_defaults(bench_handler=_cmd_history)
    return parser


def _add_export_parser(subparsers: Any) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "export",
        help="Export a stored run or comparison as JSON/CSV/Markdown",
        description="Export benchmark history runs or comparisons to a file or stdout.",
    )
    parser.add_argument("--history", type=Path, default=None, help=f"History file (default: {DEFAULT_HISTORY_RELATIVE})")
    parser.add_argument("--run", default="latest", help="Run id/prefix or latest (default: latest)")
    parser.add_argument("--baseline", default=None, help="If set, export comparison of --run against this baseline ref")
    parser.add_argument("--regression-pct", type=float, default=5.0, help="Regression threshold percent for comparison")
    parser.add_argument("--improvement-pct", type=float, default=5.0, help="Improvement threshold percent for comparison")
    parser.add_argument(
        "--format",
        choices=("json", "csv", "markdown", "md"),
        default=None,
        help="Export format (default: inferred from --output suffix, else json)",
    )
    parser.add_argument("-o", "--output", type=Path, default=None, help="Output file path (default: stdout)")
    parser.set_defaults(bench_handler=_cmd_export)
    return parser


def _add_suites_parser(subparsers: Any) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "suites",
        help="List built-in benchmark suites and workloads",
        description="List built-in synthetic benchmark suites, cases and units.",
    )
    parser.add_argument(
        "--format",
        choices=("table", "plain", "json", "markdown", "md"),
        default="table",
        help="Output format (default: table)",
    )
    parser.set_defaults(bench_handler=_cmd_suites)
    return parser


def configure_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Attach the ``run/compare/history/export/suites`` subcommands to a parser."""

    subparsers = parser.add_subparsers(dest="bench_action", metavar="COMMAND")
    _add_run_parser(subparsers)
    _add_compare_parser(subparsers)
    _add_history_parser(subparsers)
    _add_export_parser(subparsers)
    _add_suites_parser(subparsers)
    parser.set_defaults(func=handle_args)
    return parser


def build_parser(prog: str = "qwan bench") -> argparse.ArgumentParser:
    """Build a standalone parser for the bench command."""

    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "QWAN benchmark runner. Built-in workloads are synthetic demo/local "
            "timings clearly labelled as such; custom callable runners are supported."
        ),
    )
    return configure_parser(parser)


def register(subparsers: Any, name: str = "bench") -> argparse.ArgumentParser:
    """Register ``qwan bench`` on an existing argparse subparsers action."""

    parser = subparsers.add_parser(
        name,
        help="Run, compare and export benchmark suites",
        description="Benchmark runner with suites, comparison, history, exports and a live TUI.",
    )
    configure_parser(parser)
    return parser


register_subparser = register


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point returning a process exit code."""

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return handle_args(args)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
