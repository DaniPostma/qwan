"""Studio view host, built-in Home/Settings views and integration loader.

Optional view packages (A31-A34) live under ``cli/src/studio/`` and are loaded
lazily. Supported integration contracts for an optional module:

* ``mount(host, context)`` (sync or async) populates ``host`` and optionally
  returns a widget; or
* a factory ``create_view(context)`` / ``build_view(context)`` /
  ``make_view(context)`` returning a Textual widget; or
* a Textual widget class exported as ``StudioView`` / ``<Name>View``.

When a module is not installed the host renders a clear "module not yet
installed" card with the expected path and the module link instead of fake
content. If a module exists but fails to import or exposes no supported entry
point, an explicit error card with the failure is shown.
"""
from __future__ import annotations

import importlib
import inspect
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widget import Widget
from textual.widgets import Button, ListView, ListItem, Static

from rich.markup import escape

from .constants import MAX_RECENT, TABS, TAB_DESCRIPTIONS, TAB_LABELS, TAB_SHORTCUTS
from .discovery import (
    VIEW_SPECS,
    ViewSpec,
    discover_models,
    discover_modules,
    find_view_module,
    module_display_path,
    repo_root,
    src_root,
)
from .state import RecentEntry, StudioStateStore


# ---------------------------------------------------------------------------
# Context handed to optional views
# ---------------------------------------------------------------------------
@dataclass
class StudioContext:
    app: Any
    store: StudioStateStore
    tab: str
    workspace: Path

    @property
    def state(self):
        return self.store.state

    @property
    def theme(self) -> str:
        return self.store.state.theme

    @property
    def model(self) -> str | None:
        return self.store.state.model

    @property
    def recent(self) -> list[RecentEntry]:
        return list(self.store.state.recent)

    def notify(self, message: str, tone: str = "info") -> None:
        self.app.studio_toast(message, tone)

    def set_status(self, message: str, tone: str = "info") -> None:
        self.app.set_studio_status(message, tone)

    def open_tab(self, tab: str) -> None:
        self.app.action_show_tab(tab)

    def set_theme(self, theme: str) -> None:
        self.app.set_theme(theme)

    def add_recent(self, path: str, title: str | None = None, kind: str = "file") -> None:
        self.store.add_recent(path, title=title, kind=kind, tab=self.tab)
        self.app.refresh_views()

    def refresh(self) -> None:
        self.app.refresh_views()

    def as_dict(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "store": self.store,
            "state": self.store.state,
            "tab": self.tab,
            "workspace": str(self.workspace),
            "theme": self.theme,
            "model": self.model,
            "recent": [entry.to_dict() for entry in self.store.state.recent],
            "notify": self.notify,
            "set_status": self.set_status,
            "open_tab": self.open_tab,
            "set_theme": self.set_theme,
            "add_recent": self.add_recent,
            "refresh": self.refresh,
        }


