"""Textual widgets for the QWAN training dashboard."""

from __future__ import annotations

from typing import Any, Callable

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widget import Widget
from textual.widgets import Button, Input, RichLog, Static

from .logs import LogFilter, next_level
from .models import TrainStoreState
from .render import (
    next_status_filter,
    render_charts,
    render_checkpoint_panel,
    render_controls,
    render_log_line,
    render_metric_cards,
    render_run_list,
    render_topbar,
)
from .store import RunStore
from .util import clamp


def _widget_width(widget: Any, fallback: int = 60) -> int:
    try:
        width = int(widget.size.width)
        if width > 0:
            return width
    except Exception:
        pass
    return fallback


class TopBar(Static):
    """Title + demo/live badge + notice strip."""

    def __init__(self, store: RunStore, *, id: str | None = None, unicode: bool = True) -> None:
        super().__init__("", id=id)
        self.store = store
        self.unicode = unicode

    def refresh_view(self, state: TrainStoreState | None = None) -> None:
        state = state or self.store.get_state()
        width = _widget_width(self, 120)
        self.update(render_topbar(state, width=width))


class LineListBody(VerticalScroll):
    """Scrollable rendered line list with row click + keyboard hooks."""

    can_focus = True

    def __init__(
        self,
        *,
        on_key_fn: Callable[[Any], bool] | None = None,
        on_click_row: Callable[[str], None] | None = None,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self._on_key_fn = on_key_fn
        self._on_click_row = on_click_row
        self._line_map: dict[int, str] = {}
        self._content = Static("", classes="line-list-content")

    def compose(self):
        yield self._content

    def set_content(self, text: Text, line_map: dict[int, str]) -> None:
        self._line_map = dict(line_map)
        self._content.update(text)

    def on_key(self, event: Any) -> None:
        if self._on_key_fn is not None and self._on_key_fn(event):
            try:
                event.stop()
                event.prevent_default()
            except Exception:
                pass

    def on_click(self, event: Any) -> None:
        line = self._line_from_event(event)
        run_id = self._line_map.get(line)
        if run_id is not None and self._on_click_row is not None:
            self._on_click_row(run_id)
            try:
                event.stop()
            except Exception:
                pass

    def _line_from_event(self, event: Any) -> int:
        try:
            screen_y = int(getattr(event, "screen_y", getattr(event, "y", 0)))
            region_y = int(self.region.y)
            scroll_y = int(self.scroll_offset.y)
            return max(0, screen_y - region_y + scroll_y)
        except Exception:
            return -1


class RunListPanel(Vertical):
    """Searchable, status-filterable run selector."""

    def __init__(self, store: RunStore, *, unicode: bool = True, id: str | None = None) -> None:
        super().__init__(id=id)
        self.store = store
        self.unicode = unicode
        self.query_text = ""
        self.status_filter = "all"
        self._visible_ids: list[str] = []
        self._search = Input(placeholder="Search runs\u2026", id="run-search")
        self._filter_btn = Button("filter: all", id="run-filter-btn")
        self._body = LineListBody(on_key_fn=self._handle_key, on_click_row=self._select_run, id="run-list-body")
        self._render_signature: tuple[Any, ...] | None = None

    def compose(self):
        with Horizontal(id="run-filter-row"):
            yield self._search
            yield self._filter_btn
        yield self._body

    def _schedule_refresh(self) -> None:
        try:
            self.call_later(self.refresh_view)
        except Exception:
            self.refresh_view()

    def on_mount(self) -> None:
        self.refresh_view()

    def on_resize(self, event: Any) -> None:
        self._schedule_refresh()

    def refresh_view(self, state: TrainStoreState | None = None) -> None:
        state = state or self.store.get_state()
        width = max(32, _widget_width(self, 54) - 2)
        try:
            self._filter_btn.label = f"filter: {self.status_filter}"
        except Exception:
            pass
        sig = (
            state.revision,
            self.query_text,
            self.status_filter,
            width,
            tuple(
                (
                    r.id,
                    r.status,
                    r.summary.current_step,
                    r.summary.loss,
                    r.summary.learning_rate,
                    r.summary.progress,
                    len(r.checkpoints),
                    r.error,
                )
                for r in state.runs
            ),
            state.selected_run_id,
        )
        # Cheap guard against redundant re-renders on resize-only ticks.
        if sig == self._render_signature:
            return
        self._render_signature = sig
        from .render import matches_run

        self._visible_ids = [r.id for r in state.runs if matches_run(r, self.query_text, self.status_filter)]
        text, line_map = render_run_list(
            state,
            query=self.query_text,
            status_filter=self.status_filter,
            width=width,
            unicode=self.unicode,
        )
        self._body.set_content(text, line_map)

    def _select_run(self, run_id: str) -> None:
        self.store.select_run(run_id)

    def _select_relative(self, delta: int) -> bool:
        if not self._visible_ids:
            return True
        current = self.store.get_state().selected_run_id
        try:
            idx = self._visible_ids.index(current) if current in self._visible_ids else 0
        except ValueError:
            idx = 0
        new_idx = max(0, min(len(self._visible_ids) - 1, idx + delta))
        self.store.select_run(self._visible_ids[new_idx])
        return True

    def _handle_key(self, event: Any) -> bool:
        key = getattr(event, "key", "")
        if key in ("up", "k"):
            return self._select_relative(-1)
        if key in ("down", "j"):
            return self._select_relative(1)
        if key == "home":
            if self._visible_ids:
                self.store.select_run(self._visible_ids[0])
            return True
        if key == "end":
            if self._visible_ids:
                self.store.select_run(self._visible_ids[-1])
            return True
        if key == "enter":
            run = self.store.get_selected_run()
            if run is not None and run.status in ("queued", "stopped", "failed"):
                self.store.start_run(run.id)
            return True
        return False

    def on_input_changed(self, event: Any) -> None:
        if getattr(event, "input", None) is self._search or getattr(getattr(event, "control", None), "id", None) == "run-search":
            self.query_text = getattr(event, "value", self._search.value) or ""
            self._render_signature = None
            self.refresh_view()

    def on_button_pressed(self, event: Any) -> None:
        if getattr(getattr(event, "button", None), "id", None) == "run-filter-btn":
            self.status_filter = next_status_filter(self.status_filter)
            self._render_signature = None
            self.refresh_view()
            try:
                event.stop()
            except Exception:
                pass


class ControlsPanel(Vertical):
    """Run identity/progress header + start/pause/resume/stop/export/new buttons."""

    def __init__(self, store: RunStore, *, unicode: bool = True, id: str | None = None) -> None:
        super().__init__(id=id)
        self.store = store
        self.unicode = unicode
        self._text = Static("", id="controls-text")
        self._btn_start = Button("Start", id="btn-start")
        self._btn_pause = Button("Pause", id="btn-pause")
        self._btn_resume = Button("Resume", id="btn-resume")
        self._btn_stop = Button("Stop", id="btn-stop")
        self._btn_export = Button("Export", id="btn-export")
        self._btn_new = Button("New demo", id="btn-new")

    def compose(self):
        yield self._text
        with Horizontal(id="controls-actions"):
            yield self._btn_start
            yield self._btn_pause
            yield self._btn_resume
            yield self._btn_stop
            yield self._btn_export
            yield self._btn_new

    def on_mount(self) -> None:
        self.refresh_view()

    def on_resize(self, event: Any) -> None:
        try:
            self.call_later(self.refresh_view)
        except Exception:
            self.refresh_view()

    def refresh_view(self, state: TrainStoreState | None = None) -> None:
        state = state or self.store.get_state()
        run = state.run_by_id(state.selected_run_id)
        width = max(36, _widget_width(self, 120) - 1)
        self._text.update(render_controls(run, width=width, unicode=self.unicode))
        status = run.status if run is not None else None
        self._btn_start.disabled = status not in ("queued", "stopped", "failed")
        self._btn_pause.disabled = status != "running"
        self._btn_resume.disabled = status != "paused"
        self._btn_stop.disabled = status not in ("running", "paused", "queued")
        try:
            self._btn_start.label = "Restart" if status == "failed" else "Start"
        except Exception:
            pass
        self._btn_export.disabled = not bool(state.runs)
        self._btn_new.disabled = False

    def on_button_pressed(self, event: Any) -> None:
        button = getattr(event, "button", None)
        button_id = getattr(button, "id", None)
        run = self.store.get_selected_run()
        if button_id == "btn-start" and run is not None:
            self.store.start_run(run.id)
        elif button_id == "btn-pause" and run is not None:
            self.store.pause_run(run.id)
        elif button_id == "btn-resume" and run is not None:
            self.store.resume_run(run.id)
        elif button_id == "btn-stop" and run is not None:
            self.store.stop_run(run.id)
        elif button_id == "btn-export":
            self.store.export_snapshot()
        elif button_id == "btn-new":
            self.store.create_demo_run()


class MetricChartPanel(VerticalScroll):
    """KPI cards + loss/lr/grad sparklines and block plots."""

    can_focus = True

    def __init__(self, store: RunStore, *, unicode: bool = True, scale: str = "linear", chart_height: int = 10, id: str | None = None) -> None:
        super().__init__(id=id)
        self.store = store
        self.unicode = unicode
        self.scale = scale
        self.chart_height = chart_height
        self._cards = Static("", id="metric-cards")
        self._charts = Static("", id="chart-body")

    def compose(self):
        yield self._cards
        yield self._charts

    def on_mount(self) -> None:
        self.refresh_view()

    def on_resize(self, event: Any) -> None:
        try:
            self.call_later(self.refresh_view)
        except Exception:
            self.refresh_view()

    def refresh_view(self, state: TrainStoreState | None = None) -> None:
        state = state or self.store.get_state()
        run = state.run_by_id(state.selected_run_id)
        width = max(40, _widget_width(self, 84) - 2)
        self._cards.update(render_metric_cards(run, width=width, unicode=self.unicode))
        self._charts.update(
            render_charts(
                run,
                width=width,
                height=self.chart_height,
                scale=self.scale,
                unicode=self.unicode,
            )
        )

    def toggle_scale(self) -> None:
        self.scale = "log" if self.scale == "linear" else "linear"
        self.refresh_view()

    def adjust_height(self, delta: int) -> None:
        self.chart_height = max(5, min(30, self.chart_height + delta))
        self.refresh_view()

    def on_key(self, event: Any) -> None:
        key = getattr(event, "key", "")
        handled = True
        if key in ("l", "L"):
            self.toggle_scale()
            self.store.set_notice(f"Chart scale: {self.scale}")
        elif key in ("+", "="):
            self.adjust_height(2)
        elif key in ("-", "_"):
            self.adjust_height(-2)
        else:
            handled = False
        if handled:
            try:
                event.stop()
                event.prevent_default()
            except Exception:
                pass


class CheckpointPanel(Vertical):
    """Checkpoint list, detail, compare toggles, and load/resume action."""

    def __init__(self, store: RunStore, *, unicode: bool = True, id: str | None = None) -> None:
        super().__init__(id=id)
        self.store = store
        self.unicode = unicode
        self._btn_load = Button("Load", id="ckpt-load")
        self._btn_compare = Button("Compare", id="ckpt-compare")
        self._btn_clear = Button("Clear", id="ckpt-clear")
        self._body = LineListBody(on_key_fn=self._handle_key, on_click_row=self._select_checkpoint, id="ckpt-body")
        self._render_signature: tuple[Any, ...] | None = None

    def compose(self):
        with Horizontal(id="ckpt-actions"):
            yield self._btn_load
            yield self._btn_compare
            yield self._btn_clear
        yield self._body

    def on_mount(self) -> None:
        self.refresh_view()

    def on_resize(self, event: Any) -> None:
        try:
            self.call_later(self.refresh_view)
        except Exception:
            self.refresh_view()

    def refresh_view(self, state: TrainStoreState | None = None) -> None:
        state = state or self.store.get_state()
        run = state.run_by_id(state.selected_run_id)
        width = max(34, _widget_width(self, 52) - 2)
        sig = (
            run.id if run else None,
            run.selected_checkpoint_id if run else None,
            tuple(run.compare_checkpoint_ids) if run else (),
            tuple((c.id, c.kind, c.step, c.train_loss, c.val_loss, c.size_bytes) for c in run.checkpoints) if run else (),
            width,
        )
        if sig == self._render_signature:
            return
        self._render_signature = sig
        text, line_map = render_checkpoint_panel(run, width=width, unicode=self.unicode)
        self._body.set_content(text, line_map)
        has_run = run is not None
        has_cp = bool(run and run.checkpoints)
        self._btn_load.disabled = not has_cp
        self._btn_compare.disabled = not has_cp
        self._btn_clear.disabled = not bool(run and run.compare_checkpoint_ids)

    def _select_checkpoint(self, checkpoint_id: str) -> None:
        run = self.store.get_selected_run()
        if run is not None:
            self.store.select_checkpoint(run.id, checkpoint_id)

    def _move_checkpoint(self, delta: int) -> bool:
        run = self.store.get_selected_run()
        if run is None or not run.checkpoints:
            return True
        ids = [cp.id for cp in run.checkpoints]
        current = run.selected_checkpoint_id
        idx = ids.index(current) if current in ids else len(ids) - 1
        new_idx = max(0, min(len(ids) - 1, idx + delta))
        self.store.select_checkpoint(run.id, ids[new_idx])
        return True

    def _toggle_compare(self) -> bool:
        run = self.store.get_selected_run()
        if run is None or not run.selected_checkpoint_id:
            return True
        self.store.toggle_compare_checkpoint(run.id, run.selected_checkpoint_id)
        return True

    def _load_selected(self) -> bool:
        run = self.store.get_selected_run()
        if run is None or not run.selected_checkpoint_id:
            return True
        self.store.load_checkpoint(run.id, run.selected_checkpoint_id)
        return True

    def _handle_key(self, event: Any) -> bool:
        key = getattr(event, "key", "")
        if key in ("up", "k"):
            return self._move_checkpoint(-1)
        if key in ("down", "j"):
            return self._move_checkpoint(1)
        if key in ("space", "c"):
            return self._toggle_compare()
        if key == "l":
            return self._load_selected()
        return False

    def on_button_pressed(self, event: Any) -> None:
        button = getattr(event, "button", None)
        button_id = getattr(button, "id", None)
        run = self.store.get_selected_run()
        if button_id == "ckpt-load":
            if run is not None and run.selected_checkpoint_id:
                self.store.load_checkpoint(run.id, run.selected_checkpoint_id)
        elif button_id == "ckpt-compare":
            if run is not None and run.selected_checkpoint_id:
                self.store.toggle_compare_checkpoint(run.id, run.selected_checkpoint_id)
        elif button_id == "ckpt-clear":
            if run is not None:
                self.store.clear_compare(run.id)


class LogPanel(Vertical):
    """Filterable log tail for the selected run."""

    def __init__(self, store: RunStore, *, unicode: bool = True, id: str | None = None) -> None:
        super().__init__(id=id)
        self.store = store
        self.unicode = unicode
        self.level = "debug"
        self.query_text = ""
        self._input = Input(placeholder="Filter logs (text or /regex/)", id="log-filter")
        self._level_btn = Button("level: debug", id="log-level-btn")
        self._log = RichLog(id="log-rich", max_lines=800, highlight=False, markup=False, wrap=True)
        self._signature: tuple[Any, ...] | None = None

    def compose(self):
        with Horizontal(id="log-filter-row"):
            yield self._input
            yield self._level_btn
        yield self._log

    def on_mount(self) -> None:
        self.refresh_view()

    def on_resize(self, event: Any) -> None:
        try:
            self.call_later(self.refresh_view)
        except Exception:
            self.refresh_view()

    def _parse_filter(self) -> tuple[str, bool, str | None]:
        raw = self.query_text
        if len(raw) >= 2 and raw.startswith("/") and raw.endswith("/"):
            filt = LogFilter(min_level=self.level, query=raw[1:-1], use_regex=True)
        else:
            filt = LogFilter(min_level=self.level, query=raw)
        return raw, filt.use_regex, filt.validate()

    def refresh_view(self, state: TrainStoreState | None = None) -> None:
        state = state or self.store.get_state()
        run = state.run_by_id(state.selected_run_id)
        try:
            self._level_btn.label = f"level: {self.level}"
        except Exception:
            pass
        entries = run.logs if run is not None else []
        sig = (
            run.id if run else None,
            len(entries),
            entries[-1].timestamp if entries else 0,
            entries[-1].message if entries else "",
            self.level,
            self.query_text,
            state.revision if not entries else 0,
        )
        if sig == self._signature:
            return
        self._signature = sig
        try:
            self._log.clear()
        except Exception:
            pass
        raw, use_regex, error = self._parse_filter()
        if error:
            self._log.write(Text(error, style="bright_red"))
            return
        if not entries:
            self._log.write(Text("No logs yet for this run.", style="grey62"))
            return
        filt = LogFilter(min_level=self.level, query=raw[1:-1] if use_regex else raw, use_regex=use_regex)
        filtered = filt.apply(entries, tail=300)
        if not filtered:
            self._log.write(Text("No log lines match the current filter.", style="grey62"))
            return
        width = max(40, _widget_width(self, 100) - 2)
        for entry in filtered:
            self._log.write(render_log_line(entry, width=width))

    def on_input_changed(self, event: Any) -> None:
        if getattr(event, "input", None) is self._input or getattr(getattr(event, "control", None), "id", None) == "log-filter":
            self.query_text = getattr(event, "value", self._input.value) or ""
            self._signature = None
            self.refresh_view()

    def on_button_pressed(self, event: Any) -> None:
        button = getattr(event, "button", None)
        if getattr(button, "id", None) == "log-level-btn":
            self.level = next_level(self.level)
            self._signature = None
            self.refresh_view()
            try:
                event.stop()
            except Exception:
                pass


class SplitHandle(Widget):
    """One-cell draggable / keyboard-resizable splitter divider."""

    can_focus = True

    def __init__(self, pane: "SplitPane") -> None:
        super().__init__()
        self._pane = pane
        self._dragging = False

    def render(self) -> Text:
        if self._pane.horizontal:
            return Text("\u2503", style="grey42")
        return Text("\u2501", style="grey42")

    def on_key(self, event: Any) -> None:
        key = getattr(event, "key", "")
        pane = self._pane
        delta = 0.0
        if pane.horizontal:
            if key in ("left", "shift+left"):
                delta = -0.08 if key.startswith("shift") else -0.03
            elif key in ("right", "shift+right"):
                delta = 0.08 if key.startswith("shift") else 0.03
        else:
            if key in ("up", "shift+up"):
                delta = -0.08 if key.startswith("shift") else -0.03
            elif key in ("down", "shift+down"):
                delta = 0.08 if key.startswith("shift") else 0.03
        if delta:
            pane.adjust(delta)
            try:
                event.stop()
                event.prevent_default()
            except Exception:
                pass

    def on_mouse_down(self, event: Any) -> None:
        self._dragging = True
        try:
            self.capture_mouse()
        except Exception:
            pass
        try:
            event.stop()
        except Exception:
            pass

    def on_mouse_move(self, event: Any) -> None:
        if not self._dragging:
            return
        self._pane.drag_to(event)
        try:
            event.stop()
        except Exception:
            pass

    def on_mouse_up(self, event: Any) -> None:
        if self._dragging:
            self._dragging = False
            try:
                self.release_mouse()
            except Exception:
                pass
            try:
                event.stop()
            except Exception:
                pass


class SplitPane(Widget):
    """Two-pane container with a draggable, focusable, resizable divider.

    ``horizontal=True`` lays panes side by side (left/right split);
    ``horizontal=False`` stacks panes top/bottom. ``ratio`` is the fraction
    allocated to the first pane and is clamped to ``[min_ratio, max_ratio]``.
    """

    can_focus = False

    DEFAULT_CSS = """
    SplitPane {
        layout: horizontal;
        width: 1fr;
        height: 1fr;
    }
    SplitPane.vertical {
        layout: vertical;
    }
    SplitPane > SplitHandle {
        width: 1;
        height: 1fr;
        background: $panel;
    }
    SplitPane.vertical > SplitHandle {
        width: 1fr;
        height: 1;
    }
    SplitPane > * {
        min-width: 0;
        min-height: 0;
    }
    """

    def __init__(
        self,
        first: Widget,
        second: Widget,
        *,
        horizontal: bool = True,
        ratio: float = 0.32,
        min_ratio: float = 0.14,
        max_ratio: float = 0.86,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id, classes="vertical" if not horizontal else None)
        self.horizontal = horizontal
        self.first = first
        self.second = second
        self.ratio = clamp(float(ratio), float(min_ratio), float(max_ratio))
        self.min_ratio = float(min_ratio)
        self.max_ratio = float(max_ratio)

    def compose(self):
        yield self.first
        yield SplitHandle(self)
        yield self.second

    def on_mount(self) -> None:
        self._apply_ratio()

    def on_resize(self, event: Any) -> None:
        self._apply_ratio()

    def set_ratio(self, ratio: float) -> None:
        self.ratio = clamp(float(ratio), self.min_ratio, self.max_ratio)
        self._apply_ratio()

    def adjust(self, delta: float) -> None:
        self.set_ratio(self.ratio + float(delta))

    def drag_to(self, event: Any) -> None:
        try:
            if self.horizontal:
                pos = int(getattr(event, "screen_x", getattr(event, "x", 0)))
                origin = int(self.region.x)
                span = max(1, int(self.size.width) - 1)
            else:
                pos = int(getattr(event, "screen_y", getattr(event, "y", 0)))
                origin = int(self.region.y)
                span = max(1, int(self.size.height) - 1)
            self.set_ratio((pos - origin) / span)
        except Exception:
            pass

    def _apply_ratio(self) -> None:
        try:
            if self.horizontal:
                total = int(self.size.width)
                if total < 4:
                    return
                first_size = max(1, min(total - 2, int(round((total - 1) * self.ratio))))
                self.first.styles.width = first_size
                self.first.styles.height = "1fr"
                self.second.styles.width = "1fr"
                self.second.styles.height = "1fr"
            else:
                total = int(self.size.height)
                if total < 4:
                    return
                first_size = max(1, min(total - 2, int(round((total - 1) * self.ratio))))
                self.first.styles.height = first_size
                self.first.styles.width = "1fr"
                self.second.styles.height = "1fr"
                self.second.styles.width = "1fr"
        except Exception:
            pass
