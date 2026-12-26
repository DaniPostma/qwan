"""Textual screen + standalone app for the QWAN Studio graph viewer.

Import is safe even when Textual/Rich are not installed: model, layout,
rendering, and :class:`GraphViewerState` remain usable, while constructing the
screen raises a clear ``RuntimeError``.

Public integration points for A30 (Studio command / shell)
---------------------------------------------------------
``GraphScreen(document=None, *, source=None, state=None, standalone=False,
export_path="qwan-graph-export")``
    A Textual ``Screen``.  Push it inside the Studio app, or focus it directly.
    ``source``/``document`` accept a ``GraphDocument``, a mapping, JSON, model
    spec text, or a path to a ``.qms``/``.json`` file.

``GraphViewerApp(document=None, *, source=None, export_path=...)``
    Minimal standalone ``App`` that pushes ``GraphScreen``.

``run_graph_viewer(document=None, *, source=None)``
    Convenience entry point used by ``python -m studio.graph``.

The screen also exposes ``screen.state``, ``screen.load_document(...)``,
``screen.load_spec(text)``, ``screen.set_mode(mode)``, ``screen.focus_node(id)``
and ``screen.refresh_graph()`` for host integration.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from .state import GraphViewerState

try:  # pragma: no cover - exercised through Textual in real environments
    from textual import events
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal
    from textual.screen import Screen
    from textual.widget import Widget
    from textual.widgets import Input, Static
    from rich.text import Text

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - fallback when optional TUI deps are absent
    TEXTUAL_AVAILABLE = False
    events = None  # type: ignore[assignment]
    App = object  # type: ignore[assignment,misc]
    Screen = object  # type: ignore[assignment,misc]
    Widget = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]
    Horizontal = None  # type: ignore[assignment]
    Input = None  # type: ignore[assignment]
    Static = None  # type: ignore[assignment]
    Text = None  # type: ignore[assignment]


def _event_offset(event: Any) -> tuple[int, int]:
    off = getattr(event, "offset", None)
    if off is not None:
        try:
            return int(off.x), int(off.y)
        except Exception:
            pass
    return int(getattr(event, "x", 0) or 0), int(getattr(event, "y", 0) or 0)


if TEXTUAL_AVAILABLE:

    class GraphCanvasWidget(Widget):
        """Focusable drawing surface; renders the state's current Rich view."""

        can_focus = True

        def __init__(self, owner: "GraphScreen") -> None:
            super().__init__(id="graph-canvas")
            self.owner = owner
            self._dragging = False
            self._drag_moved = False
            self._last_x = 0
            self._last_y = 0
            self._down_x = 0
            self._down_y = 0

        def render(self) -> Any:
            try:
                return self.owner.state.render_rich()
            except Exception as exc:  # keep the TUI alive on render failure
                return Text(f"Graph render error: {exc}", style="bold #ff6b6b")

        def on_resize(self, event: Any) -> None:
            size = getattr(event, "size", None)
            if size is not None:
                self.owner._on_canvas_resize(int(size.width), int(size.height))

        # -- mouse ------------------------------------------------------
        def on_mouse_down(self, event: Any) -> None:
            try:
                self.focus()
            except Exception:
                pass
            x, y = _event_offset(event)
            self._dragging = True
            self._drag_moved = False
            self._last_x = x
            self._last_y = y
            self._down_x = x
            self._down_y = y
            state = self.owner.state
            if getattr(event, "button", 1) == 1 and state.mode == "graph":
                world_x = state.pan_x + x
                world_y = state.pan_y + y
                nid = state.begin_node_at(world_x, world_y)
                if nid is not None:
                    state.focus_node(nid)
                    state.status_message = f"focused {nid}"
                    self.owner._refresh_all()
            event.stop()

        def on_mouse_move(self, event: Any) -> None:
            if not self._dragging:
                return
            x, y = _event_offset(event)
            dx = x - self._last_x
            dy = y - self._last_y
            self._last_x = x
            self._last_y = y
            if dx or dy:
                self._drag_moved = True
                self._down_x = x
                self._down_y = y
                if self.owner.state.mode == "graph":
                    self.owner.state.pan_by(-dx, -dy)
                    self.owner._refresh_all()
            event.stop()

        def on_mouse_up(self, event: Any) -> None:
            self._dragging = False
            self._drag_moved = False
            event.stop()

        def on_mouse_scroll_up(self, event: Any) -> None:
            self.owner._zoom(1.25)
            event.stop()

        def on_mouse_scroll_down(self, event: Any) -> None:
            self.owner._zoom(0.8)
            event.stop()

    class GraphScreen(Screen):
        """Interactive graph viewer screen (embeddable in A30's Studio app)."""

        DEFAULT_CSS = """
        GraphScreen {
            layout: vertical;
            background: #0d1117;
            color: #c9d1d9;
        }
        #graph-header {
            height: 1;
            background: #161b22;
            color: #e6edf3;
            text-style: bold;
            padding: 0 1;
        }
        #graph-body {
            height: 1fr;
        }
        #graph-canvas {
            width: 1fr;
            height: 100%;
            background: #0d1117;
        }
        #graph-sidebar {
            width: 44;
            height: 100%;
            background: #11161d;
            border-left: solid #30363d;
            padding: 0 1;
            overflow-y: auto;
        }
        #graph-search {
            display: none;
            height: 1;
            border: none;
            background: #161b22;
            color: #e6edf3;
            padding: 0 1;
        }
        #graph-status {
            height: 1;
            background: #161b22;
            color: #8b949e;
            padding: 0 1;
        }
        """

        BINDINGS = [
            Binding("q", "quit", "Quit", show=False),
            Binding("escape", "escape", "Close/Clear", show=False),
            Binding("/", "search", "Search", show=False),
            Binding("s", "search", "Search", show=False),
            Binding("n", "next_match", "Next match", show=False),
            Binding("N", "prev_match", "Previous match", show=False),
            Binding("tab", "next_node", "Next node", show=False),
            Binding("shift+tab", "prev_node", "Previous node", show=False),
            Binding("e", "next_edge", "Next edge", show=False),
            Binding("shift+e", "prev_edge", "Previous edge", show=False),
            Binding("space", "select", "Select node", show=False),
            Binding("g", "center_focus", "Center focus", show=False),
            Binding("c", "clear_filters", "Clear filters", show=False),
            Binding("f", "fit", "Fit graph", show=False),
            Binding("0", "reset_zoom", "Reset zoom", show=False),
            Binding("plus", "zoom_in", "Zoom in", show=False),
            Binding("equals", "zoom_in", "Zoom in", show=False),
            Binding("minus", "zoom_out", "Zoom out", show=False),
            Binding("r", "cycle_layout", "Cycle layout", show=False),
            Binding("m", "cycle_mode", "Cycle view mode", show=False),
            Binding("v", "mode_validation", "Validation", show=False),
            Binding("t", "mode_topology", "Topology", show=False),
            Binding("y", "mode_layers", "Layers", show=False),
            Binding("w", "mode_wiring", "Wiring preview", show=False),
            Binding("x", "cycle_export_format", "Export format", show=False),
            Binding("ctrl+s", "save_export", "Save export", show=False),
            # Focus navigation (arrows + vim keys)
            Binding("left", "focus_left", "Focus left", show=False),
            Binding("right", "focus_right", "Focus right", show=False),
            Binding("up", "focus_up", "Focus up", show=False),
            Binding("down", "focus_down", "Focus down", show=False),
            Binding("h", "focus_left", "Focus left", show=False),
            Binding("j", "focus_down", "Focus down", show=False),
            Binding("k", "focus_up", "Focus up", show=False),
            Binding("l", "focus_right", "Focus right", show=False),
            # Pan (shift + arrows / uppercase HJKL)
            Binding("shift+left", "pan_left", "Pan left", show=False),
            Binding("shift+right", "pan_right", "Pan right", show=False),
            Binding("shift+up", "pan_up", "Pan up", show=False),
            Binding("shift+down", "pan_down", "Pan down", show=False),
            Binding("H", "pan_left", "Pan left", show=False),
            Binding("J", "pan_down", "Pan down", show=False),
            Binding("K", "pan_up", "Pan up", show=False),
            Binding("L", "pan_right", "Pan right", show=False),
            Binding("pageup", "pan_up", "Pan up", show=False),
            Binding("pagedown", "pan_down", "Pan down", show=False),
        ]

        def __init__(
            self,
            document: Any = None,
            *,
            source: Any = None,
            state: Optional[GraphViewerState] = None,
            standalone: bool = False,
            export_path: str = "qwan-graph-export",
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.standalone = standalone
            if state is not None:
                self.state = state
                if document is not None or source is not None:
                    self.state.set_document(source if source is not None else document)
            else:
                initial = source if source is not None else document
                self.state = GraphViewerState(initial, export_path=export_path)
            self._search_open = False
            self._did_initial_fit = False
            self._mounted = False

        # -- composition ------------------------------------------------
        def compose(self) -> Any:
            yield Static(self.state.header_text(), id="graph-header")
            with Horizontal(id="graph-body"):
                yield GraphCanvasWidget(self)
                yield Static(self.state.sidebar_text(), id="graph-sidebar")
            yield Input(placeholder="Search nodes, ops, attrs…  (Enter apply · Esc close)", id="graph-search")
            yield Static(self.state.status_text(), id="graph-status")

        def on_mount(self) -> None:
            self._mounted = True
            try:
                canvas = self.query_one("#graph-canvas", GraphCanvasWidget)
                size = getattr(canvas, "size", None)
                if size is not None and int(size.width) > 0 and int(size.height) > 0:
                    self._on_canvas_resize(int(size.width), int(size.height))
                canvas.focus()
            except Exception:
                pass
            self._refresh_all()

        def _on_canvas_resize(self, width: int, height: int) -> None:
            if width <= 0 or height <= 0:
                return
            self.state.set_viewport(width, height)
            if not self._did_initial_fit:
                self._did_initial_fit = True
                self.state.fit()
            self._refresh_all()

        # -- refresh ----------------------------------------------------
        def _refresh_all(self) -> None:
            if not self._mounted:
                return
            try:
                self.query_one("#graph-header", Static).update(self.state.header_text())
                self.query_one("#graph-canvas", GraphCanvasWidget).refresh()
                self.query_one("#graph-sidebar", Static).update(self.state.sidebar_text())
                self.query_one("#graph-status", Static).update(self.state.status_text())
            except Exception:
                pass

        def refresh_graph(self) -> None:
            self.state.relayout()
            self._refresh_all()

        def _notify(self, message: str) -> None:
            self.state.status_message = message
            try:
                self.notify(message, timeout=2)
            except Exception:
                pass
            self._refresh_all()

        def _zoom(self, factor: float) -> None:
            if self.state.mode == "graph":
                self.state.zoom_by(factor)
                self.state.status_message = f"zoom {self.state.zoom:.2f}"
            self._refresh_all()

        # -- host integration API --------------------------------------
        def load_document(self, document: Any) -> None:
            self.state.set_document(document)
            self._did_initial_fit = False
            try:
                canvas = self.query_one("#graph-canvas", GraphCanvasWidget)
                size = getattr(canvas, "size", None)
                if size is not None and int(size.width) > 0:
                    self._on_canvas_resize(int(size.width), int(size.height))
            except Exception:
                pass
            self._refresh_all()

        def load_spec(self, text: str) -> None:
            self.state.load_spec(text)
            self._did_initial_fit = False
            self._refresh_all()

        def set_mode(self, mode: str) -> None:
            self.state.set_mode(mode)
            self._refresh_all()

        def focus_node(self, node_id: str) -> bool:
            ok = self.state.focus_node(node_id, center=True)
            self._refresh_all()
            return ok

        # -- actions: navigation ---------------------------------------
        def _focus_dir(self, direction: str) -> None:
            if self.state.mode != "graph":
                # In list modes arrows move the list selection.
                delta = -1 if direction in ("up", "left") else 1
                self.state.next_node(delta)
            else:
                moved = self.state.move_focus(direction)
                if moved is not None:
                    self.state.ensure_focus_visible()
            self.state.status_message = ""
            self._refresh_all()

        def action_focus_left(self) -> None:
            self._focus_dir("left")

        def action_focus_right(self) -> None:
            self._focus_dir("right")

        def action_focus_up(self) -> None:
            self._focus_dir("up")

        def action_focus_down(self) -> None:
            self._focus_dir("down")

        def action_next_node(self) -> None:
            self.state.next_node(1)
            self._refresh_all()

        def action_prev_node(self) -> None:
            self.state.next_node(-1)
            self._refresh_all()

        def action_next_edge(self) -> None:
            self.state.cycle_edge(1)
            self._refresh_all()

        def action_prev_edge(self) -> None:
            self.state.cycle_edge(-1)
            self._refresh_all()

        def action_select(self) -> None:
            self.state.select_toggle()
            self._refresh_all()

        def action_center_focus(self) -> None:
            self.state.center_on_focus()
            self._refresh_all()

        def action_clear_filters(self) -> None:
            self.state.clear_filters()
            try:
                inp = self.query_one("#graph-search", Input)
                inp.value = ""
            except Exception:
                pass
            self._refresh_all()

        # -- actions: pan / zoom ---------------------------------------
        def _pan(self, dx: int, dy: int) -> None:
            if self.state.mode == "graph":
                self.state.pan_by(dx, dy)
            self._refresh_all()

        def action_pan_left(self) -> None:
            self._pan(-4, 0)

        def action_pan_right(self) -> None:
            self._pan(4, 0)

        def action_pan_up(self) -> None:
            self._pan(0, -2)

        def action_pan_down(self) -> None:
            self._pan(0, 2)

        def action_zoom_in(self) -> None:
            self._zoom(1.25)

        def action_zoom_out(self) -> None:
            self._zoom(0.8)

        def action_fit(self) -> None:
            self.state.fit()
            self._refresh_all()

        def action_reset_zoom(self) -> None:
            self.state.reset_zoom()
            self._refresh_all()

        # -- actions: modes / layout / export --------------------------
        def action_cycle_layout(self) -> None:
            self.state.cycle_rankdir()
            self._refresh_all()

        def action_cycle_mode(self) -> None:
            self.state.cycle_mode(1)
            self._refresh_all()

        def action_mode_validation(self) -> None:
            self.state.set_mode("validation")
            self._refresh_all()

        def action_mode_topology(self) -> None:
            self.state.set_mode("topology")
            self._refresh_all()

        def action_mode_layers(self) -> None:
            self.state.set_mode("layers")
            self._refresh_all()

        def action_mode_wiring(self) -> None:
            self.state.set_mode("wiring")
            self._refresh_all()

        def action_cycle_export_format(self) -> None:
            fmt = self.state.cycle_export_format(1)
            self._notify(f"export format: {fmt}")

        def action_save_export(self) -> None:
            try:
                filename, content = self.state.export_current()
                path = Path(filename)
                path.write_text(content, encoding="utf-8")
                self._notify(f"exported {self.state.current_export_format()} → {path}")
            except Exception as exc:
                self._notify(f"export failed: {exc}")

        # -- actions: search / exit ------------------------------------
        def action_search(self) -> None:
            try:
                inp = self.query_one("#graph-search", Input)
                inp.styles.display = "block"
                inp.value = self.state.search_query
                self._search_open = True
                inp.focus()
                self._refresh_all()
            except Exception:
                pass

        def _close_search(self) -> None:
            self._search_open = False
            try:
                inp = self.query_one("#graph-search", Input)
                inp.styles.display = "none"
            except Exception:
                pass
            try:
                self.query_one("#graph-canvas", GraphCanvasWidget).focus()
            except Exception:
                pass

        def action_escape(self) -> None:
            if self._search_open:
                self._close_search()
                self._refresh_all()
                return
            if self.state.mode != "graph":
                self.state.set_mode("graph")
                self._refresh_all()
                return
            if self.state.focus_edge_id:
                self.state.focus_edge_id = None
                self._refresh_all()
                return
            if self.state.is_filtered():
                self.action_clear_filters()
                return
            if self.state.selected_nodes:
                self.state.clear_selection()
                self._refresh_all()

        def action_next_match(self) -> None:
            self._close_search()
            self.state.next_match(1)
            self._refresh_all()

        def action_prev_match(self) -> None:
            self._close_search()
            self.state.next_match(-1)
            self._refresh_all()

        def on_input_changed(self, event: Any) -> None:
            if not self._search_open:
                return
            self.state.set_search(str(event.value))
            self._refresh_all()

        def on_input_submitted(self, event: Any) -> None:
            self.state.set_search(str(event.value))
            self._close_search()
            if self.state.search_query.strip():
                self.state.next_match(1)
            self._refresh_all()

        def action_quit(self) -> None:
            if self.standalone:
                try:
                    self.app.exit()
                    return
                except Exception:
                    pass
            try:
                self.dismiss(None)
            except Exception:
                try:
                    self.app.pop_screen()
                except Exception:
                    pass

    class GraphViewerApp(App):
        """Standalone Textual application hosting :class:`GraphScreen`."""

        TITLE = "QWAN Studio · Graph"
        CSS = "Screen { background: #0d1117; }"

        def __init__(
            self,
            document: Any = None,
            *,
            source: Any = None,
            export_path: str = "qwan-graph-export",
        ) -> None:
            super().__init__()
            self._document = source if source is not None else document
            self._export_path = export_path

        def on_mount(self) -> None:
            self.push_screen(
                GraphScreen(self._document, standalone=True, export_path=self._export_path)
            )

else:  # pragma: no cover

    class GraphCanvasWidget:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("Textual is required to use GraphCanvasWidget.")

    class GraphScreen:  # type: ignore[no-redef]
        """Placeholder raised when Textual is unavailable."""

        BINDINGS: list[Any] = []

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "Textual is required for the interactive graph screen. "
                "Install textual (and rich) or use GraphViewerState / render_ascii "
                "for non-interactive output."
            )

    class GraphViewerApp:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("Textual is required to run GraphViewerApp.")

        def run(self) -> Any:
            raise RuntimeError("Textual is required to run GraphViewerApp.")


def run_graph_viewer(
    document: Any = None,
    *,
    source: Any = None,
    export_path: str = "qwan-graph-export",
) -> None:
    """Run the standalone graph viewer application."""
    if not TEXTUAL_AVAILABLE:
        raise RuntimeError(
            "Textual is required to run the graph viewer. Use render_ascii / "
            "GraphViewerState for plain text output."
        )
    app = GraphViewerApp(document, source=source, export_path=export_path)
    app.run()


__all__ = [
    "TEXTUAL_AVAILABLE",
    "GraphCanvasWidget",
    "GraphScreen",
    "GraphViewerApp",
    "run_graph_viewer",
]
