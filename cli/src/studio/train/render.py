"""Rich text renderers shared by the Textual widgets and plain fallback."""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

from rich.text import Text

from .charts import ChartSeries, SPARK_GLYPHS_ASCII, block_plot, progress_bar, progress_bar_text, sparkline
from .logs import LEVEL_LABELS, LEVEL_STYLES, LogFilter
from .models import (
    METRIC_LABELS,
    STATUS_LABELS,
    CheckpointInfo,
    LogEntry,
    TrainRunState,
    TrainStoreState,
    checkpoint_delta,
    is_terminal_status,
)
from .util import (
    DASH,
    fit,
    fmt_bytes,
    fmt_clock,
    fmt_duration,
    fmt_int,
    fmt_lr,
    fmt_number,
    fmt_percent,
    fmt_short_clock,
    fmt_signed,
    truncate,
)

STATUS_FILTERS: tuple[str, ...] = ("all", "running", "paused", "completed", "failed", "queued", "stopped")

STATUS_STYLES: dict[str, str] = {
    "queued": "bright_blue",
    "running": "bright_cyan",
    "paused": "yellow",
    "completed": "bright_green",
    "failed": "bright_red",
    "stopped": "grey62",
}

STATUS_GLYPHS: dict[str, str] = {
    "queued": "\u2026",
    "running": "\u25b6",
    "paused": "\u2016",
    "completed": "\u2713",
    "failed": "\u2717",
    "stopped": "\u25a0",
}

KIND_STYLES: dict[str, str] = {
    "final": "bright_green",
    "best": "yellow",
    "epoch": "bright_blue",
    "step": "grey62",
}


def status_style(status: str) -> str:
    return STATUS_STYLES.get(status, "white")


def status_glyph(status: str) -> str:
    return STATUS_GLYPHS.get(status, "?")


def next_status_filter(current: str) -> str:
    try:
        idx = STATUS_FILTERS.index(current)
    except ValueError:
        idx = 0
    return STATUS_FILTERS[(idx + 1) % len(STATUS_FILTERS)]


def matches_run(run: TrainRunState, query: str = "", status_filter: str = "all") -> bool:
    if status_filter and status_filter != "all" and run.status != status_filter:
        return False
    if query:
        needle = query.lower()
        haystack = f"{run.id} {run.name} {run.description} {run.config.model} {run.config.dataset}".lower()
        if needle not in haystack:
            return False
    return True


# ---------------------------------------------------------------------------
# Header / controls
# ---------------------------------------------------------------------------


def render_topbar(state: TrainStoreState, width: int = 120) -> Text:
    text = Text()
    text.append(" QWAN STUDIO ", style="bold bright_cyan")
    text.append("\u2502 ", style="grey42")
    text.append("TRAINING DASHBOARD", style="bold white")
    text.append("   ")
    if state.bridge_connected and not state.demo_mode:
        text.append("[LIVE TRAINER]", style="bold bright_green")
    elif state.demo_mode:
        text.append("[DEMO DATA]", style="bold yellow")
    else:
        text.append("[LIVE TRAINER]", style="bold bright_green")
    text.append(f"   runs:{len(state.runs)}", style="grey62")
    if state.selected_run_id:
        selected = state.run_by_id(state.selected_run_id)
        if selected is not None:
            text.append(f"   selected:{truncate(selected.id, max(10, width // 3))}", style="grey62")
    if state.notice:
        text.append("\n ")
        text.append("\u25cf ", style="yellow" if state.demo_mode else "bright_green")
        text.append(truncate(state.notice, max(20, width - 3)), style="grey70")
    return text


def render_progress_line(run: TrainRunState, width: int = 60, unicode: bool = True) -> Text:
    summary = run.summary
    text = Text()
    text.append(f"epoch {summary.epoch}/{max(1, summary.total_epochs)} ", style="grey70")
    text.append("\u00b7 ", style="grey42")
    text.append(f"step {fmt_int(summary.current_step)}/{fmt_int(summary.total_steps or run.config.total_steps)} ", style="white")
    text.append("\u00b7 ", style="grey42")
    text.append(fmt_percent(summary.progress, 1), style="bold " + status_style(run.status))
    bar_w = max(8, min(30, width - 46))
    text.append("  ")
    text.append_text(progress_bar_text(summary.progress / 100.0, bar_w, color=status_style(run.status), unicode=unicode))
    if summary.eta_ms is not None:
        text.append(f"  eta {fmt_duration(summary.eta_ms)}", style="grey62")
    elif summary.elapsed_ms:
        text.append(f"  elapsed {fmt_duration(summary.elapsed_ms)}", style="grey62")
    return text


