"""Reusable Textual ``TrainScreen`` for the studio training dashboard.

Embedding contract for A30 / the studio shell::

    from studio.train import TrainScreen, RunStore, CallbackHooks

    store = RunStore(seed_demo=True, hooks=hooks)
    screen = TrainScreen(store, auto_tick=True, snapshot_path="out/snapshot.json")
    app.push_screen(screen)

or simply compose :class:`TrainScreen` with no arguments for the deterministic
demo dashboard. ``TrainScreen`` owns a :class:`MockTrainerFeed` timer when
``auto_tick`` is enabled and optionally polls a :class:`JSONLTrainerAdapter`.
"""

from __future__ import annotations

import os
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from .adapters import JSONLTrainerAdapter, MockTrainerFeed
from .models import TrainStoreState
from .render import render_footer
from .store import RunStore
from .widgets import (
    CheckpointPanel,
    ControlsPanel,
    LogPanel,
    MetricChartPanel,
    RunListPanel,
    SplitPane,
    TopBar,
    _widget_width,
)


class TrainScreen(Screen):
    """Complete training dashboard screen (run list, charts, checkpoints, logs)."""

    BINDINGS = [
        Binding("g", "start_run", "Start", show=False),
        Binding("p", "pause_run", "Pause", show=False),
        Binding("r", "resume_run", "Resume", show=False),
        Binding("s", "stop_run", "Stop", show=False),
        Binding("e", "export_snapshot", "Export", show=False),
        Binding("n", "new_demo_run", "New demo", show=False),
        Binding("ctrl+r", "refresh", "Refresh", show=False),
        Binding("[", "resize_left", "Shrink left", show=False),
        Binding("]", "resize_right", "Grow left", show=False),
        Binding("q", "quit_dashboard", "Quit", show=False),
    ]

    DEFAULT_CSS = """
    TrainScreen {
        layout: vertical;
    }
    #train-root {
        layout: vertical;
        width: 1fr;
        height: 1fr;
        background: $surface;
        color: $text;
    }
    #train-topbar {
        height: auto;
        min-height: 2;
        padding: 0 1;
        background: $panel;
        color: $text;
    }
    #train-controls {
        height: auto;
        padding: 0 1;
        background: $surface;
    }
    #controls-text {
        height: auto;
        width: 1fr;
    }
    #controls-actions {
        height: 3;
        width: 1fr;
    }
    #controls-actions Button {
        height: 3;
        min-width: 8;
        margin-right: 1;
    }
    #train-body {
        height: 1fr;
    }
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
    #run-panel, #ckpt-panel, #metric-panel, #log-panel {
        width: 1fr;
        height: 1fr;
        padding: 0 1;
    }
    #run-filter-row, #ckpt-actions, #log-filter-row {
        height: 3;
        width: 1fr;
    }
    #run-filter-row Input, #log-filter-row Input {
        width: 1fr;
    }
    #run-filter-row Button, #log-filter-row Button {
        height: 3;
        min-width: 10;
        margin-left: 1;
    }
    #ckpt-actions Button {
        width: 1fr;
        height: 3;
        min-width: 5;
        margin-right: 1;
    }
    #run-list-body, #ckpt-body {
        height: 1fr;
        width: 1fr;
        padding: 0 1;
    }
    .line-list-content {
        width: 1fr;
        height: auto;
    }
    #metric-cards {
        height: auto;
        width: 1fr;
        margin-bottom: 1;
    }
    #chart-body {
        height: auto;
        width: 1fr;
    }
    #log-rich {
        height: 1fr;
        width: 1fr;
        background: $surface;
        padding: 0 1;
    }
    #train-footer {
        height: 1;
        background: $panel;
        color: $text-muted;
        padding: 0 1;
    }
    """

    def __init__(
        self,
        store: RunStore | None = None,
        *,
        hooks: Any = None,
        feed: MockTrainerFeed | None = None,
        adapter: Any = None,
        auto_tick: bool = True,
        tick_seconds: float = 0.9,
        steps_per_tick: int = 8,
        snapshot_path: str | None = None,
        unicode: bool = True,
        chart_scale: str = "linear",
        chart_height: int = 10,
        state: TrainStoreState | None = None,
    ) -> None:
        super().__init__()
        if store is None:
            if state is not None:
                store = RunStore(seed_demo=False, runs=[r for r in state.runs], notice=state.notice)
                store._state.selected_run_id = state.selected_run_id
                store._state.demo_mode = state.demo_mode
                store._state.bridge_connected = state.bridge_connected
            else:
                store = RunStore(seed_demo=True)
        self.store = store
        if hooks is not None:
            self.store.add_hooks(hooks)
        self.unicode = unicode
        self.tick_seconds = max(0.05, float(tick_seconds))
        self._auto_tick = bool(auto_tick)
        self._owns_feed = False
        self._timer: Any = None
        self._unsubscribe: Any = None
        self._adapter = adapter
        self._feed = feed
        if self._feed is None and auto_tick and self.store.get_state().demo_mode:
            self._feed = MockTrainerFeed(self.store, tick_seconds=self.tick_seconds, steps_per_tick=steps_per_tick)
            self._owns_feed = True
        if self._feed is not None and hasattr(self._feed, "enabled"):
            self._feed.enabled = self._auto_tick
        self._attach_adapter(adapter)
        if snapshot_path is None:
            snapshot_path = os.environ.get("QWAN_TRAIN_SNAPSHOT") or os.path.join(
                os.getcwd(), "qwan-train-snapshot.json"
            )
        if self.store.export_path is None:
            self.store.export_path = snapshot_path

        self.topbar = TopBar(self.store, id="train-topbar", unicode=unicode)
        self.controls = ControlsPanel(self.store, unicode=unicode, id="train-controls")
        self.run_panel = RunListPanel(self.store, unicode=unicode, id="run-panel")
        self.checkpoint_panel = CheckpointPanel(self.store, unicode=unicode, id="ckpt-panel")
        self.chart_panel = MetricChartPanel(
            self.store,
            unicode=unicode,
            scale=chart_scale,
            chart_height=chart_height,
            id="metric-panel",
        )
        self.log_panel = LogPanel(self.store, unicode=unicode, id="log-panel")
        self.left_split = SplitPane(
            self.run_panel,
            self.checkpoint_panel,
            horizontal=False,
            ratio=0.52,
            min_ratio=0.25,
            max_ratio=0.78,
            id="left-split",
        )
        self.right_split = SplitPane(
            self.chart_panel,
            self.log_panel,
            horizontal=False,
            ratio=0.68,
            min_ratio=0.3,
            max_ratio=0.86,
            id="right-split",
        )
        self.main_split = SplitPane(
            self.left_split,
            self.right_split,
            horizontal=True,
            ratio=0.36,
            min_ratio=0.22,
            max_ratio=0.62,
            id="train-body",
        )
        self._footer = Static("", id="train-footer")

    def _attach_adapter(self, adapter: Any) -> None:
        if adapter is None:
            return
        try:
            inner = getattr(adapter, "adapter", None)
            if inner is not None and hasattr(inner, "attach") and getattr(inner, "store", None) is None:
                adapter.attach(self.store)
            elif hasattr(adapter, "attach") and getattr(adapter, "store", None) is None:
                adapter.attach(self.store)
        except Exception:
            pass

    def compose(self) -> ComposeResult:
        with Vertical(id="train-root"):
            yield self.topbar
            yield self.controls
            yield self.main_split
            yield self._footer

    def on_mount(self) -> None:
        self._unsubscribe = self.store.subscribe(self._handle_store_change)
        self.refresh_all()
        if self._feed is not None and self._auto_tick:
            self._timer = self.set_interval(self.tick_seconds, self._on_tick)
        self.call_after_refresh(self._focus_default)

    def _focus_default(self) -> None:
        try:
            self.run_panel._body.focus()
        except Exception:
            pass

    def on_unmount(self) -> None:
        if self._unsubscribe is not None:
            try:
                self._unsubscribe()
            except Exception:
                pass
            self._unsubscribe = None
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None
        if self._owns_feed and self._feed is not None:
            try:
                self._feed.stop()
            except Exception:
                pass

    # -- refresh --------------------------------------------------------------

    def _handle_store_change(self, state: TrainStoreState) -> None:
        self.refresh_all(state)

    def refresh_all(self, state: TrainStoreState | None = None) -> None:
        state = state or self.store.get_state()
        width = max(40, _widget_width(self, 120))
        targets: list[tuple[Any, ...]] = [
            (self.topbar, state),
            (self.controls, state),
            (self.run_panel, state),
            (self.checkpoint_panel, state),
            (self.chart_panel, state),
            (self.log_panel, state),
        ]
        for widget, payload in targets:
            try:
                widget.refresh_view(payload)
            except Exception:
                # Widgets can be briefly unmounted during teardown; one broken
                # panel must not block updates for the others.
                pass
        try:
            self._footer.update(render_footer(state, width=width))
        except Exception:
            pass

    def _on_tick(self) -> None:
        if self._feed is not None and self._auto_tick:
            try:
                self._feed.tick()
            except Exception:
                pass
        if self._adapter is not None and hasattr(self._adapter, "poll"):
            try:
                self._adapter.poll()
            except Exception:
                pass

    # -- actions --------------------------------------------------------------

    def action_start_run(self) -> None:
        run = self.store.get_selected_run()
        if run is not None:
            if run.status == "paused":
                self.store.resume_run(run.id)
            else:
                self.store.start_run(run.id)

    def action_pause_run(self) -> None:
        run = self.store.get_selected_run()
        if run is not None:
            self.store.pause_run(run.id)

    def action_resume_run(self) -> None:
        run = self.store.get_selected_run()
        if run is not None:
            self.store.resume_run(run.id)

    def action_stop_run(self) -> None:
        run = self.store.get_selected_run()
        if run is not None:
            self.store.stop_run(run.id)

    def action_export_snapshot(self) -> None:
        self.store.export_snapshot()

    def action_new_demo_run(self) -> None:
        run = self.store.create_demo_run()
        try:
            self.run_panel._body.focus()
        except Exception:
            pass
        return None

    def action_refresh(self) -> None:
        self.refresh_all()
        self.store.set_notice("Dashboard refreshed.")

    def _closest_split(self, horizontal: bool) -> SplitPane | None:
        node: Any = self.focused
        while node is not None:
            if isinstance(node, SplitPane) and node.horizontal == horizontal:
                return node
            node = getattr(node, "parent", None)
        if horizontal:
            return self.main_split
        return self.right_split

    def action_resize_left(self) -> None:
        pane = self._closest_split(True)
        if pane is not None:
            pane.adjust(-0.04)

    def action_resize_right(self) -> None:
        pane = self._closest_split(True)
        if pane is not None:
            pane.adjust(0.04)

    def action_quit_dashboard(self) -> None:
        try:
            self.app.exit()
        except Exception:
            pass


def build_train_screen(
    store: RunStore | None = None,
    *,
    hooks: Any = None,
    adapter: Any = None,
    auto_tick: bool = True,
    snapshot_path: str | None = None,
    **kwargs: Any,
) -> TrainScreen:
    """Factory helper for A30 / shell code that prefers a function."""
    return TrainScreen(
        store,
        hooks=hooks,
        adapter=adapter,
        auto_tick=auto_tick,
        snapshot_path=snapshot_path,
        **kwargs,
    )


create_train_screen = build_train_screen
TrainingDashboardScreen = TrainScreen
