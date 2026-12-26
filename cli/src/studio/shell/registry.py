"""View and action registries plus the shell integration context.

The registries are the extension points for A38 (project/workspace), A39
(runtime/training/chat), A40 (plugins/inspect), and the main launcher.  They are
pure Python and carry no UI imports.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Sequence

from .models import (
    ActionSpec,
    BreadcrumbSegment,
    Region,
    ShellStatus,
    StatusState,
    TabSpec,
    Tone,
    ViewSpec,
)
from .state import StateStore
from .theme import MotionConfig, ShellTheme, StyleResolver, ThemeManager


GROUP_ORDER: tuple[str, ...] = (
    "Recent",
    "Screen",
    "Project",
    "Build",
    "Run",
    "Inspect",
    "Plugins",
    "Help",
    "Action",
)


DEFAULT_VIEWS: tuple[ViewSpec, ...] = (
    ViewSpec("home", "Home", icon="home", group="Screen", description="Workspace overview", order=0, shortcut="Alt-1", keywords=("start", "overview")),
    ViewSpec("compiler", "Compiler", icon="compiler", group="Build", description="Compile a model spec", order=10, shortcut="Alt-2", keywords=("compile", "build", "spec")),
    ViewSpec("train", "Train", icon="train", group="Run", description="Training runs and checkpoints", order=20, shortcut="Alt-3", keywords=("training", "runs")),
    ViewSpec("inspect", "Inspect", icon="inspect", group="Inspect", description="Inspect model tensors and graphs", order=30, shortcut="Alt-4", keywords=("model", "tensors", "graph")),
    ViewSpec("run", "Run", icon="run", group="Run", description="Run inference jobs", order=40, shortcut="Alt-5", keywords=("inference", "generate")),
    ViewSpec("chat", "Chat", icon="chat", group="Run", description="Chat with a model", order=50, shortcut="Alt-6", keywords=("conversation", "prompt")),
    ViewSpec("plugins", "Plugins", icon="plugins", group="Plugins", description="Installed plugins and capabilities", order=60, shortcut="Alt-7", keywords=("extensions",)),
    ViewSpec("doctor", "Doctor", icon="doctor", group="Inspect", description="Environment health checks", order=70, shortcut="g d", keywords=("health", "diagnostics")),
)


class ViewRegistry:
    """Ordered registry of shell views with plugin namespacing."""

    def __init__(self, *, include_defaults: bool = True) -> None:
        self._views: dict[str, ViewSpec] = {}
        if include_defaults:
            for view in DEFAULT_VIEWS:
                self.register(view)

    def register(self, view: ViewSpec, *, plugin: str = "") -> ViewSpec:
        if not view.id:
            raise ValueError("view id must be non-empty")
        qualified = view
        if plugin and not view.plugin:
            qualified = ViewSpec(
                id=view.id,
                title=view.title,
                icon=view.icon,
                group=view.group,
                description=view.description,
                order=view.order,
                shortcut=view.shortcut,
                keywords=view.keywords,
                plugin=plugin,
                enabled=view.enabled,
                factory=view.factory,
            )
        key = qualified.qualified_id
        if key in self._views and not qualified.plugin:
            existing = self._views[key]
            if existing.plugin and existing.id == qualified.id:
                raise ValueError(f"view id {key!r} is provided by plugin {existing.plugin!r}")
        self._views[key] = qualified
        return qualified

    def register_view(
        self,
        id: str,
        title: str,
        *,
        icon: str = "",
        group: str = "Screen",
        description: str = "",
        order: int = 100,
        shortcut: str = "",
        keywords: Sequence[str] = (),
        plugin: str = "",
        factory: Optional[Callable[..., Any]] = None,
    ) -> ViewSpec:
        return self.register(
            ViewSpec(
                id=id,
                title=title,
                icon=icon,
                group=group,
                description=description,
                order=order,
                shortcut=shortcut,
                keywords=tuple(keywords),
                plugin=plugin,
                factory=factory,
            )
        )

    def unregister(self, view_id: str) -> bool:
        return self._views.pop(view_id, None) is not None

    def unregister_plugin(self, plugin: str) -> int:
        keys = [key for key, view in self._views.items() if view.plugin == plugin]
        for key in keys:
            del self._views[key]
        return len(keys)

    def get(self, view_id: str, *, include_disabled: bool = True) -> Optional[ViewSpec]:
        view = self._views.get(view_id)
        if view is None:
            for candidate in self._views.values():
                if candidate.id == view_id:
                    view = candidate
                    break
        if view is None:
            return None
        if not include_disabled and not view.enabled:
            return None
        return view

    def resolve(self, view_id: str) -> Optional[ViewSpec]:
        view = self.get(view_id)
        if view is not None:
            return view
        for candidate in self._views.values():
            if candidate.title.lower() == str(view_id).lower():
                return candidate
        return None

    def list(self, *, include_disabled: bool = False) -> list[ViewSpec]:
        values = [v for v in self._views.values() if include_disabled or v.enabled]
        return sorted(values, key=lambda v: (v.order, v.title.lower(), v.qualified_id))

    def ids(self) -> tuple[str, ...]:
        return tuple(v.qualified_id for v in self.list())

    def __iter__(self) -> Iterator[ViewSpec]:
        return iter(self.list())

    def __len__(self) -> int:
        return len(self.list())

    def __contains__(self, view_id: object) -> bool:
        return self.get(str(view_id)) is not None


class CommandRegistry:
    """Registry of palette actions, commands, and view navigation entries."""

    def __init__(self, views: Optional[ViewRegistry] = None) -> None:
        self.views = views or ViewRegistry()
        self._actions: dict[str, ActionSpec] = {}
        self._plugin_actions: dict[str, set[str]] = {}
        self._install_default_actions()

    def _install_default_actions(self) -> None:
        defaults = [
            ActionSpec("palette.open", "Open command palette", group="Action", description="Search commands, screens, and actions", keys=("Ctrl-K",), keywords=("commands", "search")),
            ActionSpec("palette.command", "Open command mode", group="Action", description="Open the palette prefixed with ':'", keys=(":",), keywords=("command line",)),
            ActionSpec("help.open", "Show help and keymap", group="Help", description="Live keyboard reference and shortcuts", keys=("?", "F1"), keywords=("keys", "shortcuts", "bindings")),
            ActionSpec("theme.cycle", "Cycle theme", group="Action", description="Cycle built-in themes for this session", keys=("F2",), keywords=("colour", "appearance")),
            ActionSpec("sidebar.toggle", "Toggle sidebar", group="Action", description="Expand or collapse the sidebar", keys=("Ctrl-B",), keywords=("nav",)),
            ActionSpec("context.toggle", "Toggle context panel", group="Action", description="Show or hide the right context panel", keys=("Ctrl-\\",), keywords=("inspector",)),
            ActionSpec("notifications.toggle", "Show notification history", group="Help", description="Open the notification history overlay", keys=("F8",), keywords=("toasts", "errors")),
            ActionSpec("screen.refresh", "Refresh current screen", group="Action", description="Reload the current screen data", keys=("Ctrl-R",), keywords=("reload",)),
            ActionSpec("screen.redraw", "Redraw screen", group="Action", description="Force a full repaint", keys=("Ctrl-L",), keywords=("repaint",)),
            ActionSpec("app.quit", "Quit Studio", group="Action", description="Leave the shell", keys=("Ctrl-Q",), dangerous=True),
            ActionSpec("onboarding.restart", "Replay onboarding", group="Help", description="Show the first-run onboarding steps again", keywords=("tour", "welcome")),
        ]
        for action in defaults:
            self.register(action)

    # -- actions -----------------------------------------------------------

    def register(self, action: ActionSpec, *, plugin: str = "") -> ActionSpec:
        if not action.id:
            raise ValueError("action id must be non-empty")
        key = f"{plugin}.{action.id}" if plugin and "." not in action.id else action.id
        stored = action
        if key != action.id:
            stored = ActionSpec(
                id=key,
                title=action.title,
                group=action.group,
                description=action.description,
                keys=action.keys,
                subtitle=action.subtitle,
                keywords=action.keywords,
                enabled=action.enabled,
                dangerous=action.dangerous,
                callback=action.callback,
            )
        if key in self._actions and not plugin:
            raise ValueError(f"action id {key!r} is already registered")
        self._actions[key] = stored
        if plugin:
            self._plugin_actions.setdefault(plugin, set()).add(key)
        return stored

    def register_command(
        self,
        id: str,
        title: str,
        callback: Optional[Callable[..., Any]] = None,
        *,
        group: str = "Action",
        description: str = "",
        keys: Sequence[str] = (),
        subtitle: str = "",
        keywords: Sequence[str] = (),
        dangerous: bool = False,
        enabled: bool = True,
        plugin: str = "",
    ) -> ActionSpec:
        return self.register(
            ActionSpec(
                id=id,
                title=title,
                group=group,
                description=description,
                keys=tuple(keys),
                subtitle=subtitle,
                keywords=tuple(keywords),
                enabled=enabled,
                dangerous=dangerous,
                callback=callback,
            ),
            plugin=plugin,
        )

    def unregister(self, action_id: str) -> bool:
        action = self._actions.pop(action_id, None)
        if action is None:
            return False
        for ids in self._plugin_actions.values():
            ids.discard(action_id)
        return True

    def unregister_plugin(self, plugin: str) -> int:
        ids = self._plugin_actions.pop(plugin, set())
        for action_id in ids:
            self._actions.pop(action_id, None)
        return len(ids)

    def get(self, action_id: str) -> Optional[ActionSpec]:
        return self._actions.get(action_id)

    def list_actions(self, *, include_disabled: bool = False) -> list[ActionSpec]:
        actions = [
            a for a in self._actions.values() if include_disabled or a.enabled
        ]
        order = {name: index for index, name in enumerate(GROUP_ORDER)}
        return sorted(
            actions,
            key=lambda a: (order.get(a.group, len(order)), a.title.lower(), a.id),
        )

    def view_actions(self, *, include_disabled: bool = False) -> list[ActionSpec]:
        out: list[ActionSpec] = []
        for view in self.views.list(include_disabled=include_disabled):
            out.append(
                ActionSpec(
                    id=f"view.{view.qualified_id}",
                    title=view.navigation_label,
                    group="Screen",
                    description=view.description,
                    keys=(view.shortcut,) if view.shortcut else (),
                    subtitle=view.description,
                    keywords=view.keywords + (view.title.lower(),),
                    enabled=view.enabled,
                    callback=("view", view.qualified_id),
                )
            )
        return out

    def palette_actions(self, *, include_disabled: bool = False) -> list[ActionSpec]:
        """All entries offered to the palette, including navigation actions."""

        seen: set[str] = set()
        result: list[ActionSpec] = []
        for action in self.view_actions(include_disabled=include_disabled) + self.list_actions(
            include_disabled=include_disabled
        ):
            if action.id in seen:
                continue
            seen.add(action.id)
            result.append(action)
        return result

    def search(self, query: str, *, include_disabled: bool = False) -> list[ActionSpec]:
        """Simple deterministic substring/fuzzy filter used without palette deps."""

        q = str(query).strip().lower()
        entries = self.palette_actions(include_disabled=include_disabled)
        if not q:
            return entries
        tokens = [t for t in q.split() if t]
        scored: list[tuple[int, str, ActionSpec]] = []
        for action in entries:
            haystack = " ".join(
                (action.title, action.id, action.group, action.subtitle, action.description, *action.keywords)
            ).lower()
            score = 0
            if all(token in haystack for token in tokens):
                score = 100
                if action.title.lower().startswith(q):
                    score += 40
                if q in action.title.lower():
                    score += 20
            else:
                # ordered subsequence over the title
                pos = 0
                matched = 0
                title = action.title.lower()
                for token in tokens:
                    found = title.find(token, pos)
                    if found < 0:
                        continue
                    matched += 1
                    pos = found + len(token)
                if matched == len(tokens):
                    score = 20
            if score:
                scored.append((-score, action.title.lower(), action))
        scored.sort(key=lambda item: (item[0], item[1], item[2].id))
        return [item[2] for item in scored]

    def __len__(self) -> int:
        return len(self._actions)


@dataclass
class ShellViewContext:
    """Bridge object passed to screens, widgets, and plugin callbacks.

    Only the store and registries are required; every callback has a safe
    no-op default so headless/plain renderers can construct a context without
    a running Textual app.
    """

    store: StateStore = field(default_factory=StateStore)
    views: ViewRegistry = field(default_factory=ViewRegistry)
    commands: Optional[CommandRegistry] = None
    themes: ThemeManager = field(default_factory=ThemeManager)
    motion: MotionConfig = field(default_factory=MotionConfig)
    style: StyleResolver = field(default_factory=StyleResolver)
    status: ShellStatus = field(default_factory=ShellStatus)
    active_region: Region = Region.MAIN
    active_view: str = "home"
    project_name: str = ""
    model_target: str = ""
    profile: str = "dev"
    version: str = ""
    health_warning: str = ""
    on_navigate: Optional[Callable[[str], Any]] = None
    on_status: Optional[Callable[[ShellStatus], Any]] = None
    on_toast: Optional[Callable[..., Any]] = None
    on_modal: Optional[Callable[..., Any]] = None
    on_palette: Optional[Callable[..., Any]] = None
    on_help: Optional[Callable[[], Any]] = None
    on_quit: Optional[Callable[[], Any]] = None
    on_theme_change: Optional[Callable[[ShellTheme], Any]] = None
    on_redraw: Optional[Callable[[], Any]] = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.commands is None:
            self.commands = CommandRegistry(self.views)
        self.store.load()
        self.active_view = self.store.state.layout.active_view or self.active_view
        if not self.style.theme or self.style.theme.name == "qwan-dark":
            self.style = StyleResolver(
                self.themes.current,
                self.style.tier,
                self.style.no_color,
            )

    @property
    def theme(self) -> ShellTheme:
        return self.themes.current

    def navigate(self, view_id: str) -> bool:
        view = self.views.resolve(view_id)
        if view is None:
            self.set_status(message=f"Unknown view: {view_id}", tone=Tone.WARNING)
            return False
        self.active_view = view.qualified_id
        self.store.set_active_view(self.active_view)
        if self.on_navigate is not None:
            self.on_navigate(self.active_view)
        return True

    def set_status(self, *, message: str = "", tone: Optional[Tone] = None, **changes: Any) -> ShellStatus:
        state = self.status
        if tone is not None:
            state = ShellStatus(
                state=_tone_to_status(tone),
                context=state.context,
                project=state.project,
                profile=state.profile,
                theme=state.theme,
                keymap_mode=state.keymap_mode,
                transient=message or state.transient,
                transient_until=state.transient_until,
                progress=state.progress,
                elapsed_seconds=state.elapsed_seconds,
                health_warning=state.health_warning,
            )
        if changes:
            from dataclasses import replace

            state = replace(state, **changes)
        if message:
            from dataclasses import replace

            state = replace(state, transient=message)
        self.status = state
        if self.on_status is not None:
            self.on_status(state)
        return state

    def clear_status_message(self) -> None:
        from dataclasses import replace

        self.status = replace(self.status, transient="")
        if self.on_status is not None:
            self.on_status(self.status)

    def notify(
        self,
        title: str,
        body: str = "",
        *,
        tone: Tone = Tone.INFO,
        dwell_ms: Optional[int] = None,
        action_label: str = "",
    ) -> None:
        if self.on_toast is not None:
            self.on_toast(title, body, tone=tone, dwell_ms=dwell_ms, action_label=action_label)

    def open_palette(self, *, prefix: str = "") -> None:
        if self.on_palette is not None:
            self.on_palette(prefix=prefix)

    def open_help(self) -> None:
        if self.on_help is not None:
            self.on_help()

    def open_modal(self, kind: str, **kwargs: Any) -> None:
        if self.on_modal is not None:
            self.on_modal(kind, **kwargs)

    def cycle_theme(self) -> ShellTheme:
        theme = self.themes.cycle(1)
        self.store.set_theme(theme.name)
        self.style = StyleResolver(theme, self.style.tier, self.style.no_color)
        if self.on_theme_change is not None:
            self.on_theme_change(theme)
        self.notify(f"Theme: {theme.label}", tone=Tone.INFO, dwell_ms=2000)
        return theme

    def toggle_sidebar(self) -> bool:
        collapsed = self.store.toggle_sidebar()
        if self.on_redraw is not None:
            self.on_redraw()
        return collapsed

    def toggle_context(self) -> bool:
        visible = self.store.toggle_context()
        if self.on_redraw is not None:
            self.on_redraw()
        return visible

    def quit(self) -> None:
        if self.on_quit is not None:
            self.on_quit()

    def breadcrumbs(self, extra: Sequence[str] = ()) -> tuple[BreadcrumbSegment, ...]:
        crumbs: list[BreadcrumbSegment] = []
        if self.project_name:
            crumbs.append(BreadcrumbSegment(self.project_name, "home"))
        if self.model_target:
            crumbs.append(BreadcrumbSegment(self.model_target, "inspect"))
        view = self.views.resolve(self.active_view)
        if view is not None:
            crumbs.append(BreadcrumbSegment(view.title, view.qualified_id))
        for label in extra:
            crumbs.append(BreadcrumbSegment(str(label)))
        return tuple(crumbs)

    def invoke(self, action_id: str) -> Any:
        """Execute a registered action's callback or a built-in action."""

        registry = self.commands
        if registry is None:
            return None
        action = registry.get(action_id)
        if action is None:
            if action_id.startswith("view."):
                view_id = action_id.split(".", 1)[1]
                return self.navigate(view_id)
            return None
        if not action.enabled:
            return None
        callback = action.callback
        if callback is None:
            return self._builtin_action(action.id)
        if isinstance(callback, tuple) and len(callback) == 2 and callback[0] == "view":
            return self.navigate(str(callback[1]))
        try:
            parameters = inspect.signature(callback).parameters
            if len(parameters) >= 1:
                return callback(self)
            return callback()
        except (TypeError, ValueError):
            return callback(self)

    def _builtin_action(self, action_id: str) -> Any:
        handlers = {
            "palette.open": lambda: self.open_palette(prefix=""),
            "palette.command": lambda: self.open_palette(prefix=":"),
            "help.open": self.open_help,
            "theme.cycle": self.cycle_theme,
            "sidebar.toggle": self.toggle_sidebar,
            "context.toggle": self.toggle_context,
            "notifications.toggle": lambda: self.open_modal("notifications"),
            "screen.refresh": lambda: self.set_status(message="Refreshed", tone=Tone.INFO),
            "screen.redraw": lambda: self.on_redraw() if self.on_redraw else None,
            "app.quit": self.quit,
            "onboarding.restart": self._restart_onboarding,
        }
        handler = handlers.get(action_id)
        return handler() if handler is not None else None

    def _restart_onboarding(self) -> None:
        self.store.reset_onboarding()
        self.open_modal("onboarding")


def _tone_to_status(tone: Tone) -> StatusState:
    return {
        Tone.INFO: StatusState.READY,
        Tone.SUCCESS: StatusState.READY,
        Tone.WARNING: StatusState.WARNING,
        Tone.ERROR: StatusState.ERROR,
        Tone.ACCENT: StatusState.RUNNING,
        Tone.NEUTRAL: StatusState.IDLE,
    }.get(tone, StatusState.READY)


__all__ = [
    "CommandRegistry",
    "DEFAULT_VIEWS",
    "GROUP_ORDER",
    "ShellViewContext",
    "ViewRegistry",
]
