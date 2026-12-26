"""Textual widgets for the QWAN training dashboard.

Every widget reads from a shared :class:`~.store.TrainStore` and renders via
Rich primitives, so the display stays fast, themeable, and responsive without
depending on optional Textual widget packages.
"""

from __future__ import annotations

from typing import Callable, List, Optional, Sequence, Tuple

from rich import box
from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from textual.binding import Binding
from textual.widget import Widget

from .charts import render_chart_lines, render_sparkline_text
from .models import (
    CheckpointInfo,
    LayerMetric,
    LogEntry,
    LogLevel,
    RunStatus,
    fmt_bytes,
    fmt_clock,
    fmt_duration,
    fmt_float,
    fmt_int,
    fmt_lr,
    fmt_percent,
    fmt_sci,
    fmt_step,
    fmt_timestamp,
    truncate,
)
from .store import TrainStore
from .theme import DEFAULT_THEME, Theme


STATUS_COLORS = {
    RunStatus.IDLE: "status_idle",
    RunStatus.RUNNING: "status_running",
    RunStatus.PAUSED: "status_paused",
    RunStatus.STOPPING: "status_paused",
    RunStatus.STOPPED: "status_stopped",
    RunStatus.COMPLETED: "status_completed",
    RunStatus.FAILED: "status_failed",
}

STATUS_GLYPHS = {
    RunStatus.IDLE: "○",
    RunStatus.RUNNING: "●",
    RunStatus.PAUSED: "Ⅱ",
    RunStatus.STOPPING: "…",
    RunStatus.STOPPED: "■",
    RunStatus.COMPLETED: "✔",
    RunStatus.FAILED: "✖",
}


