"""Live results table TUI for the benchmark runner (Textual).

The benchmark executes in a background thread while case results stream into a
Textual ``DataTable``. When Textual is unavailable (or ``QWAN_BENCH_PLAIN`` is
set), :func:`run_tui` degrades to a synchronous run plus Rich/plain output.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, Optional, Sequence

from .harness import MeasurementHarness
from .history import HistoryStore
from .models import SYNTHETIC_NOTICE, BenchmarkConfig, CaseResult, RunResult
from .render import case_sparkline, render_run, sparkline
from .runner import BenchmarkRunner
from .suites import Workload
from .util import format_bytes, format_ms, format_rate

try:  # Textual is optional at import time so non-TUI paths stay importable.
    from textual.app import App, ComposeResult
    from textual.widgets import DataTable, Footer, Header, Static

    HAS_TEXTUAL = True
except Exception:  # pragma: no cover - exercised only without Textual
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    DataTable = object  # type: ignore[assignment,misc]
    Footer = object  # type: ignore[assignment,misc]
    Header = object  # type: ignore[assignment,misc]
    Static = object  # type: ignore[assignment,misc]
    HAS_TEXTUAL = False


_TABLE_COLUMNS = (
    ("case", "Case"),
    ("suite", "Suite"),
    ("status", "Status"),
    ("iter", "Iter"),
    ("p50", "p50"),
    ("p95", "p95"),
    ("p99", "p99"),
    ("throughput", "Throughput"),
    ("memory", "Memory"),
    ("trend", "Trend"),
)


if HAS_TEXTUAL:

    class BenchTUIApp(App):
        """Textual application showing live benchmark results."""

        TITLE = "QWAN Bench"
        SUB_TITLE = "live results table"
        BINDINGS = [
            ("q", "quit", "Quit"),
            ("ctrl+c", "quit", "Quit"),
        ]
        CSS = """
        #banner {
            padding: 0 1;
        }
        #results {
            height: 1fr;
        }
        #summary {
            padding: 1;
            height: auto;
        }
        """

        def __init__(
            self,
            config: Optional[BenchmarkConfig] = None,
            *,
            workloads: Optional[Sequence[Workload]] = None,
            harness: Optional[MeasurementHarness] = None,
            history_store: Optional[HistoryStore] = None,
            save_history: bool = True,
            label: Optional[str] = None,
            run_id: Optional[str] = None,
            metadata: Optional[Dict[str, Any]] = None,
        ) -> None:
            super().__init__()
            self.config = (config or BenchmarkConfig()).validate()
            self.workloads = list(workloads) if workloads is not None else None
            self.harness = harness
            self.history_store = history_store
            self.save_history = bool(save_history)
            self.label = label
            self.run_id = run_id
            self.metadata = metadata
            self.runner = BenchmarkRunner(harness=harness, workloads=self.workloads)
            self.result: Optional[RunResult] = None
            self.error: Optional[BaseException] = None
            self.history_saved_path: Optional[str] = None
            self.history_error: Optional[str] = None
            self._row_keys: Dict[str, str] = {}
            self._started = False

        def compose(self) -> "ComposeResult":
            yield Header()
            yield Static("QWAN benchmark — preparing live results...", id="banner")
            yield DataTable(id="results")
            yield Static(
                "Starting benchmark...\nPress q after completion to quit.",
                id="summary",
            )
            yield Footer()

        def on_mount(self) -> None:
            table = self.query_one("#results", DataTable)
            for column_key, column_label in _TABLE_COLUMNS:
                table.add_column(column_label, key=column_key)
            try:
                resolved = self.runner.resolve_workloads(self.config)
            except Exception as exc:
                self.error = exc
                self._set_summary(f"Benchmark setup failed: {exc}")
                return
            for index, workload in enumerate(resolved):
                row_key = f"row-{index}"
                self._row_keys[workload.case_id] = row_key
                table.add_row(
                    workload.case_id,
                    workload.suite,
                    "pending",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    key=row_key,
                )
            banner = self._banner_text(resolved)
            try:
                self.query_one("#banner", Static).update(banner)
            except Exception:
                pass
            self._started = True
            thread = threading.Thread(
                target=self._worker,
                name="qwan-bench-worker",
                daemon=True,
            )
            thread.start()

        def _banner_text(self, workloads: Sequence[Workload]) -> str:
            synthetic = any(bool(workload.synthetic) for workload in workloads)
            cfg = self.config
            parts = [
                f"cases={len(workloads)}",
                f"iterations={cfg.iterations}",
                f"warmup={cfg.warmup}",
                f"seed={cfg.seed}",
            ]
            if cfg.target_seconds > 0:
                parts.append(f"target={cfg.target_seconds:g}s")
            prefix = (
                "SYNTHETIC DEMO/LOCAL WORKLOADS — not real model measurements"
                if synthetic
                else "Custom callable workloads"
            )
            return f"{prefix} | " + ", ".join(parts)

        def _set_summary(self, text: str) -> None:
            try:
                self.query_one("#summary", Static).update(text)
            except Exception:
                pass

        def _worker(self) -> None:
            def progress(result: CaseResult, done: int, total: int) -> None:
                try:
                    self.call_from_thread(self._apply_case_result, result, done, total)
                except Exception:
                    pass

            try:
                run = self.runner.run(
                    self.config,
                    progress=progress,
                    label=self.label,
                    metadata=self.metadata,
                    run_id=self.run_id,
                )
            except Exception as exc:
                self.error = exc
                try:
                    self.call_from_thread(self._on_worker_error, exc)
                except Exception:
                    pass
                return
            self.result = run
            if self.history_store is not None and self.save_history:
                try:
                    self.history_store.save_run(run)
                    self.history_saved_path = str(self.history_store.path)
                except Exception as exc:
                    self.history_error = str(exc)
            try:
                self.call_from_thread(self._on_finished, run)
            except Exception:
                pass

        def _apply_case_result(
            self,
            case: CaseResult,
            done: int,
            total: int,
        ) -> None:
            table = self.query_one("#results", DataTable)
            row_key = self._row_keys.get(case.case_id)
            if row_key is None:
                row_key = f"row-{len(self._row_keys)}"
                self._row_keys[case.case_id] = row_key
                table.add_row(
                    case.case_id,
                    case.suite,
                    "done",
                    str(case.iterations),
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    key=row_key,
                )
            updates = {
                "status": "done",
                "iter": str(case.iterations),
                "p50": format_ms(case.latency.p50_ms),
                "p95": format_ms(case.latency.p95_ms),
                "p99": format_ms(case.latency.p99_ms),
                "throughput": f"{format_rate(case.units_per_second)} {case.unit_label}",
                "memory": (
                    format_bytes(
                        case.memory.traced_peak_bytes or case.memory.rss_peak_bytes
                    )
                    if case.memory.measured
                    else "off"
                ),
                "trend": case_sparkline(case, width=12) or "-",
            }
            for column_key, value in updates.items():
                try:
                    table.update_cell(row_key, column_key, value)
                except Exception:
                    pass
            self._set_summary(
                f"Running... {done}/{total} cases complete"
                + (" (targets checked as cases finish)" if self.config.target_p95_ms or self.config.target_throughput else "")
            )

        def _on_worker_error(self, exc: BaseException) -> None:
            self._set_summary(f"Benchmark failed: {exc}")

        def _on_finished(self, run: RunResult) -> None:
            p95_values = [case.latency.p95_ms for case in run.cases]
            lines = [
                f"Completed {len(run.cases)} case(s) in {format_ms(run.duration_ms)} | run {run.run_id}",
                f"Backend: {run.backend_label or '-'}"
                + (" (synthetic demo/local)" if run.synthetic else ""),
            ]
            if run.synthetic:
                lines.append("WARNING: " + SYNTHETIC_NOTICE)
            if p95_values:
                lines.append("p95 by case: " + (sparkline(p95_values, width=48) or "-"))
            targets = run.targets_passed
            if targets is not None:
                lines.append("Target checks: " + ("PASS" if targets else "MISS"))
            if self.history_saved_path:
                lines.append(f"Saved to history: {self.history_saved_path}")
            if self.history_error:
                lines.append(f"History save warning: {self.history_error}")
            lines.append("Press q to quit.")
            self._set_summary("\n".join(lines))

        def action_quit(self) -> None:
            self.exit()

else:

    class BenchTUIApp:  # type: ignore[no-redef]
        """Fallback placeholder when Textual is not installed."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "Textual is not installed; install Textual or run with plain/Rich output"
            )


