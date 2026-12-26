"""Reusable Textual view and standalone app for the project home screen.

Textual imports are optional/lazy: importing this module in an environment
without Textual succeeds and exposes fallback factory helpers.  When Textual is
installed it provides:

* :class:`ProjectHomeView` - embeddable widget for the Studio host (A35).
* :class:`ProjectHomeScreen` - full-screen reusable screen.
* :class:`ProjectHomeApp` - standalone application.
* :func:`create_view` / ``build_view`` / ``make_view`` - host factories.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from .actions import QuickAction
from .models import ProjectSnapshot, human_size
from .render import (
    _esc,
    markup_actions_panel,
    markup_adapters_panel,
    markup_activity_panel,
    markup_config_panel,
    markup_corpus_panel,
    markup_header,
    markup_index_panel,
    markup_jobs_panel,
    markup_logs_panel,
    markup_models_panel,
    markup_preview_panel,
    markup_traces_panel,
)
from .state import ActionOutcome, ProjectViewModel

try:  # optional TUI dependency
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen, Screen
    from textual.widgets import Button, Footer, Header, Input, Static, Tree

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - fallback path
    TEXTUAL_AVAILABLE = False
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]
    ModalScreen = None  # type: ignore[assignment,misc]
    Screen = None  # type: ignore[assignment,misc]


PROJECT_CSS = """
#ph-home {
    height: 1fr;
    width: 1fr;
    layout: vertical;
}
#ph-topbar {
    height: auto;
    padding: 0 1;
    layout: horizontal;
    align-vertical: middle;
}
#ph-title {
    width: 1fr;
    height: auto;
    padding: 0 1 0 0;
}
#ph-search {
    width: 34;
    height: 3;
}
#ph-status {
    height: auto;
    padding: 0 1;
    color: $text-muted;
}
#ph-body {
    height: 1fr;
    layout: horizontal;
}
#ph-left-pane {
    width: 36;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#ph-pane-title {
    height: auto;
    text-style: bold;
    color: $text-muted;
    padding: 0 0 1 0;
}
#ph-file-filter {
    height: 3;
    margin-bottom: 1;
}
#ph-tree {
    height: 1fr;
}
#ph-preview {
    height: 12;
    border-top: solid $boost;
    padding: 1 0 0 0;
    overflow-y: auto;
}
#ph-center-pane {
    width: 1fr;
    height: 1fr;
    padding: 0 1;
}
.ph-panel {
    height: auto;
    border: round $boost;
    padding: 0 1;
    margin-bottom: 1;
}
#ph-right-pane {
    width: 30;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#ph-actions-title {
    height: auto;
    text-style: bold;
    color: $text-muted;
    padding: 0 0 1 0;
}
.ph-action-btn {
    width: 1fr;
    height: 3;
    margin-bottom: 1;
}
#ph-drawer {
    display: none;
    height: 38%;
    border-top: thick $primary;
    padding: 0 1;
    overflow-y: auto;
}
#ph-drawer.ph-drawer-visible {
    display: block;
}
ModalScreen {
    align: center middle;
}
.ph-dialog {
    width: 72;
    height: auto;
    max-height: 90%;
    border: round $primary;
    background: $surface;
    padding: 1 2;
}
.ph-dialog-title {
    text-style: bold;
    height: auto;
    margin-bottom: 1;
}
.ph-dialog-hint {
    height: auto;
    color: $text-muted;
    margin-top: 1;
}
.ph-dialog-error {
    height: auto;
    color: $error;
    margin-top: 1;
}
.ph-dialog-actions {
    height: auto;
    layout: horizontal;
    align-horizontal: right;
    margin-top: 1;
}
"""


if TEXTUAL_AVAILABLE:

    class ActionPromptScreen(ModalScreen):
        """Small modal prompting for one quick-action input value."""

        DEFAULT_CSS = PROJECT_CSS
        BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

        def __init__(
            self,
            title: str,
            prompt: str,
            placeholder: str = "",
            default: str = "",
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.dialog_title = title
            self.dialog_prompt = prompt
            self.placeholder = placeholder
            self.default = default

        def compose(self) -> ComposeResult:
            with Vertical(classes="ph-dialog"):
                yield Static(self.dialog_title, classes="ph-dialog-title")
                yield Static(self.dialog_prompt)
                yield Input(
                    value=self.default,
                    placeholder=self.placeholder,
                    id="ph-prompt-input",
                )
                yield Static("", id="ph-prompt-error", classes="ph-dialog-error")
                with Horizontal(classes="ph-dialog-actions"):
                    yield Button("Cancel", id="ph-prompt-cancel")
                    yield Button("OK", id="ph-prompt-ok")

        def on_mount(self) -> None:
            try:
                input_widget = self.query_one("#ph-prompt-input", Input)
                input_widget.focus()
                input_widget.cursor_position = len(self.default)
            except Exception:
                pass

        def _submit(self) -> None:
            try:
                value = self.query_one("#ph-prompt-input", Input).value.strip()
            except Exception:
                value = ""
            if not value:
                try:
                    self.query_one("#ph-prompt-error", Static).update("Enter a value first.")
                except Exception:
                    pass
                return
            self.dismiss(value)

        def on_input_submitted(self, event: Any) -> None:
            event.stop()
            self._submit()

        def on_button_pressed(self, event: Any) -> None:
            button_id = getattr(getattr(event, "button", None), "id", "") or ""
            event.stop()
            if button_id == "ph-prompt-cancel":
                self.dismiss(None)
            elif button_id == "ph-prompt-ok":
                self._submit()

        def action_cancel(self) -> None:
            self.dismiss(None)


    class ProjectHomeView(Vertical):
        """Embeddable project home view widget with live panels and actions."""

        DEFAULT_CSS = PROJECT_CSS
        BINDINGS = [
            Binding("r", "refresh", "Refresh"),
            Binding("n", "new_model", "New model"),
            Binding("i", "import_model", "Import"),
            Binding("b", "compile", "Compile"),
            Binding("u", "run", "Run"),
            Binding("t", "train", "Train"),
            Binding("x", "reindex", "Reindex"),
            Binding("s", "settings", "Settings"),
            Binding("e", "edit_config", "Edit config"),
            Binding("o", "terminal", "Terminal"),
            Binding("l", "logs", "Logs"),
            Binding("ctrl+f", "search", "Search"),
            Binding("escape", "close_drawer", "Close", show=False),
        ]

        def __init__(
            self,
            model: Optional[ProjectViewModel] = None,
            *,
            context: Any = None,
            root: Optional[str | Path] = None,
            start: Optional[str | Path] = None,
            workspace: Optional[str | Path] = None,
            auto_watch: bool = True,
            poll_interval: float = 2.0,
            **kwargs: Any,
        ) -> None:
            kwargs.setdefault("id", "ph-home")
            super().__init__(**kwargs)
            self.context = context
            self._owns_model = model is None
            if model is None:
                root_value = root if root is not None else workspace
                if root_value is None and context is not None:
                    workspace_attr = getattr(context, "workspace", None)
                    if workspace_attr:
                        root_value = workspace_attr
                model = ProjectViewModel(
                    root_value,
                    start=start if root_value is None else None,
                    auto_watch=auto_watch,
                    poll_interval=poll_interval,
                )
            self.model = model
            self._listeners_registered = False
            self._unsubscribers: list[Callable[[], None]] = []
            self._timer: Any = None
            self._filter_text = ""
            self._drawer_kind = ""
            self._main_thread_id = threading.get_ident()
            self._mounted = False

        # -- composition -------------------------------------------------
        def compose(self) -> ComposeResult:
            with Horizontal(id="ph-topbar"):
                yield Static(markup_header(self.model.snapshot), id="ph-title")
                yield Input(
                    placeholder="Filter files and actions... (Ctrl+F)",
                    id="ph-search",
                )
            yield Static("", id="ph-status")
            with Horizontal(id="ph-body"):
                with Vertical(id="ph-left-pane"):
                    yield Static("Project files", id="ph-pane-title")
                    yield Input(placeholder="Filter filetree...", id="ph-file-filter")
                    yield Tree("Project", id="ph-tree")
                    yield Static("", id="ph-preview")
                with VerticalScroll(id="ph-center-pane"):
                    yield Static("", id="ph-overview", classes="ph-panel")
                    yield Static("", id="ph-config", classes="ph-panel")
                    yield Static("", id="ph-corpus", classes="ph-panel")
                    yield Static("", id="ph-models", classes="ph-panel")
                    yield Static("", id="ph-adapters", classes="ph-panel")
                    yield Static("", id="ph-traces", classes="ph-panel")
                    yield Static("", id="ph-index", classes="ph-panel")
                    yield Static("", id="ph-jobs", classes="ph-panel")
                    yield Static("", id="ph-activity", classes="ph-panel")
                with VerticalScroll(id="ph-right-pane"):
                    yield Static("Quick actions", id="ph-actions-title")
                    for action in self.model.actions:
                        shortcut = f" ({action.shortcut})" if action.shortcut else ""
                        yield Button(
                            f"{action.label}{shortcut}",
                            id=f"ph-action-{action.id}",
                            classes="ph-action-btn",
                        )
                    yield Static(
                        "[dim]Actions run documented qwan CLI contracts in the "
                        "project root. Key: r refresh, ? help via footer.[/dim]",
                        id="ph-actions-hint",
                    )
            yield Static("", id="ph-drawer")

        # -- lifecycle ---------------------------------------------------
        def on_mount(self) -> None:
            self._mounted = True
            self._main_thread_id = threading.get_ident()
            self._register_listeners()
            self._rebuild_tree()
            self._update_panels()
            self._update_action_buttons()
            self._update_status(self.model.status_message, self.model.status_tone)
            if self.model.auto_watch:
                try:
                    self._timer = self.set_interval(
                        max(0.5, self.model.poll_interval),
                        self._tick,
                    )
                except Exception:
                    self._timer = None

        def on_unmount(self) -> None:
            self._mounted = False
            if self._timer is not None:
                try:
                    self._timer.stop()
                except Exception:
                    pass
                self._timer = None
            for unsubscribe in list(self._unsubscribers):
                try:
                    unsubscribe()
                except Exception:
                    pass
            self._unsubscribers.clear()
            self._listeners_registered = False
            if self._owns_model:
                try:
                    self.model.close()
                except Exception:
                    pass

        def _register_listeners(self) -> None:
            if self._listeners_registered:
                return
            self._listeners_registered = True
            self._unsubscribers.append(self.model.add_snapshot_listener(self._on_snapshot))
            self._unsubscribers.append(self.model.add_status_listener(self._on_status))
            self._unsubscribers.append(self.model.add_request_listener(self._on_request))
            self._unsubscribers.append(self.model.add_activity_listener(self._on_activity))

        def _from_any_thread(self, callback: Callable[..., Any], *args: Any) -> Any:
            if threading.get_ident() == self._main_thread_id:
                try:
                    return callback(*args)
                except Exception:
                    return None
            try:
                app = self.app
                call_from_thread = getattr(app, "call_from_thread", None)
                if callable(call_from_thread):
                    return call_from_thread(callback, *args)
            except Exception:
                pass
            return None

        # -- model listener callbacks ------------------------------------
        def _on_snapshot(self, snapshot: ProjectSnapshot) -> None:
            self._from_any_thread(self._apply_snapshot, snapshot)

        def _apply_snapshot(self, snapshot: ProjectSnapshot) -> None:
            if not self._mounted:
                return
            self._rebuild_tree()
            self._update_panels()
            self._update_action_buttons()

        def _on_status(self, message: str, tone: str) -> None:
            self._from_any_thread(self._update_status, message, tone)

        def _on_activity(self, activity: Sequence[Any]) -> None:
            self._from_any_thread(self._update_panels)

        def _on_request(self, kind: str, payload: dict[str, Any]) -> bool:
            if kind == "logs":
                path = str(payload.get("path") or "")
                text = str(payload.get("text") or "")
                self._from_any_thread(
                    self._show_drawer,
                    "logs",
                    markup_logs_panel(text, path=path),
                )
                return True
            if kind == "terminal":
                cwd = str(payload.get("cwd") or self.model.root)
                jobs = payload.get("jobs") or []
                lines = [f"[bold]Terminal[/bold]  [dim]cwd: {_esc(cwd)}[/dim]", ""]
                if jobs:
                    lines.append("Recent jobs / commands:")
                    for job in jobs:
                        if isinstance(job, dict):
                            command = job.get("command") or []
                            label = job.get("label") or job.get("id") or ""
                            status = job.get("status") or ""
                            cmd_text = " ".join(str(part) for part in command) if isinstance(command, list) else str(command)
                            lines.append(
                                f"  [{_esc(status)}] {_esc(label)}  [dim]$ {_esc(cmd_text)}[/dim]"
                            )
                else:
                    lines.append("[dim]No jobs yet. Use a quick action to launch one.[/dim]")
                lines.append("")
                lines.append(
                    "[dim]Command output is also written to .qwan/logs/*.log; "
                    "press l for logs and Esc to close this drawer.[/dim]"
                )
                self._from_any_thread(self._show_drawer, "terminal", "\n".join(lines))
                return True
            if kind == "config":
                content = markup_config_panel(self.model.snapshot, max_fields=24)
                content += (
                    "\n\n[dim]Edit examples: "
                    "project.identity.name = \"demo\"  |  -project.description to unset. "
                    "Press e to edit and Esc to close.[/dim]"
                )
                self._from_any_thread(self._show_drawer, "config", content)
                return True
            if kind == "navigate":
                rel = self._rel_from_payload(payload)
                if rel:
                    self._from_any_thread(self._select_tree_path, rel)
                return True
            if kind == "settings":
                handler = getattr(self.context, "open_tab", None) if self.context is not None else None
                if callable(handler):
                    self._from_any_thread(handler, "settings")
                    return True
                request = getattr(self.context, "request_view", None) if self.context is not None else None
                if callable(request):
                    self._from_any_thread(request, kind, payload)
                    return True
                return False
            if kind == "run_command":
                if self.context is not None:
                    for name in ("run_command", "handle_command", "run_action"):
                        handler = getattr(self.context, name, None)
                        if callable(handler):
                            self._from_any_thread(handler, payload)
                            return True
                    request = getattr(self.context, "request_view", None)
                    if callable(request):
                        self._from_any_thread(request, kind, payload)
                        return True
                return False
            request = getattr(self.context, "request_view", None) if self.context is not None else None
            if callable(request):
                self._from_any_thread(request, kind, payload)
                return True
            return False

        def _rel_from_payload(self, payload: dict[str, Any]) -> str:
            value = str(payload.get("path") or payload.get("target") or "")
            if not value:
                return ""
            candidate = Path(value).expanduser()
            if candidate.is_absolute():
                try:
                    return candidate.resolve().relative_to(Path(self.model.root).resolve()).as_posix()
                except (OSError, ValueError):
                    return str(value)
            return candidate.as_posix()

        # -- periodic polling --------------------------------------------
        def _tick(self) -> None:
            if not self._mounted:
                return
            try:
                self.model.poll_watcher()
            except Exception as exc:
                self._update_status(f"Watcher error: {exc}", "error")
                return
            self._update_panels()

        # -- panel updates -----------------------------------------------
        def _query_update(self, selector: str, markup: str) -> None:
            try:
                self.query_one(selector, Static).update(markup)
            except Exception:
                pass

        def _update_panels(self) -> None:
            if not self._mounted:
                return
            snapshot = self.model.snapshot
            activity = self.model.recent_activity()
            live_jobs = self.model.runner.latest_jobs() if self.model._runner is not None else ()
            self._query_update("#ph-title", markup_header(snapshot))
            self._query_update("#ph-overview", markup_header(snapshot))
            self._query_update("#ph-config", markup_config_panel(snapshot))
            self._query_update("#ph-corpus", markup_corpus_panel(snapshot))
            self._query_update("#ph-models", markup_models_panel(snapshot))
            self._query_update("#ph-adapters", markup_adapters_panel(snapshot))
            self._query_update("#ph-traces", markup_traces_panel(snapshot))
            self._query_update("#ph-index", markup_index_panel(snapshot.index))
            self._query_update("#ph-jobs", markup_jobs_panel(snapshot, live_jobs=live_jobs))
            self._query_update("#ph-activity", markup_activity_panel(activity))

        def _update_status(self, message: str, tone: str = "info") -> None:
            style = {
                "error": "red",
                "warning": "yellow",
                "success": "green",
                "info": "dim",
            }.get(tone, "dim")
            text = _esc(message) if message else "Ready"
            self._query_update("#ph-status", f"[{style}]{text}[/{style}]")

        def _update_action_buttons(self) -> None:
            actions = {action.id: action for action in self.model.actions}
            try:
                buttons = list(self.query(".ph-action-btn"))
            except Exception:
                buttons = []
            query = self._filter_text.strip().casefold()
            for button in buttons:
                button_id = getattr(button, "id", "") or ""
                if not button_id.startswith("ph-action-"):
                    continue
                action_id = button_id[len("ph-action-") :]
                action = actions.get(action_id)
                if action is None:
                    continue
                visible = True
                if query:
                    haystack = " ".join(
                        (action.id, action.label, action.description, action.cli_hint, action.category)
                    ).casefold()
                    visible = query in haystack
                try:
                    button.styles.display = "block" if visible else "none"
                except Exception:
                    pass
                try:
                    button.disabled = not action.enabled
                except Exception:
                    pass

        # -- filetree ----------------------------------------------------
        def _filtered_nodes(self, nodes: Sequence[Any], query: str) -> list[Any]:
            if not query:
                return list(nodes)
            result: list[Any] = []
            for node in nodes:
                name_match = query in node.name.casefold() or query in node.rel_path.casefold()
                if node.is_dir:
                    children = self._filtered_nodes(node.children, query)
                    if name_match or children:
                        result.append(_FilteredNode(node, children))
                elif name_match:
                    result.append(node)
            return result

        def _rebuild_tree(self) -> None:
            if not self._mounted:
                return
            try:
                tree = self.query_one("#ph-tree", Tree)
            except Exception:
                return
            snapshot = self.model.snapshot
            query = self._filter_text.strip().casefold()
            try:
                tree.clear()
            except Exception:
                pass
            try:
                tree.root.label = snapshot.name or snapshot.root
            except Exception:
                try:
                    tree.root.set_label(snapshot.name or snapshot.root)
                except Exception:
                    pass
            nodes = self._filtered_nodes(snapshot.filetree, query)
            if not nodes:
                try:
                    tree.root.add("[dim](no files match)[/dim]", data="")
                except Exception:
                    pass
            else:
                self._populate_tree_children(tree.root, nodes)
            try:
                tree.root.expand()
            except Exception:
                pass

        def _populate_tree_children(self, parent: Any, nodes: Sequence[Any]) -> None:
            for item in nodes:
                node = getattr(item, "node", item)
                children = getattr(item, "children", None)
                if children is None:
                    children = list(node.children) if node.is_dir else []
                if node.is_dir:
                    label = f"[bold cyan]{_esc(node.name)}/[/bold cyan]"
                    data = node.rel_path
                else:
                    label = f"{_esc(node.name)} [dim]{human_size(node.size)}[/dim]"
                    data = node.rel_path
                try:
                    child = parent.add(label, data=data, expand=False)
                except Exception:
                    continue
                if children:
                    self._populate_tree_children(child, children)

        def _select_tree_path(self, rel_path: str) -> bool:
            target = rel_path.strip("./")
            if not target:
                return False
            try:
                tree = self.query_one("#ph-tree", Tree)
            except Exception:
                return False

            def search(node: Any) -> Any:
                for child in getattr(node, "children", []):
                    data = getattr(child, "data", None)
                    if data == target:
                        return child
                    found = search(child)
                    if found is not None:
                        return found
                return None

            try:
                root = tree.root
                for child in getattr(root, "children", []):
                    data = getattr(child, "data", None)
                    if data == target or str(data or "").startswith(target + "/"):
                        try:
                            tree.select_node(child)
                        except Exception:
                            pass
                        try:
                            child.expand()
                        except Exception:
                            pass
                        self._show_preview(target)
                        return True
                found = search(root)
                if found is not None:
                    try:
                        tree.select_node(found)
                    except Exception:
                        pass
                    self._show_preview(target)
                    return True
            except Exception:
                pass
            return False

        def _show_preview(self, rel_path: str) -> None:
            if not rel_path:
                return
            self.model.select_path(rel_path)
            preview = self.model.file_preview(rel_path)
            self._query_update("#ph-preview", markup_preview_panel(preview, rel_path=rel_path))

        # -- action execution --------------------------------------------
        def _launch_action(self, action_id: str, value: str = "") -> None:
            coro: Any = None
            try:
                coro = self._execute_action_async(action_id, value)
                self.run_worker(coro, group="ph-action", exclusive=False)
            except Exception:
                if coro is not None:
                    try:
                        coro.close()
                    except Exception:
                        pass
                outcome = self.model.execute_action(action_id, value)
                self._after_action(outcome)

        async def _execute_action_async(self, action_id: str, value: str) -> None:
            try:
                outcome = await asyncio.to_thread(
                    self.model.execute_action,
                    action_id,
                    value,
                )
            except Exception as exc:
                self._update_status(f"Action {action_id} failed: {exc}", "error")
                return
            self._after_action(outcome)

        def _after_action(self, outcome: ActionOutcome) -> None:
            if not self._mounted:
                return
            self._update_status(outcome.message, "info" if outcome.ok else "error")
            self._notify(outcome.message, "info" if outcome.ok else "error")
            self._update_panels()
            self._update_action_buttons()
            if outcome.kind == "view" and outcome.target == "logs":
                action = outcome.action
                self._show_drawer(
                    "logs",
                    markup_logs_panel(outcome.preview, path=action.path),
                )
            elif outcome.kind == "command" and outcome.job is not None:
                job = outcome.job
                lines = [
                    f"[bold]Job {_esc(job.id)}[/bold]  status [cyan]{_esc(job.status)}[/cyan]",
                    f"[dim]cwd: {_esc(self.model.root)}[/dim]",
                    "",
                    f"$ {' '.join(job.command)}" if job.command else "",
                ]
                if job.message:
                    lines.append(f"[dim]{_esc(job.message)}[/dim]")
                self._show_drawer("terminal", "\n".join(lines))

        def _open_prompt(self, action_id: str, action: QuickAction) -> None:
            title = action.label
            prompt = action.prompt or f"{action.label} value"
            try:
                screen = ActionPromptScreen(
                    title,
                    prompt,
                    placeholder=action.placeholder,
                    default=action.default_input,
                )
                self.app.push_screen(
                    screen,
                    callback=lambda result: self._handle_prompt_result(action_id, result),
                )
            except Exception as exc:
                self._update_status(f"Could not open prompt: {exc}", "error")

        def _handle_prompt_result(self, action_id: str, result: Any) -> None:
            if result is None:
                return
            value = str(result).strip()
            if not value:
                return
            if action_id == "edit_config":
                self._launch_action("edit_config", value)
            else:
                self._launch_action(action_id, value)

        def trigger_action(self, action_id: str) -> None:
            action = self.model.action(action_id)
            if action is None:
                self._update_status(f"Unknown action: {action_id}", "error")
                return
            if not action.enabled:
                self._update_status(action.reason or f"{action.label} is disabled", "warning")
                return
            if action.requires_input:
                self._open_prompt(action_id, action)
                return
            self._launch_action(action_id, "")

        def _notify(self, message: str, tone: str = "info") -> None:
            def deliver() -> None:
                if self.context is not None:
                    notify = getattr(self.context, "notify", None)
                    if callable(notify):
                        try:
                            notify(message, tone)
                            return
                        except Exception:
                            pass
                try:
                    app = self.app
                    severity = {
                        "error": "error",
                        "warning": "warning",
                        "success": "information",
                    }.get(tone, "information")
                    app.notify(message, severity=severity, timeout=4)
                except Exception:
                    pass

            self._from_any_thread(deliver)

        def _show_drawer(self, kind: str, markup: str) -> None:
            self._drawer_kind = kind
            try:
                drawer = self.query_one("#ph-drawer", Static)
                drawer.update(markup)
                drawer.add_class("ph-drawer-visible")
                drawer.styles.display = "block"
            except Exception:
                pass

        def close_drawer(self) -> None:
            self._drawer_kind = ""
            try:
                drawer = self.query_one("#ph-drawer", Static)
                drawer.remove_class("ph-drawer-visible")
                drawer.styles.display = "none"
            except Exception:
                pass

        # -- event handlers ----------------------------------------------
        async def on_tree_node_selected(self, event: Any) -> None:
            node = getattr(event, "node", None)
            data = getattr(node, "data", None)
            if not isinstance(data, str) or not data:
                return
            event.stop()
            self._show_preview(data)

        def on_input_changed(self, event: Any) -> None:
            input_widget = getattr(event, "input", None)
            input_id = getattr(input_widget, "id", "") or ""
            if input_id not in ("ph-search", "ph-file-filter"):
                return
            event.stop()
            self._filter_text = str(getattr(input_widget, "value", "") or "")
            try:
                filter_input = self.query_one("#ph-file-filter", Input)
                if input_id == "ph-search" and filter_input.value != self._filter_text:
                    filter_input.value = self._filter_text
            except Exception:
                pass
            try:
                search_input = self.query_one("#ph-search", Input)
                if input_id == "ph-file-filter" and search_input.value != self._filter_text:
                    search_input.value = self._filter_text
            except Exception:
                pass
            self._rebuild_tree()
            self._update_action_buttons()

        def on_input_submitted(self, event: Any) -> None:
            input_id = getattr(getattr(event, "input", None), "id", "") or ""
            if input_id == "ph-search":
                event.stop()
                value = self._filter_text.strip()
                if value:
                    self._select_tree_path(value)

        async def on_button_pressed(self, event: Any) -> None:
            button = getattr(event, "button", None)
            button_id = getattr(button, "id", "") or ""
            if not button_id.startswith("ph-action-"):
                return
            event.stop()
            action_id = button_id[len("ph-action-") :]
            self.trigger_action(action_id)

        # -- bindings / actions ------------------------------------------
        def action_refresh(self) -> None:
            self._launch_action("refresh")

        def action_new_model(self) -> None:
            self.trigger_action("new_model")

        def action_import_model(self) -> None:
            self.trigger_action("import_model")

        def action_compile(self) -> None:
            self.trigger_action("compile")

        def action_run(self) -> None:
            self.trigger_action("run")

        def action_train(self) -> None:
            self.trigger_action("train")

        def action_reindex(self) -> None:
            self.trigger_action("reindex")

        def action_settings(self) -> None:
            self.trigger_action("open_settings")

        def action_edit_config(self) -> None:
            self.trigger_action("edit_config")

        def action_terminal(self) -> None:
            self.trigger_action("open_terminal")

        def action_logs(self) -> None:
            self.trigger_action("open_logs")

        def action_search(self) -> None:
            self.focus_search()

        def focus_search(self) -> None:
            try:
                self.query_one("#ph-search", Input).focus()
            except Exception:
                pass

        def action_close_drawer(self) -> None:
            self.close_drawer()

        # -- host integration --------------------------------------------
        def refresh_data(self) -> None:
            """Called by the Studio host when the workspace/model changes."""

            if not self._mounted:
                return
            try:
                self.model.refresh(reason="host")
            except Exception as exc:
                self._update_status(f"Refresh failed: {exc}", "error")


    class _FilteredNode:
        """Lightweight wrapper pairing a FileNode with filtered children."""

        def __init__(self, node: Any, children: Sequence[Any]) -> None:
            self.node = node
            self.children = list(children)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.node, name)


    class ProjectHomeScreen(Screen):
        """Full-screen reusable project home screen with header/footer chrome."""

        DEFAULT_CSS = PROJECT_CSS
        BINDINGS = [Binding("q", "quit_app", "Quit")]

        def __init__(
            self,
            model: Optional[ProjectViewModel] = None,
            *,
            context: Any = None,
            root: Optional[str | Path] = None,
            start: Optional[str | Path] = None,
            workspace: Optional[str | Path] = None,
            show_chrome: bool = True,
            auto_watch: bool = True,
            poll_interval: float = 2.0,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.context = context
            self.show_chrome = show_chrome
            if model is None:
                root_value = root if root is not None else workspace
                if root_value is None and context is not None:
                    workspace_attr = getattr(context, "workspace", None)
                    if workspace_attr:
                        root_value = workspace_attr
                model = ProjectViewModel(
                    root_value,
                    start=start if root_value is None else None,
                    auto_watch=auto_watch,
                    poll_interval=poll_interval,
                )
            self.model = model
            self.view = ProjectHomeView(model=model, context=context)

        def compose(self) -> ComposeResult:
            if self.show_chrome:
                yield Header(show_clock=False)
            yield self.view
            if self.show_chrome:
                yield Footer()

        def on_mount(self) -> None:
            try:
                if self.show_chrome:
                    self.title = "QWAN Studio Project"
                    snapshot = self.model.snapshot
                    self.sub_title = snapshot.name or snapshot.root
            except Exception:
                pass

        def action_quit_app(self) -> None:
            try:
                self.app.exit()
            except Exception:
                pass

        def action_refresh(self) -> None:
            self.view.action_refresh()


    class ProjectHomeApp(App):
        """Standalone Textual application hosting the project home screen."""

        TITLE = "QWAN Studio - Project"
        CSS = PROJECT_CSS
        is_standalone_project = True

        def __init__(
            self,
            model: Optional[ProjectViewModel] = None,
            *,
            context: Any = None,
            root: Optional[str | Path] = None,
            start: Optional[str | Path] = None,
            workspace: Optional[str | Path] = None,
            auto_watch: bool = True,
            poll_interval: float = 2.0,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.model = model
            self.context = context
            self.root_path = root
            self.start = start
            self.workspace = workspace
            self.auto_watch = auto_watch
            self.poll_interval = poll_interval
            self.screen_instance: Optional[ProjectHomeScreen] = None

        def on_mount(self) -> None:
            screen = ProjectHomeScreen(
                self.model,
                context=self.context,
                root=self.root_path,
                start=self.start,
                workspace=self.workspace,
                auto_watch=self.auto_watch,
                poll_interval=self.poll_interval,
            )
            self.model = screen.model
            self.screen_instance = screen
            self.push_screen(screen)


    def run_standalone(**kwargs: Any) -> Any:
        """Create and run the standalone project home app."""

        app = ProjectHomeApp(**kwargs)
        app.run()
        return app


    def create_view(
        context: Any = None,
        model: Optional[ProjectViewModel] = None,
        root: Optional[str | Path] = None,
        **kwargs: Any,
    ) -> ProjectHomeView:
        """Factory consumed by the Studio host optional view loader."""

        return ProjectHomeView(model=model, context=context, root=root, **kwargs)


    def build_view(
        context: Any = None,
        model: Optional[ProjectViewModel] = None,
        root: Optional[str | Path] = None,
        **kwargs: Any,
    ) -> ProjectHomeView:
        return create_view(context=context, model=model, root=root, **kwargs)


    def make_view(
        context: Any = None,
        model: Optional[ProjectViewModel] = None,
        root: Optional[str | Path] = None,
        **kwargs: Any,
    ) -> ProjectHomeView:
        return create_view(context=context, model=model, root=root, **kwargs)


    def create_studio_view(
        context: Any = None,
        model: Optional[ProjectViewModel] = None,
        root: Optional[str | Path] = None,
        **kwargs: Any,
    ) -> ProjectHomeView:
        return create_view(context=context, model=model, root=root, **kwargs)


    StudioView = ProjectHomeView
    studio_view = ProjectHomeView

else:  # pragma: no cover - Textual unavailable

    def create_view(
        context: Any = None,
        model: Any = None,
        root: Any = None,
        **kwargs: Any,
    ) -> Any:
        raise RuntimeError(
            "Textual is required for the interactive project view; "
            "use render_project_plain() or the --plain/--json mode instead."
        )

    build_view = create_view
    make_view = create_view
    create_studio_view = create_view
    ProjectHomeView = None  # type: ignore[assignment,misc]
    ProjectHomeScreen = None  # type: ignore[assignment,misc]
    ProjectHomeApp = None  # type: ignore[assignment,misc]
    ActionPromptScreen = None  # type: ignore[assignment,misc]
    StudioView = None  # type: ignore[assignment,misc]
    studio_view = None  # type: ignore[assignment,misc]

    def run_standalone(**kwargs: Any) -> Any:
        raise RuntimeError("Textual is required to run the standalone project app")


__all__ = [
    "ActionPromptScreen",
    "PROJECT_CSS",
    "ProjectHomeApp",
    "ProjectHomeScreen",
    "ProjectHomeView",
    "StudioView",
    "TEXTUAL_AVAILABLE",
    "build_view",
    "create_studio_view",
    "create_view",
    "make_view",
    "run_standalone",
    "studio_view",
]
