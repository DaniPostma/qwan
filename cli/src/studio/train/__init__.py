"""QWAN Studio training dashboard TUI.

Public package root for A33. Core store/adapters/renderers have no Textual
import; Textual symbols are resolved lazily so non-TUI consumers (plain Rich
render, snapshot export, trainer callback adapters) work without booting the
UI.

Quick start::

    from studio.train import RunStore, TrainScreen

    store = RunStore(seed_demo=True)
    screen = TrainScreen(store)

Standalone::

    python -m studio.train
    python -m studio.train --plain
    python -m studio.train --jsonl metrics.jsonl --snapshot out/train-snapshot.json
"""

from __future__ import annotations

import importlib
from typing import Any

from .adapters import (
    CallbackTrainerAdapter,
    JSONLTrainerAdapter,
    MockTrainerFeed,
    TrainerMetricsAdapter,
)
from .charts import (
    ChartSeries,
    block_plot,
    line_plot,
    progress_bar,
    progress_bar_text,
    sparkline,
    sparkline_text,
)
from .demo import (
    DemoRunSpec,
    base_config,
    default_demo_runs,
    evaluate_demo_at,
    generate_demo_run,
    make_live_demo_run,
)
from .hooks import CallbackHooks, CompositeHooks, TrainControlHooks, dispatch_hook
from .logs import LogFilter, filter_logs, format_log_line, infer_level, next_level
from .models import (
    ACTIVE_STATUSES,
    CHECKPOINT_KINDS,
    LOG_LEVELS,
    METRIC_KINDS,
    RUN_STATUSES,
    TERMINAL_STATUSES,
    CheckpointInfo,
    LogEntry,
    MetricPoint,
    MetricSeries,
    RunSummary,
    TrainConfig,
    TrainRunState,
    TrainStoreState,
    checkpoint_delta,
    empty_summary,
    normalize_metric_kind,
    normalize_status,
    series_color,
)
from .render import (
    render_charts,
    render_checkpoint_panel,
    render_compare,
    render_controls,
    render_metric_cards,
    render_run_list,
    render_text_dashboard,
    render_text_dashboard_plain,
    render_topbar,
)
from .snapshot import (
    SNAPSHOT_SCHEMA,
    build_snapshot,
    export_snapshot,
    parse_snapshot,
    run_snapshot,
    snapshot_to_state,
    snapshot_to_text,
    write_snapshot,
)
from .store import RunStore, run_from_dict
from .util import (
    DeterministicRNG,
    clamp,
    fmt_bytes,
    fmt_clock,
    fmt_duration,
    fmt_int,
    fmt_lr,
    fmt_number,
    fmt_percent,
    fmt_signed,
    json_safe,
    lr_at_step,
    make_rng,
    recompute_summary,
)

__version__ = "0.1.0"

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "TrainScreen": (".screen", "TrainScreen"),
    "TrainingDashboardScreen": (".screen", "TrainingDashboardScreen"),
    "build_train_screen": (".screen", "build_train_screen"),
    "create_train_screen": (".screen", "create_train_screen"),
    "TrainDashboardApp": (".app", "TrainDashboardApp"),
    "run_standalone": (".app", "run_standalone"),
    "main": (".app", "main"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is not None:
        module_name, attr = target
        module = importlib.import_module(module_name, __name__)
        value = getattr(module, attr)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORTS))


__all__ = [
    # models
    "RUN_STATUSES",
    "ACTIVE_STATUSES",
    "TERMINAL_STATUSES",
    "METRIC_KINDS",
    "CHECKPOINT_KINDS",
    "LOG_LEVELS",
    "TrainConfig",
    "MetricPoint",
    "MetricSeries",
    "RunSummary",
    "CheckpointInfo",
    "LogEntry",
    "TrainRunState",
    "TrainStoreState",
    "normalize_status",
    "normalize_metric_kind",
    "checkpoint_delta",
    "empty_summary",
    "series_color",
    # store & adapters
    "RunStore",
    "run_from_dict",
    "MockTrainerFeed",
    "TrainerMetricsAdapter",
    "CallbackTrainerAdapter",
    "JSONLTrainerAdapter",
    "TrainControlHooks",
    "CallbackHooks",
    "CompositeHooks",
    "dispatch_hook",
    # demo
    "DemoRunSpec",
    "base_config",
    "default_demo_runs",
    "generate_demo_run",
    "make_live_demo_run",
    "evaluate_demo_at",
    # charts & render
    "ChartSeries",
    "sparkline",
    "sparkline_text",
    "progress_bar",
    "progress_bar_text",
    "block_plot",
    "line_plot",
    "render_topbar",
    "render_controls",
    "render_metric_cards",
    "render_charts",
    "render_run_list",
    "render_checkpoint_panel",
    "render_compare",
    "render_text_dashboard",
    "render_text_dashboard_plain",
    # logs
    "LogFilter",
    "filter_logs",
    "format_log_line",
    "infer_level",
    "next_level",
    # snapshot
    "SNAPSHOT_SCHEMA",
    "build_snapshot",
    "write_snapshot",
    "export_snapshot",
    "parse_snapshot",
    "snapshot_to_state",
    "snapshot_to_text",
    "run_snapshot",
    # util
    "DeterministicRNG",
    "make_rng",
    "clamp",
    "fmt_number",
    "fmt_int",
    "fmt_percent",
    "fmt_bytes",
    "fmt_duration",
    "fmt_clock",
    "fmt_lr",
    "fmt_signed",
    "json_safe",
    "lr_at_step",
    "recompute_summary",
    # lazy Textual
    "TrainScreen",
    "TrainingDashboardScreen",
    "build_train_screen",
    "create_train_screen",
    "TrainDashboardApp",
    "run_standalone",
    "main",
]