def is_tui_available() -> bool:
    """Return True when the Textual live table can be launched."""

    return bool(HAS_TEXTUAL) and os.environ.get("QWAN_BENCH_PLAIN", "") in ("", "0", "false", "False")


def run_tui(
    config: Optional[BenchmarkConfig] = None,
    *,
    workloads: Optional[Sequence[Workload]] = None,
    harness: Optional[MeasurementHarness] = None,
    history_store: Optional[HistoryStore] = None,
    save_history: bool = True,
    label: Optional[str] = None,
    run_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    console: Any = None,
) -> Optional[RunResult]:
    """Launch the live Textual results table and return the completed run.

    Falls back to a synchronous benchmark + Rich/plain render when Textual is
    unavailable or ``QWAN_BENCH_PLAIN`` is set. Any benchmark error raised in
    the worker is re-raised after the app exits.
    """

    cfg = (config or BenchmarkConfig()).validate()
    if not is_tui_available():
        runner = BenchmarkRunner(harness=harness, workloads=workloads)
        run = runner.run(config=cfg, label=label, run_id=run_id, metadata=metadata)
        if history_store is not None and save_history:
            try:
                history_store.save_run(run)
            except Exception:
                pass
        render_run(run, console=console, plain=os.environ.get("QWAN_BENCH_PLAIN", "") not in ("", "0", "false", "False"))
        return run

    app = BenchTUIApp(
        cfg,
        workloads=workloads,
        harness=harness,
        history_store=history_store,
        save_history=save_history,
        label=label,
        run_id=run_id,
        metadata=metadata,
    )
    app.run()
    if app.error is not None:
        raise app.error
    return app.result
