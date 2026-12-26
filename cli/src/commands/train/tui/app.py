"""Full-screen Textual application for the QWAN training dashboard.

Public integration surface (used by A17's ``qwan train`` command):

``create_train_app(...)``
    Build (but do not run) a :class:`TrainTUIApp`.
``launch_train_tui(...)``
    Build and run the app synchronously; returns when the user quits.

Both accept either a demo configuration, a custom :class:`TrainingFeed`, or a
native ``controller`` object; see :func:`launch_train_tui` for details.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, Static

from .models import (
    RunConfig,
    RunState,
    RunStatus,
    TrainEvent,
    coerce_config,
    fmt_duration,
    fmt_float,
    fmt_int,
    fmt_lr,
)
from .palette import CommandPaletteScreen, HelpScreen, PaletteCommand
from .series import SeriesStore
from .store import TrainStore
from .theme import Theme, get_theme, next_theme
from .widgets import (
    ChartWidget,
    CheckpointWidget,
    DashboardWidget,
    FooterWidget,
    HeaderWidget,
    LayerTableWidget,
    LogView,
    ProgressWidget,
    StatusWidget,
    ThroughputWidget,
)


BASE_CSS = """
Screen {
    background: #0b0f14;
    color: #e6edf3;
}

#main {
    layout: vertical;
    height: 1fr;
    width: 1fr;
}

#header-panel {
    height: 4;
    width: 1fr;
}

#top-row {
    layout: horizontal;
    height: 11;
    width: 1fr;
}

#status-panel {
    width: 34;
    height: 1fr;
}

#charts-row {
    layout: horizontal;
    width: 1fr;
    height: 1fr;
}

.chart-panel,
#chart-loss,
#chart-lr,
#chart-grad {
    width: 1fr;
    height: 1fr;
}

#progress-panel {
    height: 4;
    width: 1fr;
}

#mid-row {
    layout: horizontal;
    height: 1fr;
    width: 1fr;
}

#layers-panel {
    width: 2fr;
    height: 1fr;
}

#right-col {
    layout: vertical;
    width: 1fr;
    height: 1fr;
}

#checkpoints-panel {
    height: 1fr;
    width: 1fr;
}

#throughput-panel {
    height: 7;
    width: 1fr;
}

#logs-panel {
    layout: vertical;
    height: 1fr;
    width: 1fr;
    min-height: 5;
}

#log-search-row {
    layout: horizontal;
    height: 3;
    width: 1fr;
}

#log-search-label {
    width: 12;
    height: 3;
    content-align: left middle;
    color: #9fb0c3;
}

#log-search {
    width: 1fr;
    height: 3;
    border: round #26384c;
    background: #101720;
    color: #e6edf3;
}

#log-search:focus {
    border: round #4cc9f0;
}

#log-view {
    height: 1fr;
    width: 1fr;
}

#footer-panel {
    height: 1;
    width: 1fr;
}

#main.compact #top-row {
    layout: vertical;
    height: 19;
}

#main.compact #status-panel {
    width: 1fr;
    height: 4;
}

#main.compact #charts-row {
    layout: vertical;
    height: 1fr;
}

#main.compact #mid-row {
    layout: vertical;
    height: 14;
}

#main.compact #layers-panel {
    width: 1fr;
    height: 7;
}

#main.compact #right-col {
    width: 1fr;
    height: 7;
}

#main.compact #checkpoints-panel {
    height: 4;
    width: 1fr;
}

#main.compact #throughput-panel {
    height: 3;
    width: 1fr;
}

#main.compact #logs-panel {
    height: 1fr;
    min-height: 5;
}

#main.short #header-panel {
    height: 3;
}

#main.short #top-row {
    layout: horizontal;
    height: 9;
}

#main.short #status-panel {
    width: 28;
    height: 1fr;
}

#main.short #charts-row {
    layout: horizontal;
    height: 1fr;
}

#main.short #progress-panel {
    height: 3;
}

#main.short #mid-row {
    layout: horizontal;
    height: 7;
}

#main.short #layers-panel {
    width: 2fr;
    height: 1fr;
}

#main.short #right-col {
    width: 1fr;
    height: 1fr;
}