# ---------------------------------------------------------------------------
# Small display helpers
# ---------------------------------------------------------------------------
def _human_size(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{size} B"


def _short_path(path: str, workspace: Path | None = None) -> str:
    if not path:
        return ""
    p = Path(path)
    if workspace is not None:
        try:
            return str(p.relative_to(workspace))
        except (ValueError, OSError):
            pass
    text = str(p)
    if len(text) > 58:
        return "..." + text[-55:]
    return text


def _time_ago(timestamp: float) -> str:
    if timestamp <= 0:
        return "unknown time"
    delta = max(0.0, time.time() - timestamp)
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    return f"{int(delta // 86400)}d ago"


def _file_link(path: str | Path, label: str | None = None) -> str:
    """Return safe Rich markup linking to a local folder/file."""
    target = Path(path)
    try:
        uri = target.resolve().as_uri()
    except (OSError, ValueError):
        uri = ""
    text = escape(label or str(target))
    if uri:
        return f"[link={escape(uri, backslashreplace=False)}]{text}[/link]"
    return text


def _src_path_uri(rel: str) -> str:
    return str((repo_root() / rel).resolve())


class ToastItem(Static):
    """Single transient status message inside the toast area."""

    def __init__(self, message: str, tone: str = "info", **kwargs: Any) -> None:
        tone = tone if tone in ("info", "success", "warning", "error") else "info"
        label = {"info": "INFO", "success": "OK", "warning": "WARN", "error": "ERROR"}[tone]
        super().__init__(
            f"[bold]{label}[/bold] {escape(str(message))}",
            classes=f"toast toast-{tone}",
            **kwargs,
        )


# ---------------------------------------------------------------------------
# Placeholder and error cards
# ---------------------------------------------------------------------------
class PlaceholderCard(VerticalScroll):
    """Clear state for an optional module that is not installed yet."""

    def __init__(self, spec: ViewSpec, module_name: str | None, expected_path: str, **kwargs: Any) -> None:
        super().__init__(classes="card-scroll", **kwargs)
        self.spec = spec
        self.expected_path = expected_path
        self.module_name = module_name

    def compose(self) -> ComposeResult:
        folder = _src_path_uri(self.expected_path) if self.expected_path else ""
        module_line = ", ".join(self.spec.modules) if self.spec.modules else "(none)"
        body = [
            f"[bold]{escape(self.spec.label)} view module not yet installed[/bold]",
            "",
            f"{escape(self.spec.description)}",
            "",
            f"[bold]Expected module:[/bold] {escape(module_line)}",
            f"[bold]Expected path:[/bold] {escape(self.expected_path) if self.expected_path else '(none)'}",
        ]
        if folder:
            body.append(f"[bold]Folder link:[/bold] {_file_link(folder, self.expected_path)}")
        if self.spec.cli_hint:
            body.append("")
            body.append(f"This tab will light up when the studio module package is installed.")
            body.append(f"Meanwhile you can use the CLI: [bold]{escape(self.spec.cli_hint)}[/bold]")
        yield Static("\n".join(body), classes="placeholder-body", id="placeholder-body")
        yield Horizontal(
            Button("Check again", id="placeholder-retry", classes="action-btn"),
            Button("Copy path", id="placeholder-copy", classes="action-btn"),
            classes="card-actions",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "placeholder-retry":
            event.stop()
            self.app.reload_view()  # type: ignore[attr-defined]
        elif event.button.id == "placeholder-copy":
            event.stop()
            path = self.expected_path
            try:
                copy = getattr(self.app, "copy_text", None)
                if callable(copy):
                    copy(f"{repo_root() / path}" if path else path)
            except Exception:
                pass
            if not path:
                self.app.studio_toast("No module path to copy", "warning")  # type: ignore[attr-defined]


class ErrorCard(VerticalScroll):
    """Explicit failure card when an installed module cannot be loaded."""

    def __init__(
        self,
        spec: ViewSpec,
        expected_path: str,
        error: str,
        detail: str = "",
        **kwargs: Any,
    ) -> None:
        super().__init__(classes="card-scroll", **kwargs)
        self.spec = spec
        self.expected_path = expected_path
        self.error = error
        self.detail = detail

    def compose(self) -> ComposeResult:
        lines = [
            f"[bold]{escape(self.spec.label)} view failed to load[/bold]",
            "",
            f"[bold]Error:[/bold] {escape(self.error)}",
        ]
        if self.detail:
            lines.extend(["", escape(self.detail)])
        lines.extend(["", f"[bold]Expected path:[/bold] {escape(self.expected_path)}"])
        if self.expected_path:
            lines.append(f"[bold]Folder link:[/bold] {_file_link(_src_path_uri(self.expected_path), self.expected_path)}")
        if self.spec.cli_hint:
            lines.append("")
            lines.append(f"CLI fallback: [bold]{escape(self.spec.cli_hint)}[/bold]")
        yield Static("\n".join(lines), classes="error-body", id="view-error-body")
        yield Horizontal(
            Button("Retry", id="placeholder-retry", classes="action-btn"),
            Button("Copy path", id="placeholder-copy", classes="action-btn"),
            classes="card-actions",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "placeholder-retry":
            event.stop()
            self.app.reload_view()  # type: ignore[attr-defined]
        elif event.button.id == "placeholder-copy":
            event.stop()
            try:
                copy = getattr(self.app, "copy_text", None)
                if callable(copy):
                    copy(str(repo_root() / self.expected_path) if self.expected_path else self.error)
            except Exception:
                pass


def build_placeholder(tab: str, module_name: str | None, expected_path: str) -> PlaceholderCard:
    spec = VIEW_SPECS[tab]
    return PlaceholderCard(spec, module_name, expected_path, id="view-placeholder")


def build_error_card(tab: str, expected_path: str, error: str, detail: str = "") -> ErrorCard:
    spec = VIEW_SPECS[tab]
    return ErrorCard(spec, expected_path, error, detail, id="view-error")


# ---------------------------------------------------------------------------
# Built-in Home view
# ---------------------------------------------------------------------------
class HomeView(VerticalScroll):
    """Built-in landing view with workspace summary, quick actions and recents."""

    def __init__(self, context: StudioContext, **kwargs: Any) -> None:
        super().__init__(id="home-view", **kwargs)
        self.context = context
        self._recent_entries: list[RecentEntry] = []

    def compose(self) -> ComposeResult:
        yield Static(id="home-hero")
        yield Horizontal(
            Button("Command palette", id="home-action-palette", classes="action-btn"),
            Button("Model picker", id="home-action-model", classes="action-btn"),
            Button("Compile / Jobs", id="home-action-compiler", classes="action-btn"),
            Button("Train", id="home-action-train", classes="action-btn"),
            Button("Inspect", id="home-action-inspect", classes="action-btn"),
            Button("Theme", id="home-action-theme", classes="action-btn"),
            Button("Refresh", id="home-action-refresh", classes="action-btn"),
            id="home-quick-actions",
        )
        yield Static(id="home-summary")
        yield Static("Recent work", classes="section-title")
        yield ListView(id="home-recent-list")
        yield Static(id="home-modules")
        yield Static(id="home-footer-note", classes="muted-text")

    def on_mount(self) -> None:
        self.refresh_data()

    def refresh_data(self) -> None:
        app = self.context.app
        state = self.context.store.state
        workspace = Path(state.workspace) if state.workspace else Path.cwd()
        hero = (
            "[bold]QWAN Studio[/bold]\n"
            "Local model workbench for self-contained qbin models. "
            "Compile specs, inspect artifacts, train and manage jobs from one keyboard-first shell.\n"
            f"[dim]Workspace:[/dim] {escape(str(workspace))}"
        )
        self.query_one("#home-hero", Static).update(hero)

        model_text = escape(state.model) if state.model else "[dim](none selected)[/dim]"
        workspace_files = 0
        try:
            workspace_files = sum(1 for _ in workspace.iterdir()) if workspace.is_dir() else 0
        except OSError:
            workspace_files = 0
        summary = (
            f"[bold]Active model:[/bold] {model_text}\n"
            f"[bold]Theme:[/bold] {escape(state.theme)}    "
            f"[bold]Workspace entries:[/bold] {workspace_files}    "
            f"[bold]Recent items:[/bold] {len(state.recent)}\n"
            f"[bold]State file:[/bold] {escape(str(self.context.store.path))}"
        )
        if self.context.store.load_error:
            summary += f"\n[bold yellow]Session warning:[/bold yellow] {escape(self.context.store.load_error)}"
        if self.context.store.save_error:
            summary += f"\n[bold red]Save warning:[/bold red] {escape(self.context.store.save_error)}"
        self.query_one("#home-summary", Static).update(summary)

        self._recent_entries = list(state.recent)[:10]
        recent_list = self.query_one("#home-recent-list", ListView)
        recent_list.clear()
        if not self._recent_entries:
            recent_list.append(
                ListItem(
                    Static(
                        "[dim]No recent work yet. Pick a model with Ctrl+O or open the Models tab.[/dim]"
                    ),
                    id="recent-empty",
                )
            )
        else:
            for index, entry in enumerate(self._recent_entries):
                exists = Path(entry.path).exists()
                marker = "" if exists else " [red](missing)[/red]"
                label = (
                    f"[bold]{escape(entry.title)}[/bold]"
                    f"  [dim]{escape(entry.kind)} · {escape(_short_path(entry.path, workspace))} · "
                    f"{_time_ago(entry.timestamp)}[/dim]{marker}"
                )
                recent_list.append(ListItem(Static(label), id=f"recent-{index}"))
        try:
            recent_list.index = 0 if self._recent_entries else None
        except Exception:
            pass

        modules = discover_modules()
        module_lines = ["[bold]Studio modules[/bold]"]
        for status in modules:
            if status.status == "builtin":
                badge = "[green]built-in[/green]"
                detail = "native view"
            elif status.status == "installed":
                badge = "[green]installed[/green]"
                detail = status.module or ""
            else:
                badge = "[yellow]not yet installed[/yellow]"
                detail = status.path or ""
            module_lines.append(
                f"  {self._tab_shortcut(status.tab)} [bold]{escape(status.label)}[/bold]  {badge}  [dim]{escape(detail)}[/dim]"
            )
        self.query_one("#home-modules", Static).update("\n".join(module_lines))
        self.query_one("#home-footer-note", Static).update(
            "Shortcuts: 1-7 switch tabs · Ctrl+P command palette · Ctrl+O model picker · "
            "Ctrl+T theme · Ctrl+B sidebar · Ctrl+R refresh · ? help · Ctrl+Q quit"
        )

    @staticmethod
    def _tab_shortcut(tab: str) -> str:
        return f"{TAB_SHORTCUTS.get(tab, '-')}."

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id != "home-recent-list":
            return
        item_id = event.item.id or ""
        if item_id.startswith("recent-"):
            try:
                index = int(item_id.split("-", 1)[1])
            except ValueError:
                return
            if 0 <= index < len(self._recent_entries):
                event.stop()
                self.context.app.open_recent(self._recent_entries[index])

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if not button_id.startswith("home-action-"):
            return
        event.stop()
        app = self.context.app
        action = button_id[len("home-action-"):]
        if action == "palette":
            app.action_open_palette()
        elif action == "model":
            app.action_open_model_picker()
        elif action == "compiler":
            app.action_show_tab("compiler")
        elif action == "train":
            app.action_show_tab("train")
        elif action == "inspect":
            app.action_show_tab("inspect")
        elif action == "theme":
            app.action_toggle_theme()
        elif action == "refresh":
            app.action_refresh()


# ---------------------------------------------------------------------------
# Built-in Settings view (used when A34 settings module is absent)
# ---------------------------------------------------------------------------
class BuiltinSettingsView(VerticalScroll):
    """Real core settings that remain available without the optional A34 module."""

    def __init__(self, context: StudioContext, **kwargs: Any) -> None:
        super().__init__(id="settings-view", **kwargs)
        self.context = context

    def compose(self) -> ComposeResult:
        spec = VIEW_SPECS["settings"]
        module_name, expected = find_view_module(spec)
        yield Static(id="settings-summary")
        yield Horizontal(
            Button("Dark theme", id="builtin-theme-dark", classes="action-btn"),
            Button("Light theme", id="builtin-theme-light", classes="action-btn"),
            Button("Toggle sidebar", id="builtin-toggle-sidebar", classes="action-btn"),
            Button("Clear recent work", id="builtin-clear-recent", classes="action-btn"),
            Button("Copy state path", id="builtin-copy-state", classes="action-btn"),
            classes="card-actions",
        )
        yield Static(id="settings-paths")
        notice_lines = [
            "[bold]Extended settings module not yet installed[/bold]",
            "",
            "Core theme, workspace and session controls above are built into the studio shell.",
            f"Expected module: [bold]{escape(', '.join(spec.modules))}[/bold]",
            f"Expected path: {escape(expected or module_display_path(spec))}",
            f"Folder link: {_file_link(_src_path_uri(expected or module_display_path(spec)), expected or module_display_path(spec))}",
        ]
        if module_name:
            notice_lines.insert(1, f"Module detected ({escape(module_name)}) but could not be opened; try Check again from the Settings tab.")
        yield Static("\n".join(notice_lines), classes="placeholder-body", id="settings-module-notice")

    def on_mount(self) -> None:
        self.refresh_data()

    def refresh_data(self) -> None:
        state = self.context.store.state
        summary = (
            "[bold]Settings[/bold]\n"
            f"[bold]Theme:[/bold] {escape(state.theme)}    "
            f"[bold]Sidebar visible:[/bold] {'yes' if state.sidebar_visible else 'no'}\n"
            f"[bold]Workspace:[/bold] {escape(state.workspace)}\n"
            f"[bold]Model:[/bold] {escape(state.model) if state.model else '(none selected)'}"
        )
        self.query_one("#settings-summary", Static).update(summary)
        state_path = str(self.context.store.path)
        paths = (
            f"[bold]State file:[/bold] {escape(state_path)}\n"
            f"[bold]Source root:[/bold] {escape(str(src_root()))}\n"
            f"[bold]Recent entries:[/bold] {len(state.recent)} / {MAX_RECENT}"
        )
        self.query_one("#settings-paths", Static).update(paths)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if not button_id.startswith("builtin-"):
            return
        event.stop()
        app = self.context.app
        if button_id == "builtin-theme-dark":
            app.set_theme("dark")
        elif button_id == "builtin-theme-light":
            app.set_theme("light")
        elif button_id == "builtin-toggle-sidebar":
            app.action_toggle_sidebar()
        elif button_id == "builtin-clear-recent":
            app.action_clear_recent()
        elif button_id == "builtin-copy-state":
            app.copy_text(str(self.context.store.path))


# ---------------------------------------------------------------------------
# Optional view module loader
# ---------------------------------------------------------------------------
_MOUNT_NAMES = ("mount", "mount_view")
_FACTORY_NAMES = ("create_view", "build_view", "make_view", "create_studio_view")
_CLASS_NAMES = ("StudioView", "View", "Panel")


def _accepted_positional(fn: Any) -> tuple[int, bool, list[str]]:
    """Return (min_required, accepts_varargs, positional_param_names)."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return 0, True, []
    required = 0
    has_varargs = False
    names: list[str] = []
    for param in sig.parameters.values():
        if param.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
            names.append(param.name)
            if param.default is inspect.Parameter.empty:
                required += 1
        elif param.kind == inspect.Parameter.VAR_POSITIONAL:
            has_varargs = True
    return required, has_varargs, names


def _call_mount_entry(fn: Any, host: Widget, context: StudioContext) -> Any:
    required, has_varargs, names = _accepted_positional(fn)
    if required >= 2 or (required == 1 and len(names) >= 2) or has_varargs:
        return fn(host, context)
    if required == 1:
        name = names[0].lower() if names else ""
        if name in {"host", "root", "container", "parent", "slot", "mount", "target"}:
            return fn(host)
        return fn(context)
    if required == 0 and names:
        # Optional single parameter, e.g. mount(host=None, context=None).
        name = names[0].lower()
        if name in {"host", "root", "container", "parent", "slot"}:
            return fn(host)
        return fn(context)
    return fn()


def _call_factory(fn: Any, context: StudioContext) -> Any:
    required, has_varargs, names = _accepted_positional(fn)
    if has_varargs or required >= 1:
        return fn(context)
    if names:
        return fn(context)
    return fn()


def _resolve_widget_factory(module: Any, context: StudioContext) -> tuple[Widget | None, str | None, Any]:
    """Instantiate a widget from an optional module.

    Returns ``(widget, error_message, mount_callable)``. If ``mount_callable``
    is set the caller handles it asynchronously with a mounted host container.
    """
    for name in _MOUNT_NAMES:
        candidate = getattr(module, name, None)
        if callable(candidate) and not inspect.isclass(candidate):
            return None, None, candidate
    for name in _FACTORY_NAMES:
        candidate = getattr(module, name, None)
        if callable(candidate) and not inspect.isclass(candidate):
            try:
                result = _call_factory(candidate, context)
            except Exception as exc:  # noqa: BLE001 - surfaced to the user
                return None, f"{name}() raised {type(exc).__name__}: {exc}", None
            if inspect.isawaitable(result):
                try:
                    import asyncio

                    result = asyncio.get_event_loop().run_until_complete(result)  # type: ignore[arg-type]
                except Exception as exc:  # noqa: BLE001
                    return None, f"{name}() await failed: {type(exc).__name__}: {exc}", None
            if isinstance(result, Widget):
                return result, None, None
            return None, f"{name}() returned {type(result).__name__}, expected a Textual widget", None
    candidates: list[tuple[str, type]] = []
    for name in _CLASS_NAMES:
        candidate = getattr(module, name, None)
        if inspect.isclass(candidate) and issubclass(candidate, Widget) and candidate is not Widget:
            candidates.append((name, candidate))
    if not candidates:
        for name, candidate in sorted(vars(module).items()):
            if name.startswith("_"):
                continue
            if inspect.isclass(candidate) and issubclass(candidate, Widget) and candidate is not Widget:
                if name.endswith("View") or name.endswith("Panel"):
                    candidates.append((name, candidate))
    for name, cls in candidates:
        try:
            required, has_varargs, names = _accepted_positional(cls.__init__)
            # __init__ signature includes self.
            if has_varargs or names and len(names) > 1:
                widget = cls(context)
            else:
                widget = cls()
        except Exception as exc:  # noqa: BLE001
            return None, f"{name}() raised {type(exc).__name__}: {exc}", None
        if isinstance(widget, Widget):
            return widget, None, None
    return (
        None,
        "Module is installed but exposes no supported view entry point. "
        "Expected mount(host, context), create_view(context), or a Textual widget class.",
        None,
    )


class ViewHost(Vertical):
    """Hosts the active tab view; loads optional modules with safe fallbacks."""

    def __init__(self, context_factory: Callable[[str], StudioContext], **kwargs: Any) -> None:
        super().__init__(id="view-host", **kwargs)
        self._context_factory = context_factory
        self._current: Widget | None = None
        self._load_token = 0
        self.current_tab = "home"

    def compose(self) -> ComposeResult:
        yield Static("Loading view...", id="view-loading", classes="muted-text")

    async def _maybe_await(self, value: Any) -> Any:
        if inspect.isawaitable(value):
            return await value
        return value

    async def _clear_current(self) -> None:
        self._current = None
        try:
            remover = self.remove_children()
            await self._maybe_await(remover)
        except Exception:
            # Fall back to per-child removal on older Textual versions.
            for child in list(self.children):
                try:
                    await self._maybe_await(child.remove())
                except Exception:
                    pass

    async def _mount_widget(self, widget: Widget) -> None:
        self._current = widget
        mounted = self.mount(widget)
        await self._maybe_await(mounted)

    def load_tab(self, tab: str) -> None:
        if tab not in TABS:
            tab = "home"
        self.current_tab = tab
        self._load_token += 1
        token = self._load_token
        self.run_worker(self._load_tab(tab, token), exclusive=True, group="studio-view-load", name=f"load-{tab}")

    async def _load_tab(self, tab: str, token: int) -> None:
        await self._clear_current()
        if token != self._load_token:
            return
        context = self._context_factory(tab)
        loading = Static(f"Loading {TAB_LABELS.get(tab, tab)}...", id="view-loading", classes="muted-text")
        await self._mount_widget(loading)

        if tab == "home":
            await self._clear_current()
            if token != self._load_token:
                return
            await self._mount_widget(HomeView(context))
            return

        spec = VIEW_SPECS[tab]
        module_name, expected = find_view_module(spec)
        if module_name is None:
            if tab == "settings":
                await self._clear_current()
                if token != self._load_token:
                    return
                await self._mount_widget(BuiltinSettingsView(context))
                return
            await self._clear_current()
            if token != self._load_token:
                return
            await self._mount_widget(build_placeholder(tab, module_name, expected))
            return

        root = str(src_root())
        if root not in sys.path:
            sys.path.insert(0, root)
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:  # noqa: BLE001 - report import failure verbatim
            await self._show_error(tab, expected, f"{type(exc).__name__}: {exc}", token)
            return
        if token != self._load_token:
            return
        widget, error, mount_fn = _resolve_widget_factory(module, context)
        if error is not None:
            await self._show_error(tab, expected, error, token)
            return
        if mount_fn is not None:
            await self._run_mount_entry(tab, expected, mount_fn, context, token)
            return
        if widget is None:
            await self._show_error(tab, expected, "View module returned no widget.", token)
            return
        try:
            await self._clear_current()
            if token != self._load_token:
                return
            await self._mount_widget(widget)
        except Exception as exc:  # noqa: BLE001 - surfaced in an error card
            await self._show_error(tab, expected, f"{type(exc).__name__}: {exc}", token)

    async def _show_error(self, tab: str, expected: str, error: str, token: int) -> None:
        if token != self._load_token:
            return
        await self._clear_current()
        if token != self._load_token:
            return
        await self._mount_widget(build_error_card(tab, expected, error))

    async def _run_mount_entry(
        self,
        tab: str,
        expected: str,
        mount_fn: Any,
        context: StudioContext,
        token: int,
    ) -> None:
        await self._clear_current()
        if token != self._load_token:
            return
        host = Container(id="external-view-root")
        await self._mount_widget(host)
        try:
            result = _call_mount_entry(mount_fn, host, context)
            result = await self._maybe_await(result)
            if isinstance(result, Widget) and result is not host:
                if token != self._load_token:
                    return
                mounted = host.mount(result)
                await self._maybe_await(mounted)
            elif result is not None:
                raise TypeError(f"mount() returned {type(result).__name__}, expected widget or None")
            elif not host.children:
                raise RuntimeError("mount() returned None and did not populate the host container")
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            if token == self._load_token:
                await self._show_error(tab, expected, f"{type(exc).__name__}: {exc}", token)

    def refresh_current(self) -> None:
        widget = self._current
        if widget is None:
            return
        refresh_data = getattr(widget, "refresh_data", None)
        if callable(refresh_data):
            try:
                refresh_data()
            except Exception:
                pass

    def active_widget(self) -> Widget | None:
        return self._current