def render_controls(run: TrainRunState | None, width: int = 120, unicode: bool = True) -> Text:
    text = Text()
    if run is None:
        text.append("No run selected", style="bold white")
        text.append("\nSelect a run or press N to create a deterministic demo run.", style="grey62")
        return text
    text.append(status_glyph(run.status) + " ", style="bold " + status_style(run.status))
    text.append(run.name, style="bold white")
    text.append("  ")
    text.append(STATUS_LABELS.get(run.status, run.status), style="bold " + status_style(run.status))
    text.append("  ")
    if run.is_demo:
        text.append("DEMO DATA", style="bold yellow")
    else:
        text.append("TRAINER", style="bold bright_green")
    if run.error:
        text.append("  ")
        text.append("ERROR", style="bold bright_red")
    text.append("\n ")
    text.append(truncate(run.description, max(20, width - 2)), style="grey62")
    text.append("\n ")
    text.append_text(render_progress_line(run, width=width, unicode=unicode))

    cfg = run.config
    facts = [
        ("model", cfg.model),
        ("dataset", cfg.dataset),
        ("optimizer", cfg.optimizer),
        ("lr", fmt_lr(cfg.learning_rate)),
        ("batch", f"{cfg.batch_size}x{cfg.seq_len}"),
        ("precision", cfg.precision),
        ("warmup", fmt_int(cfg.warmup_steps)),
        ("grad clip", fmt_number(cfg.grad_clip, 2)),
        ("seed", str(cfg.seed)),
    ]
    if cfg.lora_rank:
        facts.append(("lora", f"r{cfg.lora_rank}/a{cfg.lora_alpha}"))
    text.append("\n ")
    line_len = 1
    for key, value in facts:
        chip = f"{key}={value}"
        if line_len + len(chip) + 2 > width:
            text.append("\n ")
            line_len = 1
        text.append(f"{key}", style="grey54")
        text.append("=", style="grey42")
        text.append(f"{value}", style="bright_white")
        text.append("  ")
        line_len += len(chip) + 2
    if run.error:
        text.append("\n ")
        text.append("! ", style="bold bright_red")
        text.append(truncate(run.error, max(20, width - 3)), style="bright_red")
    return text


# ---------------------------------------------------------------------------
# Metric cards
# ---------------------------------------------------------------------------


def _kpi_cards(run: TrainRunState, card_width: int) -> list[tuple[str, str, str, str]]:
    s = run.summary
    cfg = run.config
    diverged = bool(run.error) or (s.loss is None and s.current_step > 0 and run.status in ("failed", "running"))
    loss_text = fmt_number(s.loss, 4) if s.loss is not None else ("NaN" if run.status == "failed" else DASH)
    grad_bad = s.grad_norm is not None and s.grad_norm > max(50.0, cfg.grad_clip * 20.0)
    loss_style = "bright_red" if diverged else "bold bright_cyan"
    grad_style = "bright_red" if grad_bad or run.status == "failed" else "bold magenta"
    best_text = fmt_number(s.best_loss, 4) if s.best_loss is not None else DASH
    best_sub = f"step {fmt_int(s.best_step)}" if s.best_step is not None else "no eval yet"
    return [
        ("STEP", f"{fmt_int(s.current_step)}/{fmt_int(s.total_steps or cfg.total_steps)}", f"epoch {s.epoch}/{max(1, s.total_epochs)}", "bold white"),
        ("PROGRESS", fmt_percent(s.progress, 1), progress_bar(s.progress / 100.0, max(4, min(12, card_width - 2))), "bold bright_cyan"),
        ("LOSS", loss_text, f"best {best_text}", loss_style),
        ("LEARNING RATE", fmt_lr(s.learning_rate), f"min {fmt_lr(cfg.min_learning_rate)}", "bold bright_blue"),
        ("GRAD NORM", fmt_number(s.grad_norm, 3), f"clip {fmt_number(cfg.grad_clip, 2)}", grad_style),
        ("TOKENS/S", fmt_int(s.tokens_per_sec), f"elapsed {fmt_duration(s.elapsed_ms)}", "bold bright_magenta"),
        ("ETA", fmt_duration(s.eta_ms), f"seen {fmt_int(s.tokens_seen)}", "bold white"),
        ("VAL LOSS", best_text, best_sub, "bold yellow"),
    ]