#main.short #checkpoints-panel {
    height: 1fr;
    width: 1fr;
}

#main.short #throughput-panel {
    height: 3;
    width: 1fr;
}
"""


class TrainTUIApp(App):
    """Live full-screen training dashboard."""

    CSS = BASE_CSS
    TITLE = "QWAN Train"
    ENABLE_COMMAND_PALETTE = False

    BINDINGS = [
        Binding("p", "pause_training", "Pause", show=True),
        Binding("r", "resume_training", "Resume", show=True),
        Binding("s", "stop_training", "Stop", show=True),
        Binding("c", "load_checkpoint", "Load checkpoint", show=False),
        Binding("t", "cycle_theme", "Theme", show=True),
        Binding("g", "toggle_scale", "Log scale", show=False),
        Binding("m", "cycle_layer_sort", "Sort layers", show=False),
        Binding("slash", "focus_search", "Search logs", show=True),
        Binding("l", "cycle_log_level", "Log level", show=False),
        Binding("f", "toggle_follow", "Follow logs", show=False),
        Binding("escape", "clear_search", "Clear filter", show=False),
        Binding("question_mark", "show_help", "Help", show=True),
        Binding("ctrl+p", "command_palette", "Commands", show=True),
        Binding("q", "quit_app", "Quit", show=True),
    ]

    def __init__(
        self,
        store: TrainStore,
        feed: Optional[Any] = None,
        *,
        theme: "str | Theme" = "dark",
        poll_interval: float = 0.25,
        on_exit: Optional[Callable[[], None]] = None,
        header_title: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.store = store
        if feed is None:
            from .feed import DemoFeed

            feed = DemoFeed(config=store.run.config)
        self.feed = feed
        self.qwan_theme: Theme = get_theme(theme)
        self.poll_interval = max(0.05, float(poll_interval))
        self.on_exit = on_exit
        self.footer_message = ""
        self.compact = False
        self.short = False
        self._charts: List[ChartWidget] = []
        self._refresh_targets: List[DashboardWidget] = []
        self._poll_timer: Any = None
        self._polling = False
        self._feed_failed = False
        self._closed = False
        self._extra_commands: List[PaletteCommand] = []
        self._search_focused_recently = False
        if header_title:
            self.TITLE = header_title

    # -- composition ------------------------------------------------------
    def _track(self, widget: DashboardWidget) -> DashboardWidget:
        self._refresh_targets.append(widget)
        return widget

    def compose(self) -> ComposeResult:
        self._refresh_targets = []
        self._charts = []
        yield self._track(HeaderWidget(self.store, id="header-panel"))
        with Vertical(id="main"):
            with Horizontal(id="top-row"):
                yield self._track(StatusWidget(self.store, id="status-panel"))
                with Horizontal(id="charts-row"):
                    loss_chart = ChartWidget(
                        self.store,
                        ("loss/train", "loss/val", "loss"),
                        "Loss",
                        id="chart-loss",
                        show_legend=True,
                    )
                    lr_chart = ChartWidget(
                        self.store,
                        ("lr",),
                        "Learning rate",
                        id="chart-lr",
                        show_legend=True,
                    )
                    grad_chart = ChartWidget(
                        self.store,
                        ("grad_norm",),
                        "Grad norm",
                        id="chart-grad",
                        show_legend=True,
                    )
                    self._charts = [loss_chart, lr_chart, grad_chart]
                    for chart in self._charts:
                        chart.add_class("chart-panel")
                        yield self._track(chart)
            yield self._track(ProgressWidget(self.store, id="progress-panel"))
            with Horizontal(id="mid-row"):
                yield self._track(LayerTableWidget(self.store, id="layers-panel"))
                with Vertical(id="right-col"):
                    yield self._track(
                        CheckpointWidget(
                            self.store,
                            on_load=self._on_checkpoint_activate,
                            id="checkpoints-panel",
                        )
                    )
                    yield self._track(ThroughputWidget(self.store, id="throughput-panel"))
            with Vertical(id="logs-panel"):
                with Horizontal(id="log-search-row"):
                    yield Static("filter logs ›", id="log-search-label")
                    yield Input(
                        placeholder="Search log text/source/level…  (Esc clears, Enter returns to log)",
                        id="log-search",
                    )
                yield self._track(LogView(self.store, id="log-view"))
            yield self._track(FooterWidget(self.store, id="footer-panel"))

    # -- lifecycle --------------------------------------------------------
    def on_mount(self) -> None:
        self._apply_theme(self.qwan_theme)
        self._update_compact(force=True)
        try:
            log_view = self.query_one("#log-view", LogView)
            log_view.focus()
        except Exception:
            pass
        self._poll_timer = self.set_interval(self.poll_interval, self._poll_feed)
        self._poll_feed()
        self._refresh_all()

    def on_unmount(self) -> None:
        if self._closed:
            return
        self._closed = True
        timer = self._poll_timer
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
        try:
            self.feed.close()
        except Exception:
            pass
        if self.on_exit is not None:
            try:
                self.on_exit()
            except Exception:
                pass

    # -- feed polling / refresh ------------------------------------------
    def _poll_feed(self) -> None:
        if self._polling or self._closed or self._feed_failed:
            return
        self._polling = True
        events: List[TrainEvent] = []
        try:
            raw = self.feed.poll()
            if raw:
                events = list(raw)
        except Exception as exc:
            self._fail_feed(f"training feed error: {exc}")
        finally:
            self._polling = False
        if events:
            try:
                self.store.apply_events(events)
            except Exception as exc:
                self.store.add_log(f"failed to ingest feed event: {exc}", "error", source="ui")
            self._refresh_all()

    def _fail_feed(self, message: str) -> None:
        if self._feed_failed:
            return
        self._feed_failed = True
        self.store.add_log(message, "error", source="ui")
        self.store.set_status(RunStatus.FAILED, error=message)
        self._announce("Feed error — see log")
        self._refresh_all()

    def _refresh_all(self) -> None:
        for widget in self._refresh_targets:
            try:
                widget.refresh_dashboard()
            except Exception:
                continue

    def _announce(self, message: str) -> None:
        self.footer_message = message
        try:
            self.query_one("#footer-panel", FooterWidget).refresh()
        except Exception:
            pass

    # -- theme / resize ---------------------------------------------------
    def _apply_theme(self, theme: Theme) -> None:
        self.qwan_theme = theme
        try:
            self.screen.styles.background = theme.bg
            self.screen.styles.color = theme.text
        except Exception:
            pass
        try:
            search = self.query_one("#log-search", Input)
            search.styles.background = theme.panel_alt
            search.styles.color = theme.text
            search.styles.border = ("round", theme.border)
            label = self.query_one("#log-search-label", Static)
            label.styles.color = theme.muted
        except Exception:
            pass
        self._refresh_all()

    def set_theme(self, theme: "str | Theme") -> None:
        self._apply_theme(get_theme(theme))

    def _update_compact(self, *, force: bool = False) -> None:
        compact = self.compact
        short = self.short
        if not force:
            size = self.size
            compact = size.width < 100
            short = size.height < 32
        self.compact = compact
        self.short = short
        try:
            main = self.query_one("#main", Vertical)
            main.set_class(compact, "compact")
            main.set_class(short, "short")
        except Exception:
            pass
        self._refresh_all()

    def on_resize(self, event: object) -> None:
        size = getattr(event, "size", None)
        if size is None:
            self._update_compact()
            return
        compact = int(getattr(size, "width", 120)) < 100
        short = int(getattr(size, "height", 40)) < 32
        if compact == self.compact and short == self.short:
            return
        self.compact = compact
        self.short = short
        try:
            main = self.query_one("#main", Vertical)
            main.set_class(compact, "compact")
            main.set_class(short, "short")
        except Exception:
            pass
        self._refresh_all()

    # -- input events -----------------------------------------------------
    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "log-search":
            return
        try:
            log_view = self.query_one("#log-view", LogView)
            log_view.set_query(event.value)
        except Exception:
            pass
        if event.value:
            self._announce(f"Log filter: '{event.value}'")
        else:
            self._announce("Log filter cleared")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "log-search":
            return
        try:
            self.query_one("#log-view", LogView).focus()
        except Exception:
            pass

    # -- training controls ------------------------------------------------
    def _call_feed(self, method_name: str) -> bool:
        method = getattr(self.feed, method_name, None)
        if not callable(method):
            self._announce(f"Feed does not support {method_name}")
            return False
        try:
            result = method()
        except Exception as exc:
            self.store.add_log(f"{method_name} failed: {exc}", "error", source="ui")
            self._announce(f"{method_name} failed — see log")
            self._refresh_all()
            return False
        return bool(result) if result is not None else True

    def action_pause_training(self) -> None:
        status = self.store.run.status
        if status != RunStatus.RUNNING:
            self._announce(f"Nothing to pause — run is {status.value}")
            return
        if self._call_feed("pause"):
            if self.store.run.status == RunStatus.RUNNING:
                self.store.set_status(RunStatus.PAUSED)
            self.store.add_log(f"Training paused at step {self.store.run.step}", "info", source="ui")
            self._announce(f"Paused at step {self.store.run.step}")
        else:
            self._announce("Pause request was not accepted")
        self._refresh_all()

    def action_resume_training(self) -> None:
        status = self.store.run.status
        if status == RunStatus.RUNNING:
            self._announce("Training is already running")
            return
        if status not in (RunStatus.PAUSED, RunStatus.IDLE):
            self._announce(f"Cannot resume — run is {status.value}")
            return
        if self._call_feed("resume"):
            if self.store.run.status in (RunStatus.PAUSED, RunStatus.IDLE):
                self.store.set_status(RunStatus.RUNNING)
            self.store.add_log(f"Training resumed at step {self.store.run.step}", "info", source="ui")
            self._announce(f"Resumed at step {self.store.run.step}")
        else:
            self._announce("Resume request was not accepted")
        self._poll_feed()
        self._refresh_all()

    def action_stop_training(self) -> None:
        status = self.store.run.status
        if status.terminal:
            self._announce(f"Run already {status.value}")
            return
        if self._call_feed("stop"):
            if not self.store.run.status.terminal:
                self.store.set_status(RunStatus.STOPPED)
            self.store.add_log(f"Training stopped at step {self.store.run.step}", "warning", source="ui")
            self._announce(f"Stopped at step {self.store.run.step}")
        else:
            self._announce("Stop request was not accepted")
        self._poll_feed()
        self._refresh_all()

    def _load_checkpoint_id(self, checkpoint_id: str) -> None:
        checkpoint = self.store.selected_checkpoint(checkpoint_id)
        label = checkpoint.id if checkpoint is not None else checkpoint_id
        method = getattr(self.feed, "load_checkpoint", None)
        if not callable(method):
            self._announce("Feed does not support loading checkpoints")
            return
        try:
            ok = bool(method(checkpoint_id))
        except Exception as exc:
            self.store.add_log(f"load_checkpoint {label} failed: {exc}", "error", source="ui")
            self._announce(f"Checkpoint load failed — see log")
            self._refresh_all()
            return
        if ok:
            self.store.add_log(f"Loaded checkpoint {label}; press r to resume", "info", source="ui")
            self.store.set_status(RunStatus.PAUSED)
            self._announce(f"Loaded {label} — press r to resume")
        else:
            self.store.add_log(f"Checkpoint {label} could not be loaded", "warning", source="ui")
            self._announce(f"Could not load checkpoint {label}")
        self._refresh_all()

    def action_load_checkpoint(self) -> None:
        try:
            widget = self.query_one("#checkpoints-panel", CheckpointWidget)
        except Exception:
            self._announce("Checkpoint list unavailable")
            return
        checkpoint = widget.selected_checkpoint()
        if checkpoint is None:
            self._announce("No checkpoint selected yet")
            return
        self._load_checkpoint_id(checkpoint.id)

    def _on_checkpoint_activate(self, checkpoint_id: str) -> None:
        self._load_checkpoint_id(checkpoint_id)

    # -- log/chart/theme actions -----------------------------------------
    def action_toggle_follow(self) -> None:
        try:
            log_view = self.query_one("#log-view", LogView)
        except Exception:
            return
        following = log_view.toggle_follow()
        self._announce("Log follow: on" if following else "Log follow: paused (End to resume)")
        self._refresh_all()

    def action_cycle_log_level(self) -> None:
        try:
            log_view = self.query_one("#log-view", LogView)
        except Exception:
            return
        level = log_view.cycle_level()
        self._announce(f"Log level filter: {level.value.upper() if level else 'ALL'}")
        self._refresh_all()

    def action_focus_search(self) -> None:
        try:
            search = self.query_one("#log-search", Input)
            search.focus()
        except Exception:
            return
        self._announce("Type to filter logs — Esc clears, Enter returns to log")

    def action_clear_search(self) -> None:
        try:
            search = self.query_one("#log-search", Input)
            log_view = self.query_one("#log-view", LogView)
        except Exception:
            return
        if search.value:
            search.value = ""
            log_view.set_query("")
            log_view.clear_filter()
            self._announce("Log filter cleared")
        elif log_view.min_level is not None:
            log_view.clear_filter()
            self._announce("Log filters cleared")
        try:
            log_view.focus()
        except Exception:
            pass
        self._refresh_all()

    def action_toggle_scale(self) -> None:
        enabled = not all(bool(chart.log_scale_override) for chart in self._charts)
        for chart in self._charts:
            chart.log_scale_override = enabled
        self._announce(f"Chart scale: {'log' if enabled else 'linear'}")
        self._refresh_all()

    def action_cycle_layer_sort(self) -> None:
        try:
            widget = self.query_one("#layers-panel", LayerTableWidget)
        except Exception:
            return
        widget.cycle_sort()
        self._announce(f"Layer table sorted by {widget.sort_key}")

    def action_cycle_theme(self) -> None:
        theme = next_theme(self.qwan_theme)
        self._apply_theme(theme)
        self._announce(f"Theme: {theme.label}")
        self._refresh_all()

    # -- overlays ---------------------------------------------------------
    def _help_rows(self) -> List[Tuple[str, str]]:
        return [
            ("p", "Pause training (when running)"),
            ("r", "Resume training (when paused)"),
            ("s", "Stop training"),
            ("c / Enter", "Load selected checkpoint (checkpoint list focused)"),
            ("/", "Focus log search filter"),
            ("l", "Cycle log level filter: ALL → INFO → WARNING → ERROR → DEBUG"),
            ("f", "Toggle log follow tail"),
            ("Esc", "Clear log filter / return focus to log"),
            ("↑ ↓ PgUp PgDn", "Scroll log stream or move checkpoint selection"),
            ("m", "Cycle per-layer table sort column"),
            ("g", "Toggle log scale on charts"),
            ("t", "Cycle theme (dark / qwan / light / high contrast)"),
            ("Ctrl+P", "Open command palette"),
            ("?", "Show this help"),
            ("q", "Quit dashboard"),
        ]

    def action_show_help(self) -> None:
        notes = [
            "DEMO DATA runs are generated locally; press p/r/s to exercise controls.",
            "Checkpoint list: Up/Down select, Enter loads via the active feed/controller.",
            "Log search matches message text, source, level, and step number.",
            "Command palette entries are also exposed via app.command_entries() for shell integration.",
        ]
        self.push_screen(
            HelpScreen(
                self._help_rows(),
                title=f"QWAN training dashboard — {self.qwan_theme.label}",
                notes=notes,
            )
        )

    def register_command(self, command: PaletteCommand) -> None:
        """Register an extra command for the in-app palette."""
        self._extra_commands.append(command)

    def command_entries(self) -> List[PaletteCommand]:
        """Return current palette commands (also a hook for A09 shell palette)."""
        theme = self.qwan_theme
        next_name = next_theme(theme).label
        entries: List[PaletteCommand] = [
            PaletteCommand(
                "Pause training",
                self.action_pause_training,
                "Pause the active training run",
                "p",
                ("pause", "hold"),
                "Training",
            ),
            PaletteCommand(
                "Resume training",
                self.action_resume_training,
                "Resume a paused training run",
                "r",
                ("resume", "continue", "start"),
                "Training",
            ),
            PaletteCommand(
                "Stop training",
                self.action_stop_training,
                "Stop the current training run",
                "s",
                ("stop", "halt", "abort"),
                "Training",
            ),
            PaletteCommand(
                "Load selected checkpoint",
                self.action_load_checkpoint,
                "Restore the highlighted checkpoint and pause",
                "c",
                ("checkpoint", "restore", "load"),
                "Checkpoints",
            ),
            PaletteCommand(
                f"Cycle theme → {next_name}",
                self.action_cycle_theme,
                "Switch dashboard colour theme",
                "t",
                ("theme", "light", "dark", "contrast", "color"),
                "View",
            ),
            PaletteCommand(
                "Toggle chart log scale",
                self.action_toggle_scale,
                "Switch live charts between linear and logarithmic y-axis",
                "g",
                ("chart", "log", "scale", "axis"),
                "View",
            ),
            PaletteCommand(
                "Cycle layer table sort",
                self.action_cycle_layer_sort,
                "Sort per-layer metrics by layer/loss/grad/weight/lr",
                "m",
                ("layers", "sort", "table"),
                "View",
            ),
            PaletteCommand(
                "Toggle log follow",
                self.action_toggle_follow,
                "Follow newest log lines or freeze scrolling",
                "f",
                ("logs", "tail", "follow", "scroll"),
                "Logs",
            ),
            PaletteCommand(
                "Cycle log level filter",
                self.action_cycle_log_level,
                "Filter log stream by minimum level",
                "l",
                ("logs", "level", "warning", "error", "debug"),
                "Logs",
            ),
            PaletteCommand(
                "Focus log search",
                self.action_focus_search,
                "Move focus to the log search box",
                "/",
                ("logs", "search", "filter", "find"),
                "Logs",
            ),
            PaletteCommand(
                "Clear log filters",
                self.action_clear_search,
                "Clear log search text and level filter",
                "Esc",
                ("logs", "clear", "reset", "filter"),
                "Logs",
            ),
            PaletteCommand(
                "Show keyboard help",
                self.action_show_help,
                "Display all dashboard keybindings",
                "?",
                ("help", "keys", "shortcuts"),
                "Help",
            ),
            PaletteCommand(
                "Quit dashboard",
                self.action_quit_app,
                "Close the training dashboard (training continues in backend)",
                "q",
                ("quit", "exit", "close"),
                "App",
            ),
        ]
        entries.extend(self._extra_commands)
        return entries

    def action_command_palette(self) -> None:
        self.push_screen(CommandPaletteScreen(self.command_entries(), self.qwan_theme))

    def action_quit_app(self) -> None:
        self.exit()

    # -- test/integration conveniences -----------------------------------
    def feed_poll_now(self) -> int:
        """Force one feed poll + store application; returns event count."""
        try:
            events = list(self.feed.poll() or [])
        except Exception as exc:
            self._fail_feed(f"training feed error: {exc}")
            return 0
        if events:
            self.store.apply_events(events)
            self._refresh_all()
        return len(events)


# ---------------------------------------------------------------------------
# Integration API (A17)
# ---------------------------------------------------------------------------


def create_train_app(
    *,
    config: "RunConfig | Dict[str, Any] | None" = None,
    run_name: Optional[str] = None,
    store: Optional[TrainStore] = None,
    feed: Optional[Any] = None,
    controller: Optional[Any] = None,
    theme: "str | Theme" = "dark",
    poll_interval: float = 0.25,
    demo: Optional[bool] = None,
    demo_steps: Optional[int] = None,
    demo_seed: int = 42,
    steps_per_second: float = 12.0,
    max_points: int = 600,
    extra_commands: Optional[Sequence[PaletteCommand]] = None,
    on_exit: Optional[Callable[[], None]] = None,
) -> TrainTUIApp:
    """Create a ready-to-run :class:`TrainTUIApp` without starting it.

    Parameters
    ----------
    config:
        :class:`RunConfig` (or mapping / argparse namespace) for a demo or
        live run. Ignored for fields already present in a supplied ``store``
        unless explicitly updated.
    run_name:
        Optional override for ``config.run_name``.
    store:
        Pre-built :class:`TrainStore` to share with the caller (advanced use).
    feed:
        Custom :class:`TrainingFeed` implementation. When omitted, a
        :class:`DemoFeed` is used unless ``controller`` is given, in which case
        a :class:`QueueFeed` wraps the controller.
    controller:
        Native trainer control object implementing ``pause()``, ``resume()``,
        ``stop()``, ``load_checkpoint(id)`` (and optionally ``initial_state()``,
        ``poll_events()``/``drain_events()``). Events can be pushed with
        ``app.feed.push(TrainEvent...)`` or returned from ``poll_events()``.
    demo:
        Override the demo/live badge (defaults to ``True`` for ``DemoFeed``).
    demo_steps:
        Convenience override for the demo run length.
    theme:
        Built-in theme name/alias or :class:`Theme` instance.
    poll_interval:
        Seconds between feed polls / dashboard redraws.
    extra_commands:
        Additional :class:`PaletteCommand` entries for the command palette.
    """
    from .feed import DemoFeed, QueueFeed

    cfg = coerce_config(config)
    if run_name:
        cfg = replace(cfg, run_name=str(run_name))
    elif store is not None and config is None:
        cfg = store.run.config

    if feed is None:
        if controller is not None:
            initial = store.run.copy() if store is not None else RunState(config=cfg)
            feed = QueueFeed(controller=controller, initial_state=initial)
        else:
            feed = DemoFeed(
                config=cfg,
                seed=demo_seed,
                steps_per_second=steps_per_second,
                max_steps=demo_steps,
            )

    if store is None:
        state: Optional[RunState] = None
        state_fn = getattr(feed, "initial_state", None)
        if callable(state_fn):
            candidate = state_fn()
            if isinstance(candidate, RunState):
                state = candidate
        if state is None:
            state = RunState(config=cfg)
        store = TrainStore(run=state, series=SeriesStore(max_points=max_points))
    elif config is not None or run_name:
        store.update_config(cfg)

    inferred_demo = isinstance(feed, DemoFeed)
    store.is_demo = inferred_demo if demo is None else bool(demo)

    app = TrainTUIApp(
        store,
        feed,
        theme=theme,
        poll_interval=poll_interval,
        on_exit=on_exit,
    )
    for command in extra_commands or ():
        app.register_command(command)
    return app


def launch_train_tui(
    *,
    config: "RunConfig | Dict[str, Any] | None" = None,
    run_name: Optional[str] = None,
    store: Optional[TrainStore] = None,
    feed: Optional[Any] = None,
    controller: Optional[Any] = None,
    theme: "str | Theme" = "dark",
    poll_interval: float = 0.25,
    demo: Optional[bool] = None,
    demo_steps: Optional[int] = None,
    demo_seed: int = 42,
    steps_per_second: float = 12.0,
    max_points: int = 600,
    extra_commands: Optional[Sequence[PaletteCommand]] = None,
    on_exit: Optional[Callable[[], None]] = None,
) -> Any:
    """Launch the full-screen ``qwan train`` dashboard.

    With no ``feed``/``controller`` this runs the deterministic demo dashboard.
    Native integration::

        from commands.train.tui import TrainEvent, launch_train_tui

        app = create_train_app(controller=trainer, config=run_cfg)
        # other thread:
        app.feed.push(TrainEvent.metric("loss/train", loss, step=step))
        ...
        launch_train_tui(controller=trainer, config=run_cfg)

    Returns the result of ``TrainTUIApp.run()``.
    """
    app = create_train_app(
        config=config,
        run_name=run_name,
        store=store,
        feed=feed,
        controller=controller,
        theme=theme,
        poll_interval=poll_interval,
        demo=demo,
        demo_steps=demo_steps,
        demo_seed=demo_seed,
        steps_per_second=steps_per_second,
        max_points=max_points,
        extra_commands=extra_commands,
        on_exit=on_exit,
    )
    return app.run()


async def launch_train_tui_async(**kwargs: Any) -> Any:
    """Async variant of :func:`launch_train_tui` for embedding in async apps."""
    app = create_train_app(**kwargs)
    return await app.run_async()


__all__ = [
    "TrainTUIApp",
    "create_train_app",
    "launch_train_tui",
    "launch_train_tui_async",
]