class DashboardWidget(Widget):
    """Base widget with store/theme access and panel helpers."""

    can_focus = False

    def __init__(self, store: TrainStore, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.store = store

    @property
    def theme(self) -> Theme:
        app = self.app
        theme = getattr(app, "qwan_theme", None)
        return theme if isinstance(theme, Theme) else DEFAULT_THEME

    def refresh_dashboard(self) -> None:
        self.refresh()

    def _inner_size(self, fallback_width: int = 60, fallback_height: int = 10) -> Tuple[int, int]:
        try:
            width = int(self.size.width)
            height = int(self.size.height)
        except Exception:
            width, height = 0, 0
        if width <= 0:
            width = fallback_width
        if height <= 0:
            height = fallback_height
        inner_w = max(8, width - 4)
        inner_h = max(1, height - 2)
        return inner_w, inner_h

    def _panel(
        self,
        body: RenderableType,
        title: str,
        *,
        border_token: str = "border",
        background_token: str = "panel",
        title_style: Optional[str] = None,
    ) -> Panel:
        theme = self.theme
        title_text = Text(title, style=title_style or f"bold {theme.text}")
        return Panel(
            body,
            title=title_text,
            title_align="left",
            border_style=theme.color(border_token, theme.border),
            style=f"on {theme.color(background_token, theme.panel)}",
            padding=(0, 1),
        )


class HeaderWidget(DashboardWidget):
    """Top brand/run banner with status, demo badge and run summary."""

    can_focus = False

    def refresh_dashboard(self) -> None:
        self.refresh()

    def render(self) -> RenderableType:
        theme = self.theme
        run = self.store.run
        config = run.config
        width, height = self._inner_size(80, 3)
        status = run.status
        status_color = theme.color(STATUS_COLORS.get(status, "status_idle"), theme.muted)
        status_icon = STATUS_GLYPHS.get(status, "●")

        line = Text(no_wrap=True, overflow="ellipsis")
        line.append("▣ QWAN TRAIN", style=f"bold {theme.accent}")
        line.append("  ")
        line.append(truncate(config.run_name, 28 if width >= 70 else 18), style=f"bold {theme.text}")
        line.append("  ")
        line.append(f"{status_icon} {status.value.upper()}", style=f"bold {status_color}")
        line.append("  ")
        if self.store.is_demo:
            line.append(" DEMO DATA ", style=f"bold {theme.inverse_text} on {theme.warning}")
        else:
            line.append(" LIVE ", style=f"bold {theme.inverse_text} on {theme.success}")
        if width >= 64:
            line.append("  ")
            line.append(f"step {fmt_step(run.step, run.total_steps)}", style=theme.muted)
            line.append("  ")
            line.append(f"epoch {run.epoch}/{run.total_epochs}", style=theme.muted)
            line.append("  ")
            line.append(f"loss {fmt_float(run.loss, 4)}", style=theme.text)

        if height >= 2:
            second = Text(no_wrap=True, overflow="ellipsis")
            meta = (
                f"model {config.model_name}  ·  {config.optimizer}  ·  "
                f"{config.device}/{config.precision}  ·  batch {config.batch_size} × seq {config.seq_len}"
            )
            second.append(truncate(meta, max(10, width - 28)), style=theme.muted)
            if width >= 58:
                second.append(
                    f"  ·  elapsed {fmt_duration(run.elapsed)}  ·  ETA {fmt_duration(run.eta)}",
                    style=theme.muted,
                )
            if width >= 92:
                second.append(f"  ·  theme {theme.name}", style=theme.dim)
            body: RenderableType = Group(line, second)
        else:
            body = line
        return self._panel(body, "QWAN training dashboard", border_token="accent", background_token="header_bg")


class StatusWidget(DashboardWidget):
    """Run status/code/config facts panel."""

    can_focus = False

    def render(self) -> RenderableType:
        theme = self.theme
        run = self.store.run
        config = run.config
        width, height = self._inner_size(34, 8)
        status = run.status
        status_color = theme.color(STATUS_COLORS.get(status, "status_idle"), theme.muted)
        icon = STATUS_GLYPHS.get(status, "●")

        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(style=theme.dim, no_wrap=True, width=11)
        table.add_column(style=theme.text, overflow="ellipsis", no_wrap=True)

        def row(label: str, value: str, style: Optional[str] = None) -> None:
            cell = Text(value, style=style or theme.text, no_wrap=True, overflow="ellipsis")
            table.add_row(Text(label, style=theme.dim), cell)

        row("Status", f"{icon} {status.value.upper()}", f"bold {status_color}")
        row("Step", fmt_step(run.step, run.total_steps))
        row("Epoch", f"{run.epoch}/{run.total_epochs}")
        row("Loss", fmt_float(run.loss, 4) + (f"  (best {fmt_float(run.best_loss, 4)})" if run.best_loss is not None else ""))
        if run.val_loss is not None:
            row("Val loss", fmt_float(run.val_loss, 4), theme.accent_alt)
        row("Learning rate", fmt_lr(run.lr), theme.chart_lr)
        row("Grad norm", fmt_float(run.grad_norm, 3), theme.chart_grad)
        row("Optimizer", f"{config.optimizer}  wd={config.weight_decay:g}  clip={config.grad_clip:g}")
        row("Device", f"{config.device} / {config.precision}")
        row("Model", config.model_name)
        row("Dataset", config.dataset)
        row("Tokens seen", fmt_int(run.tokens_seen))
        if width >= 40:
            row("Seed", str(config.seed))
            if run.last_checkpoint_id:
                row("Last ckpt", run.last_checkpoint_id)
        if run.error:
            error_text = Text(f"Error: {run.error}", style=f"bold {theme.danger}", no_wrap=True, overflow="ellipsis")
            table.add_row(Text("Error", style=theme.danger), error_text)
        body: RenderableType = table
        return self._panel(body, "Run status")


class ChartWidget(DashboardWidget):
    """Live multi-series chart backed by the pluggable SeriesStore."""

    can_focus = False

    def __init__(
        self,
        store: TrainStore,
        keys: Sequence[str],
        title: str,
        *,
        id: Optional[str] = None,
        log_scale: Optional[bool] = None,
        show_legend: bool = True,
    ) -> None:
        super().__init__(store, id=id)
        self.keys = tuple(keys)
        self.title = title
        self.log_scale_override = log_scale
        self.show_legend = show_legend

    @property
    def effective_log_scale(self) -> bool:
        if self.log_scale_override is not None:
            return bool(self.log_scale_override)
        return any(self.store.series.spec(key).log_scale for key in self.keys)

    def toggle_log_scale(self) -> None:
        self.log_scale_override = not self.effective_log_scale

    def render(self) -> RenderableType:
        width, height = self._inner_size(36, 9)
        specs = []
        for key in self.keys:
            spec = self.store.series.spec(key)
            points = self.store.series.points(key)
            specs.append((spec, points))
        log_scale = self.effective_log_scale
        lines = render_chart_lines(
            specs,
            width,
            height,
            self.theme,
            log_scale=log_scale,
            show_legend=self.show_legend,
        )
        title = self.title + ("  · LOG" if log_scale else "")
        return self._panel(Group(*lines), title, border_token="border")


class ProgressWidget(DashboardWidget):
    """Step/epoch progress bar with percentage, elapsed and ETA."""

    can_focus = False

    def render(self) -> RenderableType:
        theme = self.theme
        run = self.store.run
        width, height = self._inner_size(70, 2)

        top = Text(no_wrap=True, overflow="ellipsis")
        top.append("Step ", style=theme.dim)
        top.append(fmt_step(run.step, run.total_steps), style=f"bold {theme.text}")
        top.append("   ", style=theme.dim)
        top.append(fmt_percent(run.progress), style=f"bold {theme.accent}")
        top.append("   ", style=theme.dim)
        top.append(f"Epoch {run.epoch}/{run.total_epochs} ", style=theme.dim)
        top.append(f"({fmt_percent(run.epoch_progress, 0)})", style=theme.muted)
        top.append("   ETA ", style=theme.dim)
        top.append(fmt_duration(run.eta), style=f"bold {theme.text}")
        top.append("   Elapsed ", style=theme.dim)
        top.append(fmt_duration(run.elapsed), style=theme.muted)

        bar_width = max(10, min(width, 120))
        filled = int(round(run.progress * bar_width))
        bar = Text(no_wrap=True, overflow="crop")
        bar.append("█" * filled, style=f"bold {theme.bar_fill}")
        if run.status == RunStatus.PAUSED:
            bar.append("║", style=f"bold {theme.warning}")
        bar.append("░" * max(0, bar_width - filled), style=theme.bar_empty)
        bar.append(f"  {run.status.value}", style=theme.muted)

        epoch_line = Text(no_wrap=True, overflow="ellipsis")
        epoch_line.append("epoch progress ", style=theme.dim)
        epoch_width = max(8, min(30, width // 3))
        ep_filled = int(round(run.epoch_progress * epoch_width))
        epoch_line.append("━" * ep_filled, style=theme.accent_alt)
        epoch_line.append("─" * max(0, epoch_width - ep_filled), style=theme.bar_empty)
        epoch_line.append(
            f"  {run.step}/{run.steps_per_epoch} steps this epoch"
            if run.total_epochs > 1
            else f"  {fmt_int(run.steps_per_epoch)} steps/epoch",
            style=theme.dim,
        )

        lines: List[RenderableType] = [top, bar]
        if height >= 3:
            lines.append(epoch_line)
        return self._panel(Group(*lines), "Progress")


class ThroughputWidget(DashboardWidget):
    """Throughput and token accounting panel with mini sparkline."""

    can_focus = False

    def render(self) -> RenderableType:
        theme = self.theme
        run = self.store.run
        stats = run.throughput
        width, height = self._inner_size(34, 7)

        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(style=theme.dim, no_wrap=True, width=13)
        table.add_column(style=theme.text, no_wrap=True, overflow="ellipsis")

        def row(label: str, value: str, style: Optional[str] = None) -> None:
            table.add_row(Text(label, style=theme.dim), Text(value, style=style or theme.text))

        row("Tokens/sec", f"{fmt_int(stats.tokens_per_sec)} tok/s", f"bold {theme.accent}")
        row("Samples/sec", f"{fmt_float(stats.samples_per_sec, 2)} /s", theme.accent_alt)
        row("Peak tok/s", fmt_int(stats.peak_tokens_per_sec), theme.muted)
        row("Tokens seen", fmt_int(max(stats.total_tokens, run.tokens_seen)))
        row("Batches", fmt_int(stats.batches))
        row("Micro-batch", f"{stats.batch_size} × {stats.seq_len} seq", theme.muted)

        body_parts: List[RenderableType] = [table]
        if height >= 6:
            values = [point.value for point in self.store.series.points("tokens_per_sec")[-max(8, width - 2) :]]
            spark_width = max(8, width - 16)
            spark_line = Text(no_wrap=True, overflow="crop")
            spark_line.append("tok/s trend     ", style=theme.dim)
            spark_line.append_text(render_sparkline_text(values, spark_width, theme, "accent"))
            body_parts.append(spark_line)

        return self._panel(Group(*body_parts), "Throughput")


class LayerTableWidget(DashboardWidget):
    """Per-layer loss/grad-norm/weight-norm table, sortable with ``m``."""

    can_focus = True
    BINDINGS = [
        Binding("m", "cycle_sort", "Sort layers", show=False),
    ]
    SORT_KEYS = ("layer", "loss", "grad_norm", "weight_norm", "lr")

    def __init__(self, store: TrainStore, *, id: Optional[str] = None) -> None:
        super().__init__(store, id=id)
        self.sort_key = "layer"
        self.sort_reverse = False

    def action_cycle_sort(self) -> None:
        self.cycle_sort()

    def cycle_sort(self) -> None:
        try:
            index = self.SORT_KEYS.index(self.sort_key)
        except ValueError:
            index = 0
        self.sort_key = self.SORT_KEYS[(index + 1) % len(self.SORT_KEYS)]
        self.sort_reverse = self.sort_key in ("loss", "grad_norm", "weight_norm")
        self.refresh()

    def _sorted_layers(self) -> List[LayerMetric]:
        layers = list(self.store.layers.values())
        key = self.sort_key
        if key == "layer":
            layers.sort(key=lambda m: m.layer, reverse=self.sort_reverse)
        elif key == "lr":
            layers.sort(key=lambda m: m.lr, reverse=self.sort_reverse)
        else:
            layers.sort(key=lambda m: getattr(m, key, 0.0), reverse=self.sort_reverse)
        return layers

    def render(self) -> RenderableType:
        theme = self.theme
        width, height = self._inner_size(60, 10)
        layers = self._sorted_layers()
        title = f"Per-layer metrics ({len(layers)}) · sort {self.sort_key}{'↓' if self.sort_reverse else '↑'} · m"

        if not layers:
            return self._panel(Text("No per-layer metrics yet — waiting for the first step…", style=theme.dim), title)

        table = Table(
            show_header=True,
            header_style=f"bold {theme.accent}",
            box=box.SIMPLE_HEAD,
            expand=True,
            padding=(0, 1),
            pad_edge=False,
        )
        table.add_column("Layer", no_wrap=True, overflow="ellipsis", ratio=2)
        table.add_column("Loss", justify="right", no_wrap=True)
        table.add_column("Grad norm", justify="right", no_wrap=True)
        show_weight = width >= 46
        show_lr = width >= 58
        show_step = width >= 66
        if show_weight:
            table.add_column("Weight norm", justify="right", no_wrap=True)
        if show_lr:
            table.add_column("LR", justify="right", no_wrap=True)
        if show_step:
            table.add_column("Step", justify="right", no_wrap=True)

        max_rows = max(1, height - 2)
        for metric in layers[:max_rows]:
            grad_value = metric.grad_norm
            if grad_value >= 5.0:
                grad_style = f"bold {theme.danger}"
            elif grad_value >= 2.5:
                grad_style = theme.warning
            else:
                grad_style = theme.text
            row_cells: List[Text] = [
                Text(metric.layer, style=theme.text, no_wrap=True, overflow="ellipsis"),
                Text(fmt_float(metric.loss, 4), style=theme.chart_loss, no_wrap=True),
                Text(fmt_float(grad_value, 3), style=grad_style, no_wrap=True),
            ]
            if show_weight:
                row_cells.append(Text(fmt_float(metric.weight_norm, 3), style=theme.muted, no_wrap=True))
            if show_lr:
                row_cells.append(Text(fmt_lr(metric.lr), style=theme.chart_lr, no_wrap=True))
            if show_step:
                row_cells.append(Text(fmt_int(metric.updated_step), style=theme.dim, no_wrap=True))
            table.add_row(*row_cells)
        return self._panel(table, title)


class CheckpointWidget(DashboardWidget):
    """Checkpoint timeline/list with keyboard selection and load action."""

    can_focus = True
    BINDINGS = [
        Binding("up", "cursor_up", "Previous checkpoint", show=False),
        Binding("k", "cursor_up", "Previous checkpoint", show=False),
        Binding("down", "cursor_down", "Next checkpoint", show=False),
        Binding("j", "cursor_down", "Next checkpoint", show=False),
        Binding("home", "cursor_first", "First checkpoint", show=False),
        Binding("end", "cursor_last", "Last checkpoint", show=False),
        Binding("enter", "load_selected", "Load checkpoint", show=False),
    ]

    def __init__(
        self,
        store: TrainStore,
        *,
        on_load: Optional[Callable[[str], None]] = None,
        id: Optional[str] = None,
    ) -> None:
        super().__init__(store, id=id)
        self.on_load = on_load
        self._selected_id: Optional[str] = None
        self._user_selected = False
        self._scroll = 0
        self._last_visible = 5

    # -- selection --------------------------------------------------------
    def _checkpoints(self) -> List[CheckpointInfo]:
        return list(self.store.checkpoints)

    def selected_checkpoint(self) -> Optional[CheckpointInfo]:
        checkpoints = self._checkpoints()
        if not checkpoints:
            return None
        if self._selected_id:
            for checkpoint in checkpoints:
                if checkpoint.id == self._selected_id:
                    return checkpoint
        return checkpoints[-1]

    def _selected_index(self, checkpoints: Sequence[CheckpointInfo]) -> int:
        selected = self.selected_checkpoint()
        if selected is None:
            return 0
        for index, checkpoint in enumerate(checkpoints):
            if checkpoint.id == selected.id:
                return index
        return len(checkpoints) - 1

    def _sync_selection(self) -> None:
        checkpoints = self._checkpoints()
        if not checkpoints:
            self._selected_id = None
            self._scroll = 0
            return
        if not self._user_selected or self._selected_id is None:
            self._selected_id = checkpoints[-1].id
        elif self.store.selected_checkpoint(self._selected_id) is None:
            self._selected_id = checkpoints[-1].id
        index = self._selected_index(checkpoints)
        visible = max(1, self._last_visible)
        if index < self._scroll:
            self._scroll = index
        elif index >= self._scroll + visible:
            self._scroll = index - visible + 1
        self._scroll = max(0, min(self._scroll, max(0, len(checkpoints) - visible)))

    def refresh_dashboard(self) -> None:
        self._sync_selection()
        self.refresh()

    def _move(self, delta: int) -> None:
        checkpoints = self._checkpoints()
        if not checkpoints:
            return
        index = self._selected_index(checkpoints)
        new_index = max(0, min(len(checkpoints) - 1, index + delta))
        self._selected_id = checkpoints[new_index].id
        self._user_selected = True
        self._sync_selection()
        self.refresh()

    def action_cursor_up(self) -> None:
        self._move(-1)

    def action_cursor_down(self) -> None:
        self._move(1)

    def action_cursor_first(self) -> None:
        checkpoints = self._checkpoints()
        if not checkpoints:
            return
        self._selected_id = checkpoints[0].id
        self._user_selected = True
        self._sync_selection()
        self.refresh()

    def action_cursor_last(self) -> None:
        checkpoints = self._checkpoints()
        if not checkpoints:
            return
        self._selected_id = checkpoints[-1].id
        self._user_selected = False
        self._sync_selection()
        self.refresh()

    def action_load_selected(self) -> None:
        checkpoint = self.selected_checkpoint()
        if checkpoint is not None and self.on_load is not None:
            self.on_load(checkpoint.id)

    # -- render -----------------------------------------------------------
    def _kind_style(self, kind: str) -> str:
        theme = self.theme
        token = {
            "init": "status_idle",
            "step": "accent",
            "best": "success",
            "final": "accent_alt",
            "manual": "info",
            "epoch": "info",
        }.get(kind.lower(), "muted")
        return theme.color(token, theme.muted)

    def render(self) -> RenderableType:
        theme = self.theme
        width, height = self._inner_size(36, 7)
        checkpoints = self._checkpoints()
        visible_rows = max(1, height - 2)
        self._last_visible = visible_rows
        self._sync_selection()
        count = len(checkpoints)
        title = f"Checkpoints ({count}) · ↑↓ select · Enter load"

        if not checkpoints:
            return self._panel(Text("No checkpoints yet — they will appear here as training saves them.", style=theme.dim), title)

        start = max(0, min(self._scroll, max(0, count - visible_rows)))
        end = min(count, start + visible_rows)
        selected_index = self._selected_index(checkpoints)
        lines: List[RenderableType] = []

        for index in range(start, end):
            checkpoint = checkpoints[index]
            selected = index == selected_index
            marker = "▶ " if selected else "  "
            kind = checkpoint.kind or "step"
            kind_color = self._kind_style(kind)
            line = Text(no_wrap=True, overflow="ellipsis")
            if selected:
                line.append(marker, style=f"bold {theme.border_focus}")
            else:
                line.append(marker, style=theme.dim)
            line.append(f"{kind:<5}", style=f"bold {kind_color}")
            line.append(" ")
            line.append(f"step {fmt_int(checkpoint.step):>7}", style=theme.text if selected else theme.muted)
            line.append("  ")
            if checkpoint.loss is not None:
                line.append(f"loss {fmt_float(checkpoint.loss, 4)}", style=theme.chart_loss)
            else:
                line.append("loss —", style=theme.dim)
            if width >= 44:
                line.append("  ")
                line.append(fmt_bytes(checkpoint.size_bytes), style=theme.dim)
            if width >= 56:
                line.append("  ")
                line.append(fmt_timestamp(checkpoint.created_at), style=theme.dim)
            if selected:
                # Pad so the selection highlight spans the row.
                visible_len = len(line.plain)
                if visible_len < width:
                    line.append(" " * (width - visible_len))
                line.stylize(f"on {theme.selection_bg}")
            lines.append(line)

        if count > visible_rows:
            footer = Text(
                f"  showing {start + 1}–{end} of {count}",
                style=theme.dim,
                no_wrap=True,
                overflow="ellipsis",
            )
            if len(lines) >= visible_rows:
                lines[-1] = footer
            else:
                lines.append(footer)
        return self._panel(Group(*lines), title)


class LogView(DashboardWidget):
    """Filterable/searchable scrolling log stream."""

    can_focus = True
    BINDINGS = [
        Binding("up", "log_up", "Scroll log up", show=False),
        Binding("down", "log_down", "Scroll log down", show=False),
        Binding("pageup", "log_page_up", "Log page up", show=False),
        Binding("pagedown", "log_page_down", "Log page down", show=False),
        Binding("home", "log_home", "Log oldest", show=False),
        Binding("end", "log_end", "Log newest", show=False),
    ]

    def __init__(self, store: TrainStore, *, id: Optional[str] = None) -> None:
        super().__init__(store, id=id)
        self._query = ""
        self._min_level: Optional[LogLevel] = None
        self._follow = True
        self._scroll = 0
        self._last_visible = 10

    # -- filter / scroll API ---------------------------------------------
    @property
    def query(self) -> str:
        return self._query

    @property
    def min_level(self) -> Optional[LogLevel]:
        return self._min_level

    @property
    def follow(self) -> bool:
        return self._follow

    def set_query(self, query: str) -> None:
        self._query = str(query or "")
        if self._query:
            self._follow = True
        self.refresh()

    def set_min_level(self, level: Optional[LogLevel]) -> None:
        self._min_level = level
        self.refresh()

    def cycle_level(self) -> Optional[LogLevel]:
        order: List[Optional[LogLevel]] = [None, LogLevel.INFO, LogLevel.WARNING, LogLevel.ERROR, LogLevel.DEBUG]
        try:
            index = order.index(self._min_level)
        except ValueError:
            index = 0
        self._min_level = order[(index + 1) % len(order)]
        self._follow = True
        self.refresh()
        return self._min_level

    def toggle_follow(self) -> bool:
        self._follow = not self._follow
        if self._follow:
            self._scroll = 0
        self.refresh()
        return self._follow

    def clear_filter(self) -> None:
        self._query = ""
        self._min_level = None
        self._follow = True
        self.refresh()

    def _entries(self) -> List[LogEntry]:
        return self.store.filtered_logs(self._query, self._min_level)

    def _clamp(self, total: int, visible: int) -> int:
        max_top = max(0, total - visible)
        if self._follow:
            self._scroll = max_top
        else:
            self._scroll = max(0, min(self._scroll, max_top))
        return self._scroll

    def _scroll_by(self, delta: int) -> None:
        entries = self._entries()
        visible = max(1, self._last_visible)
        self._clamp(len(entries), visible)
        max_top = max(0, len(entries) - visible)
        self._scroll = max(0, min(max_top, self._scroll + delta))
        self._follow = self._scroll >= max_top
        self.refresh()

    def action_log_up(self) -> None:
        self._scroll_by(-1)

    def action_log_down(self) -> None:
        self._scroll_by(1)

    def action_log_page_up(self) -> None:
        self._scroll_by(-max(1, self._last_visible - 1))

    def action_log_page_down(self) -> None:
        self._scroll_by(max(1, self._last_visible - 1))

    def action_log_home(self) -> None:
        self._follow = False
        self._scroll = 0
        self.refresh()

    def action_log_end(self) -> None:
        self._follow = True
        self.refresh()

    # -- rendering --------------------------------------------------------
    def _append_highlighted(self, target: Text, message: str, base_style: str, highlight_style: str) -> None:
        query = self._query
        if not query:
            target.append(message, style=base_style)
            return
        lowered = message.lower()
        needle = query.lower()
        cursor = 0
        while cursor < len(message):
            found = lowered.find(needle, cursor)
            if found < 0:
                target.append(message[cursor:], style=base_style)
                break
            if found > cursor:
                target.append(message[cursor:found], style=base_style)
            target.append(message[found : found + len(needle)], style=highlight_style)
            cursor = found + len(needle)

    def render(self) -> RenderableType:
        theme = self.theme
        width, height = self._inner_size(80, 10)
        entries = self._entries()
        visible = max(1, height - 2)
        self._last_visible = visible
        total_logs = len(self.store.logs)
        top = self._clamp(len(entries), visible)
        end = min(len(entries), top + visible)

        level_label = self._min_level.value.upper() if self._min_level else "ALL"
        filter_bits = [f"level {level_label}"]
        if self._query:
            filter_bits.append(f"search '{truncate(self._query, 20)}'")
        filter_bits.append("follow" if self._follow else "scroll")
        title = f"Logs {len(entries)}/{total_logs} · " + " · ".join(filter_bits)

        if not entries:
            msg = (
                "No log lines match the current filter." if total_logs else "Waiting for training logs…"
            )
            return self._panel(Text(msg, style=theme.dim), title)

        level_style = {
            LogLevel.DEBUG: theme.dim,
            LogLevel.INFO: theme.info,
            LogLevel.WARNING: theme.warning,
            LogLevel.ERROR: theme.danger,
        }
        highlight = f"bold {theme.inverse_text} on {theme.warning}"
        lines: List[RenderableType] = []
        for entry in entries[top:end]:
            line = Text(no_wrap=True, overflow="ellipsis")
            line.append(fmt_clock(entry.timestamp), style=theme.dim)
            line.append(" ")
            line.append(f"{entry.level.value.upper():<7}", style=f"bold {level_style[entry.level]}")
            line.append(" ")
            source_width = 7
            line.append(f"[{truncate(entry.source, source_width):<{source_width}}] ", style=theme.accent_alt)
            base_style = theme.danger if entry.level == LogLevel.ERROR else theme.text
            if entry.level == LogLevel.DEBUG:
                base_style = theme.muted
            self._append_highlighted(line, entry.message, base_style, highlight)
            lines.append(line)

        if len(entries) > visible:
            position = f"  lines {top + 1}–{end} of {len(entries)}"
            indicator = Text(position, style=theme.dim, no_wrap=True, overflow="ellipsis")
            if len(lines) >= visible:
                lines[-1] = indicator
            else:
                lines.append(indicator)
        return self._panel(Group(*lines), title, border_token="border_focus" if self.has_focus else "border")


class FooterWidget(DashboardWidget):
    """Single-line keybinding hint / status message footer."""

    can_focus = False

    def render(self) -> RenderableType:
        theme = self.theme
        app = self.app
        try:
            width = max(10, int(self.size.width))
        except Exception:
            width = 80
        compact = bool(getattr(app, "compact", False))
        message = str(getattr(app, "footer_message", "") or "")

        line = Text(no_wrap=True, overflow="ellipsis")
        if message:
            line.append(" " + truncate(message, max(12, width - 30)), style=f"bold {theme.accent}")
            line.append("  ", style=theme.muted)
            remaining = width - len(line.plain)
            if remaining > 20:
                hint = " ^p commands · ? help · q quit"
                line.append(truncate(hint, remaining), style=theme.dim)
        elif compact:
            line.append(
                " p/r/s control · / search · l level · f follow · t theme · ^p cmds · ? help · q quit",
                style=theme.muted,
            )
        else:
            line.append(
                " p pause · r resume · s stop · c load ckpt · / search logs · l level · f follow · "
                "g log scale · t theme · ^p command palette · ? help · q quit",
                style=theme.muted,
            )
        plain_len = len(line.plain)
        if plain_len < width:
            line.append(" " * (width - plain_len))
        line.stylize(f"on {theme.header_bg}")
        return line


__all__ = [
    "DashboardWidget",
    "STATUS_COLORS",
    "STATUS_GLYPHS",
    "HeaderWidget",
    "StatusWidget",
    "ChartWidget",
    "ProgressWidget",
    "ThroughputWidget",
    "LayerTableWidget",
    "CheckpointWidget",
    "LogView",
    "FooterWidget",
]