def render_metric_cards(run: TrainRunState | None, width: int = 100, unicode: bool = True) -> Text:
    text = Text()
    if run is None:
        return Text("No run selected", style="grey62")
    per_row = 4 if width >= 104 else 3 if width >= 78 else 2
    gap = 2
    card_width = max(16, (width - gap * (per_row - 1)) // per_row)
    cards = _kpi_cards(run, card_width)
    for row_start in range(0, len(cards), per_row):
        row = cards[row_start : row_start + per_row]
        for line_idx in range(3):
            line = Text()
            for idx, card in enumerate(row):
                label, value, sub, value_style = card
                if idx:
                    line.append("  ", style="grey30")
                if line_idx == 0:
                    line.append(fit(label, card_width), style="grey54")
                elif line_idx == 1:
                    line.append(fit(truncate(value, card_width), card_width), style=value_style)
                else:
                    line.append(fit(truncate(sub, card_width), card_width), style="grey62")
            text.append_text(line)
            if not (row_start + per_row >= len(cards) and line_idx == 2):
                text.append("\n")
    return text


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------


def _series_points(run: TrainRunState, kind: str, split: str | None = None) -> tuple[list[tuple[float, float]], str, str]:
    series = run.series_for(kind, split)
    if series is None:
        label = METRIC_LABELS.get(kind, kind)
        return [], label, "bright_cyan"
    points = [(float(p.step), float(p.value)) for p in series.points]
    return points, series.label, series.color or "bright_cyan"


def render_charts(
    run: TrainRunState | None,
    width: int = 84,
    height: int = 10,
    *,
    scale: str = "linear",
    unicode: bool = True,
) -> Text:
    text = Text()
    if run is None:
        return Text("No run selected", style="grey62")
    loss_train, _, train_color = _series_points(run, "loss", "train")
    loss_val, _, val_color = _series_points(run, "loss", "val")
    lr_points, _, lr_color = _series_points(run, "lr")
    grad_points, _, grad_color = _series_points(run, "grad_norm")

    loss_series = [
        s
        for s in (
            ChartSeries("train loss", loss_train, train_color) if loss_train else None,
            ChartSeries("val loss", loss_val, val_color) if loss_val else None,
        )
        if s is not None
    ]

    def latest(points: list[tuple[float, float]]) -> str:
        finite = [v for _, v in points if math.isfinite(v)]
        return fmt_number(finite[-1], 4) if finite else DASH

    sections: list[tuple[str, str, list[ChartSeries], int, str]] = [
        (
            "LOSS",
            f"train {latest(loss_train)}  val {latest(loss_val)}",
            loss_series,
            max(5, height),
            train_color,
        ),
        (
            "LEARNING RATE",
            f"current {fmt_lr(run.summary.learning_rate)}",
            [ChartSeries("lr", lr_points, lr_color)] if lr_points else [],
            max(4, height // 2 + 1),
            lr_color,
        ),
        (
            "GRAD NORM",
            f"current {fmt_number(run.summary.grad_norm, 3)}",
            [ChartSeries("grad norm", grad_points, grad_color)] if grad_points else [],
            max(4, height // 2 + 1),
            grad_color,
        ),
    ]

    first = True
    for title, subtitle, chart_series, chart_h, spark_color in sections:
        if not first:
            text.append("\n")
        first = False
        text.append(title, style="bold white")
        text.append("  " + subtitle, style="grey62")
        values = [v for _, v in chart_series[0].points] if chart_series else []
        spark_vals = [v for v in values if isinstance(v, float)][-36:]
        if spark_vals:
            text.append("  ")
            text.append(
                sparkline(spark_vals, width=min(36, max(8, width // 3)), unicode=unicode),
                style=spark_color,
            )
        text.append("\n")
        lines = block_plot(
            chart_series,
            width=max(24, width - 1),
            height=max(4, chart_h),
            scale=scale,
            unicode=unicode,
            legend=len(chart_series) > 1,
            empty_message="No data yet",
        )
        for i, line in enumerate(lines):
            text.append_text(line)
            if i < len(lines) - 1:
                text.append("\n")
    return text


# ---------------------------------------------------------------------------
# Run list
# ---------------------------------------------------------------------------


def render_run_list(
    state: TrainStoreState,
    *,
    query: str = "",
    status_filter: str = "all",
    width: int = 54,
    unicode: bool = True,
    spark_width: int = 16,
) -> tuple[Text, dict[int, str]]:
    text = Text()
    line_map: dict[int, str] = {}
    run_line_positions: list[int] = []
    visible = [run for run in state.runs if matches_run(run, query, status_filter)]
    if not visible:
        if not state.runs:
            text.append("No runs yet.\n", style="grey62")
            text.append("Press N to create a deterministic demo run.", style="grey54")
        else:
            text.append("No runs match the current filter.\n", style="grey62")
            text.append(f"status={status_filter} query={query or '*'}", style="grey54")
        return text, line_map
    for index, run in enumerate(visible):
        selected = run.id == state.selected_run_id
        if run_line_positions:
            text.append("\n")
        run_line_positions.append(text.plain.count("\n"))
        marker = "\u25b8 " if selected else "  "
        glyph = status_glyph(run.status)
        style = status_style(run.status)
        name_width = max(10, width - 26)
        text.append(marker, style="bold bright_cyan" if selected else "grey42")
        text.append(glyph + " ", style="bold " + style)
        text.append(
            fit(truncate(run.name, name_width), name_width),
            style=("bold reverse " if selected else "white"),
        )
        text.append(" " + fit(STATUS_LABELS.get(run.status, run.status), 9), style=style)
        text.append("\n  ")
        summary = run.summary
        bar_w = max(6, min(12, width - 34))
        text.append_text(progress_bar_text(summary.progress / 100.0, bar_w, color=style, unicode=unicode))
        text.append(
            f" {fmt_percent(summary.progress, 0):>4} step {fmt_int(summary.current_step)}/{fmt_int(summary.total_steps or run.config.total_steps)}",
            style="grey70",
        )
        spark_vals = run.sparkline or (
            [p.value for p in run.series_for("loss", "train").points] if run.series_for("loss", "train") else []
        )
        spark_w = max(6, min(spark_width, width - 36))
        if spark_vals:
            text.append(" ")
            text.append(sparkline(spark_vals[-spark_w:], width=spark_w, unicode=unicode), style="bright_cyan")
        text.append("\n  ")
        text.append(f"loss {fmt_number(summary.loss, 4)}", style="grey70")
        text.append("  ")
        text.append(f"lr {fmt_lr(summary.learning_rate)}", style="grey62")
        text.append("  ")
        text.append(f"val {fmt_number(summary.best_loss, 4)}" if summary.best_loss is not None else "val \u2014", style="grey62")
        if run.error:
            text.append(" ")
            text.append("DIVERGED", style="bold bright_red")
        elif run.is_demo:
            text.append("  demo", style="yellow")
    for pos, run in zip(run_line_positions, visible):
        line_map[pos] = run.id
    # Fill the map for the 3 content lines of each run so clicks anywhere on
    # the row select the run.
    for line_no in range(text.plain.count("\n") + 1):
        if line_no in line_map:
            continue
        for pos in sorted(run_line_positions, reverse=True):
            if line_no >= pos:
                run_id = line_map[pos]
                line_map[line_no] = run_id
                break
    return text, line_map


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------


def render_checkpoint_panel(
    run: TrainRunState | None,
    width: int = 60,
    unicode: bool = True,
) -> tuple[Text, dict[int, str]]:
    text = Text()
    line_map: dict[int, str] = {}
    if run is None:
        return Text("No run selected", style="grey62"), line_map
    text.append("Checkpoints", style="bold white")
    text.append(f"  {len(run.checkpoints)} saved", style="grey62")
    if not run.checkpoints:
        text.append("\nNo checkpoints yet for this run.", style="grey62")
        return text, line_map
    text.append("\nkeys: [up/down] select  [space] compare  [l] load", style="grey54")
    for cp in run.checkpoints:
        text.append("\n")
        line_no = text.plain.count("\n")
        line_map[line_no] = cp.id
        selected = cp.id == run.selected_checkpoint_id
        compared = cp.id in run.compare_checkpoint_ids
        marker = "\u25b8 " if selected else "  "
        text.append(marker, style="bold bright_cyan" if selected else "grey42")
        text.append("[x] " if compared else "[ ] ", style="bright_magenta" if compared else "grey42")
        kind_style = KIND_STYLES.get(cp.kind, "grey62")
        text.append(fit(cp.kind.upper(), 5), style=kind_style)
        text.append(f" step {fmt_int(cp.step):>8}  ", style=("bold white" if selected else "white"))
        text.append(f"tr {fmt_number(cp.train_loss, 4):>8}", style="grey70")
        text.append(" ")
        text.append(f"val {fmt_number(cp.val_loss, 4):>8}", style="grey70")
        text.append(f"  {fmt_bytes(cp.size_bytes):>9}", style="grey62")
    selected_cp = run.selected_checkpoint()
    if selected_cp is not None:
        text.append("\n")
        text.append("Selected: ", style="bold white")
        text.append(selected_cp.id, style="bright_cyan")
        text.append(f"  [{selected_cp.kind} @ step {selected_cp.step}]", style="grey62")
        text.append("\n  ")
        text.append(f"path {truncate(selected_cp.path or DASH, max(16, width - 8))}", style="grey70")
        text.append("\n  ")
        text.append(
            f"epoch {selected_cp.epoch}  lr {fmt_lr(selected_cp.learning_rate)}  tokens {fmt_int(selected_cp.tokens_seen)}  saved {fmt_clock(selected_cp.created_at)}",
            style="grey62",
        )
        if selected_cp.tags:
            text.append("\n  tags: " + ", ".join(selected_cp.tags), style="yellow")
    if run.compare_checkpoint_ids:
        text.append("\n")
        text.append_text(render_compare(run, width=width, unicode=unicode))
    return text, line_map


def render_compare(run: TrainRunState, ids: Sequence[str] | None = None, width: int = 80, unicode: bool = True) -> Text:
    text = Text()
    compare_ids = list(ids) if ids is not None else list(run.compare_checkpoint_ids)
    checkpoints = [cp for cp in (run.checkpoint_by_id(cid) for cid in compare_ids) if cp is not None]
    if not checkpoints:
        return Text("No checkpoints marked for comparison.", style="grey62")
    text.append("Checkpoint compare", style="bold white")
    text.append(f"  ({len(checkpoints)} selected)", style="grey62")
    headers = ["checkpoint", "step", "epoch", "train", "val", "size"]
    rows: list[list[str]] = []
    for cp in checkpoints:
        rows.append(
            [
                cp.id,
                fmt_int(cp.step),
                f"{cp.epoch}",
                fmt_number(cp.train_loss, 4),
                fmt_number(cp.val_loss, 4),
                fmt_bytes(cp.size_bytes),
            ]
        )
    widths = [min(max(len(headers[i]), *(len(r[i]) for r in rows)), 28) for i in range(len(headers))]
    text.append("\n  ")
    for i, header in enumerate(headers):
        align = "<" if i == 0 else ">"
        text.append(f"{header:{align}{widths[i] + (2 if i else 0)}}", style="bold grey54")
    for row in rows:
        text.append("\n  ")
        for i, cell in enumerate(row):
            align = "<" if i == 0 else ">"
            text.append(f"{cell:{align}{widths[i] + (2 if i else 0)}}", style="grey85" if i == 0 else "white")
    if len(checkpoints) >= 2:
        baseline = checkpoints[0]
        text.append("\n  deltas vs " + baseline.id + ":", style="grey62")
        for cp in checkpoints[1:]:
            delta = checkpoint_delta(baseline, cp)
            val_delta = delta["val_loss_delta"]
            val_style = "bright_green" if val_delta is not None and val_delta < 0 else ("bright_red" if val_delta is not None and val_delta > 0 else "grey62")
            text.append("\n   " + truncate(cp.id, max(12, width - 62)), style="grey85")
            text.append("  ")
            text.append(f"step {fmt_signed(delta['step_delta'], 0)}", style="grey70")
            text.append("  ")
            text.append(f"train {fmt_signed(delta['train_loss_delta'], 4)}", style="grey70")
            text.append("  ")
            text.append(f"val {fmt_signed(val_delta, 4)}", style=val_style)
            text.append("  ")
            text.append(f"size {fmt_signed(delta['size_bytes_delta'], 0)} B", style="grey62")
    elif len(checkpoints) == 1:
        text.append("\n  mark a second checkpoint with [space] to see deltas.", style="grey54")
    return text


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------


def render_log_line(entry: LogEntry, width: int = 100, show_source: bool = True) -> Text:
    style = LEVEL_STYLES.get(entry.level, "white")
    text = Text()
    text.append(fmt_short_clock(entry.timestamp), style="grey54")
    text.append(" ")
    text.append(LEVEL_LABELS.get(entry.level, entry.level.upper().ljust(5)), style=style)
    if entry.step is not None:
        text.append(f" step={entry.step}", style="grey54")
    if show_source and entry.source:
        text.append(f" [{entry.source}]", style="grey42")
    text.append("  ")
    remaining = max(10, width - 30)
    message = entry.message
    if len(message) > remaining:
        message = truncate(message, remaining)
    text.append(message, style="white" if entry.level in ("info", "debug") else style)
    return text


def render_logs(
    entries: Sequence[LogEntry],
    *,
    width: int = 100,
    level: str = "debug",
    query: str = "",
    tail: int = 200,
    show_source: bool = True,
) -> Text:
    filt = LogFilter(min_level=level, query=query)
    filtered = filt.apply(entries, tail=tail)
    error = filt.validate()
    text = Text()
    if error:
        return Text(error, style="bright_red")
    if not filtered:
        return Text("No log lines match the current filter." if entries else "No logs yet.", style="grey62")
    for i, entry in enumerate(filtered):
        if i:
            text.append("\n")
        text.append_text(render_log_line(entry, width=width, show_source=show_source))
    return text


def render_footer(state: TrainStoreState, *, width: int = 120) -> Text:
    text = Text()
    hints = "G start  P pause  R resume  S stop  E export  N new demo  Tab focus  [ ] resize panes  Ctrl+R refresh  Q quit"
    text.append(" " + truncate(hints, max(20, width - 1)), style="grey54")
    return text


# ---------------------------------------------------------------------------
# Full plain-text dashboard (non-TUI fallback / snapshot preview)
# ---------------------------------------------------------------------------


def render_text_dashboard(
    store_or_state: Any,
    *,
    width: int = 120,
    chart_height: int = 10,
    scale: str = "linear",
    unicode: bool = True,
    include_charts: bool = True,
    include_logs: bool = True,
    log_tail: int = 20,
    run_query: str = "",
    run_status_filter: str = "all",
) -> Text:
    state = store_or_state
    if not isinstance(state, TrainStoreState):
        getter = getattr(state, "get_state", None)
        state = getter() if callable(getter) else getattr(state, "state", state)
    width = max(48, int(width))
    out = Text()
    out.append_text(render_topbar(state, width=width))
    out.append("\n\n")
    run = state.run_by_id(state.selected_run_id)
    out.append_text(render_controls(run, width=width, unicode=unicode))
    if run is not None:
        out.append("\n\n")
        out.append_text(render_metric_cards(run, width=width, unicode=unicode))
        if include_charts:
            out.append("\n\n")
            out.append_text(render_charts(run, width=width, height=chart_height, scale=scale, unicode=unicode))
    out.append("\n\n")
    out.append("RUNS", style="bold white")
    out.append("\n")
    runs_text, _ = render_run_list(
        state,
        query=run_query,
        status_filter=run_status_filter,
        width=width,
        unicode=unicode,
    )
    out.append_text(runs_text)
    if run is not None:
        out.append("\n\n")
        ckpt_text, _ = render_checkpoint_panel(run, width=width, unicode=unicode)
        out.append_text(ckpt_text)
        if include_logs:
            out.append("\n\n")
            out.append("LOG TAIL", style="bold white")
            out.append("  ")
            out.append(f"{len(run.logs)} lines", style="grey62")
            out.append("\n")
            out.append_text(render_logs(run.logs, width=width, tail=log_tail))
    out.append("\n\n")
    out.append_text(render_footer(state, width=width))
    return out


def render_text_dashboard_plain(store_or_state: Any, **kwargs: Any) -> str:
    """Capture the plain-text dashboard as a string (no ANSI styling)."""
    from rich.console import Console

    width = int(kwargs.get("width", 120))
    console = Console(width=width, force_terminal=False, color_system=None, record=True)
    console.print(render_text_dashboard(store_or_state, **kwargs))
    return console.export_text().rstrip() + "\n"
