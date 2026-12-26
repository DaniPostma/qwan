"""High-level shell engine, screens, and snapshot composition.

:class:`ShellEngine` wires state, registry, theme, layout, palette, help,
modals, toasts, and the canvas renderer into one headless-friendly controller.
Textual widgets and the standalone CLI both delegate to it.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from .canvas import Canvas
from .components import RenderKit, render_snapshot
from .glyphs import ShellGlyphs, pad, text_width, truncate, truncate_middle, wrap
from .help import HelpController, HelpModel
from .layout import LayoutPlan, compute_layout
from .models import (
    ActionSpec,
    Breakpoint,
    BreadcrumbSegment,
    DEFAULT_ONBOARDING_STEPS,
    KeyHint,
    LayoutState,
    RecentProject,
    Region,
    ScreenKind,
    ShellSnapshot,
    ShellStatus,
    SidebarItem,
    SidebarState,
    StatusState,
    TabSpec,
    Tone,
    TopBarState,
    ViewSpec,
)
from .modals import (
    ModalManager,
    ModalOutcome,
    ModalSpec,
    ModalState,
    confirm_spec,
    error_spec,
    input_spec,
    notifications_spec,
    onboarding_spec,
)
from .notifications import Toast, ToastManager
from .palette import PaletteController, PaletteHook
from .registry import CommandRegistry, ShellViewContext, ViewRegistry
from .state import StateStore
from .theme import (
    ColorTier,
    MotionConfig,
    ShellTheme,
    StyleResolver,
    ThemeManager,
    detect_color_tier,
    resolve_glyph_mode,
    resolve_motion,
    resolve_theme,
)


def tabs_for_view(view_id: str) -> list[TabSpec]:
    base = view_id.split(".")[-1]
    mapping = {
        "home": [("overview", "Overview", "home"), ("activity", "Activity", "clock")],
        "compiler": [("spec", "Spec", "compiler"), ("diagnostics", "Diagnostics", "warning"), ("output", "Output", "model")],
        "train": [("runs", "Runs", "train"), ("checkpoints", "Checkpoints", "folder"), ("logs", "Logs", "model")],
        "inspect": [("tensors", "Tensors", "inspect"), ("graph", "Graph", "project"), ("metrics", "Metrics", "train")],
        "run": [("jobs", "Jobs", "run"), ("output", "Output", "model")],
        "chat": [("session", "Session", "chat"), ("history", "History", "clock")],
        "plugins": [("installed", "Installed", "plugins"), ("available", "Available", "external")],
        "doctor": [("checks", "Checks", "doctor"), ("details", "Details", "inspect")],
    }
    tabs = mapping.get(base, [("main", "Overview", "project")])
    return [TabSpec(id=tid, label=label, icon=icon) for tid, label, icon in tabs]


def default_key_hints(screen: ScreenKind, view_id: str = "home") -> tuple[KeyHint, ...]:
    if screen is ScreenKind.RECENT:
        return (
            KeyHint("↑↓", "select"),
            KeyHint("Enter", "open"),
            KeyHint("p", "pin"),
            KeyHint("x", "remove"),
            KeyHint("?", "help"),
        )
    return (
        KeyHint("Tab", "focus"),
        KeyHint("Enter", "open"),
        KeyHint("/", "search"),
        KeyHint("?", "help"),
        KeyHint("Ctrl-K", "commands"),
    )


@dataclass
class _EngineHooks:
    on_quit: Optional[Callable[[], Any]] = None
    on_redraw: Optional[Callable[[], Any]] = None


class ShellEngine:
    """Headless shell controller used by CLI, Rich snapshots, and Textual."""

    def __init__(
        self,
        *,
        theme_name: Optional[str] = None,
        ascii_mode: Optional[bool] = None,
        no_color: bool = False,
        force_color: Optional[str] = None,
        no_motion: Optional[bool] = None,
        store: Optional[StateStore] = None,
        width: int = 100,
        height: int = 30,
        project_name: str = "",
        project_path: str = "",
        model_target: str = "",
        profile: str = "dev",
        version: str = "",
        health_warning: str = "",
        auto_onboarding: bool = True,
        env: Optional[dict[str, str]] = None,
    ) -> None:
        self.env = env
        self.store = store or StateStore(env=env)
        self.store.load()
        state = self.store.state
        self.themes = ThemeManager(theme_name or state.theme, env=env)
        if theme_name:
            self.store.set_theme(self.themes.current_name)
        self.tier = detect_color_tier(
            env=env,
            no_color=no_color,
            force_color=force_color,
            is_tty=True,
        )
        self.no_color = no_color or self.tier is ColorTier.MONOCHROME
        self.motion: MotionConfig = resolve_motion(no_motion=no_motion, env=env)
        self.ascii = resolve_glyph_mode(ascii_mode=ascii_mode, env=env)
        self.glyphs = ShellGlyphs(ascii=self.ascii)
        self.resolver = StyleResolver(self.themes.current, self.tier, self.no_color)

        self.views = ViewRegistry()
        self.commands = CommandRegistry(self.views)
        self.toasts = ToastManager(motion=self.motion)
        self.modals = ModalManager()
        self.help_model = HelpModel(registry=self.commands, keymap=state.keymap)
        self.help = HelpController(self.help_model)
        self.palette = PaletteController(
            ShellViewContext(store=self.store, views=self.views, commands=self.commands)
        )
        self.palette_hook = PaletteHook(self.palette.context, self.palette)

        self.width = int(width)
        self.height = int(height)
        self.project_name = project_name or self._default_project_name()
        self.project_path = project_path or self._default_project_path()
        self.model_target = model_target
        self.profile = profile
        self.version = version
        self.health_warning = health_warning
        self.screen: ScreenKind = ScreenKind.WORKSPACE
        self.overlay: Any = None
        self.active_region: Region = Region.MAIN
        self.quit_requested = False
        self.recent_index = 0
        self.help_filtering = False
        self.pending_chord = ""
        self.hooks = _EngineHooks()
        self._status = ShellStatus(
            state=StatusState.READY,
            project=self.project_name,
            profile=self.profile,
            theme=self.themes.current_name,
            context="",
            health_warning=self.health_warning,
        )
        self._wire_context()
        self._sync_view_from_state()
        if project_name or project_path:
            self.store.record_recent(
                RecentProject(
                    name=self.project_name or "workspace",
                    path=self.project_path,
                    model_target=self.model_target or "model.qms",
                    last_opened="",
                )
            )
        if auto_onboarding and not self.store.state.onboarding_complete:
            self.open_modal("onboarding")

    # -- defaults / wiring -------------------------------------------------

    def _default_project_name(self) -> str:
        state = self.store.state
        if state.recents:
            return state.recents[0].name
        if state.last_project:
            return str(state.last_project).rstrip("/").split("/")[-1]
        return ""

    def _default_project_path(self) -> str:
        state = self.store.state
        if state.recents:
            return state.recents[0].path
        return state.last_project

    def _wire_context(self) -> None:
        ctx = self.palette.context
        ctx.on_navigate = self._on_navigate
        ctx.on_status = self._on_status
        ctx.on_toast = self._on_toast
        ctx.on_modal = self.open_modal
        ctx.on_palette = lambda prefix="": self.open_palette(prefix=prefix)
        ctx.on_help = self.open_help
        ctx.on_quit = self.request_quit
        ctx.on_theme_change = self._on_theme_change
        ctx.on_redraw = self._on_redraw
        ctx.project_name = self.project_name
        ctx.model_target = self.model_target
        ctx.profile = self.profile
        ctx.version = self.version
        ctx.health_warning = self.health_warning
        ctx.status = self._status
        ctx.motion = self.motion
        ctx.themes = self.themes
        ctx.style = self.resolver

    def _sync_view_from_state(self) -> None:
        view_id = self.store.state.layout.active_view or "home"
        if self.views.resolve(view_id) is None:
            view_id = "home"
        self.palette.context.active_view = self.views.resolve(view_id).qualified_id  # type: ignore[union-attr]

    # -- callbacks ---------------------------------------------------------

    def _on_navigate(self, view_id: str) -> None:
        if self.screen is not ScreenKind.WORKSPACE:
            self.screen = ScreenKind.WORKSPACE
        self.overlay = None
        self._update_status_context()

    def _on_status(self, status: ShellStatus) -> None:
        self._status = status

    def _on_toast(self, title: str, body: str = "", **kwargs: Any) -> None:
        self.toasts.push(title, body, **kwargs)

    def _on_theme_change(self, theme: ShellTheme) -> None:
        self.resolver = StyleResolver(theme, self.tier, self.no_color)
        self.palette.context.themes = self.themes
        self.palette.context.style = self.resolver
        self._status = replace(self._status, theme=theme.name)

    def _on_redraw(self) -> None:
        if self.hooks.on_redraw is not None:
            self.hooks.on_redraw()

    def request_quit(self) -> None:
        if self.modals.active is None and self._has_running_job():
            self.confirm(
                "Leave while a job is running?",
                "A job is still active. Quitting will stop this Studio session; the job record is kept.",
                on_confirm=self._force_quit,
                confirm_label="Leave",
                destructive=True,
            )
            return
        self._force_quit()

    def _force_quit(self) -> None:
        self.quit_requested = True
        if self.hooks.on_quit is not None:
            self.hooks.on_quit()

    def _has_running_job(self) -> bool:
        return self._status.state is StatusState.RUNNING

    # -- status ------------------------------------------------------------

    def set_status(
        self,
        state: Optional[StatusState] = None,
        *,
        context: Optional[str] = None,
        transient: str = "",
        progress: Optional[float] = None,
        elapsed_seconds: Optional[int] = None,
        tone: Optional[Tone] = None,
    ) -> None:
        if tone is not None:
            state = {
                Tone.INFO: StatusState.READY,
                Tone.SUCCESS: StatusState.READY,
                Tone.WARNING: StatusState.WARNING,
                Tone.ERROR: StatusState.ERROR,
                Tone.ACCENT: StatusState.RUNNING,
                Tone.NEUTRAL: StatusState.IDLE,
            }.get(tone, state or StatusState.READY)
        self._status = replace(
            self._status,
            state=state or self._status.state,
            context=self._status.context if context is None else context,
            transient=transient,
            progress=progress,
            elapsed_seconds=elapsed_seconds,
            project=self.project_name,
            profile=self.profile,
            theme=self.themes.current_name,
            health_warning=self.health_warning,
        )
        self.palette.context.status = self._status

    def _update_status_context(self) -> None:
        view = self.views.resolve(self.palette.context.active_view)
        title = view.title.lower() if view is not None else "workspace"
        project = self.project_name or "no project"
        self.set_status(context=f"{title} · {project}")

    # -- overlays ----------------------------------------------------------

    def open_palette(self, *, prefix: str = "") -> None:
        if self.modals.is_open:
            self.set_status(transient="Close the active dialog first")
            return
        if self.help.state.open:
            self.help.close()
        if self.overlay is self.toasts:
            self.overlay = None
        self.overlay = self.palette
        self.palette.open(prefix=prefix)

    def close_palette(self) -> None:
        self.palette.close()
        if self.overlay is self.palette:
            self.overlay = None

    def open_help(self) -> None:
        if self.modals.is_open:
            self.set_status(transient="Close the active dialog first")
            return
        if self.overlay is self.palette:
            self.close_palette()
        if self.overlay is self.toasts:
            self.overlay = None
        self.help.open()
        self.help_filtering = False
        self.overlay = self.help

    def close_help(self) -> None:
        self.help.close()
        self.help_filtering = False
        if self.overlay is self.help:
            self.overlay = None

    def toggle_notifications(self) -> None:
        if self.modals.is_open:
            return
        if self.overlay is self.toasts:
            self.overlay = None
            return
        if self.overlay is self.palette:
            self.close_palette()
        if self.overlay is self.help:
            self.close_help()
        self.overlay = self.toasts

    def open_modal(self, kind: str, **kwargs: Any) -> bool:
        if self.overlay is self.palette:
            self.close_palette()
        if self.overlay is self.help:
            self.close_help()
        if kind == "notifications":
            self.toggle_notifications()
            return True
        if kind == "onboarding":
            spec = onboarding_spec(self.store.onboarding_step())
        elif kind == "confirm":
            spec = confirm_spec(
                kwargs.get("title", "Confirm"),
                kwargs.get("body", ""),
                confirm_label=kwargs.get("confirm_label", "Confirm"),
                cancel_label=kwargs.get("cancel_label", "Cancel"),
                destructive=kwargs.get("destructive", True),
                meta={"callback": kwargs.get("on_confirm")},
            )
        elif kind == "input":
            spec = input_spec(
                kwargs.get("title", "Input"),
                kwargs.get("label", "Value"),
                value=kwargs.get("value", ""),
                placeholder=kwargs.get("placeholder", ""),
                body=kwargs.get("body", ""),
                confirm_label=kwargs.get("confirm_label", "Save"),
                validator=kwargs.get("validator"),
                meta={"callback": kwargs.get("on_submit")},
            )
        elif kind == "error":
            spec = error_spec(kwargs.get("title", "Error"), kwargs.get("body", ""))
        elif isinstance(kind, ModalSpec):
            spec = kind
        else:
            spec = ModalSpec(
                kind=str(kind),
                title=kwargs.get("title", str(kind).title()),
                body=kwargs.get("body", ""),
                buttons=kwargs.get("buttons", ()),
            )
        opened = self.modals.open(spec)
        if opened:
            self.toasts.set_modal_open(True)
        else:
            self.toasts.warning("Dialog queued", "Close the current dialog first")
        return opened

    def confirm(
        self,
        title: str,
        body: str,
        *,
        on_confirm: Optional[Callable[[], Any]] = None,
        confirm_label: str = "Confirm",
        cancel_label: str = "Cancel",
        destructive: bool = True,
    ) -> bool:
        return self.open_modal(
            "confirm",
            title=title,
            body=body,
            confirm_label=confirm_label,
            cancel_label=cancel_label,
            destructive=destructive,
            on_confirm=on_confirm,
        )

    def prompt(
        self,
        title: str,
        label: str,
        *,
        on_submit: Optional[Callable[[str], Any]] = None,
        value: str = "",
        placeholder: str = "",
        body: str = "",
        confirm_label: str = "Save",
        validator: Optional[Callable[[str], Optional[str]]] = None,
    ) -> bool:
        return self.open_modal(
            "input",
            title=title,
            label=label,
            value=value,
            placeholder=placeholder,
            body=body,
            confirm_label=confirm_label,
            validator=validator,
            on_submit=on_submit,
        )

    def _handle_modal_outcome(self, outcome: Optional[ModalOutcome]) -> None:
        if outcome is None:
            return
        if outcome.kind == "onboarding":
            if outcome.action == "next":
                already_complete = self.store.state.onboarding_complete
                completed = True if already_complete else self.store.advance_onboarding()
                if completed:
                    self.toasts.success("Onboarding complete", "Welcome to QWAN Studio")
                    if self.modals.active is not None:
                        self.modals.close("next")
                    self.toasts.set_modal_open(False)
                else:
                    self.modals.replace(onboarding_spec(self.store.onboarding_step()))
                    self.toasts.set_modal_open(True)
            elif outcome.action in ("skip", "cancel", "close"):
                self.store.complete_onboarding(complete=True)
                if self.modals.active is not None:
                    self.modals.close(outcome.action)
                self.toasts.set_modal_open(False)
            return
        if outcome.kind == "confirm":
            callback = outcome.payload.get("callback") if isinstance(outcome.payload, dict) else None
            if outcome.action == "confirm" and callable(callback):
                try:
                    callback()
                except Exception as exc:
                    self.toasts.error("Action failed", str(exc))
            return
        if outcome.kind == "input":
            callback = outcome.payload.get("callback") if isinstance(outcome.payload, dict) else None
            if outcome.action == "submit" and callable(callback):
                try:
                    callback(outcome.value)
                except Exception as exc:
                    self.toasts.error("Action failed", str(exc))
            return
        if outcome.kind == "error":
            return
        self.toasts.set_modal_open(False)

    def close_modal(self, action: str = "cancel") -> None:
        outcome = self.modals.cancel() if action == "cancel" else self.modals.close(action)
        if self.modals.active is None:
            self.toasts.set_modal_open(False)
        self._handle_modal_outcome(outcome)

    # -- key handling ------------------------------------------------------

    def handle_key(self, key: str) -> bool:
        """Process one key name; returns True when the frame should redraw."""

        key = str(key)
        if key == "Space":
            key = " "
        # Modal trap first.
        if self.modals.active is not None:
            return self._handle_modal_key(key)
        # Palette trap.
        if self.overlay is self.palette and self.palette.state.open:
            return self._handle_palette_key(key)
        if self.overlay is self.help and self.help.state.open:
            return self._handle_help_key(key)
        if self.overlay is self.toasts:
            if key in ("Esc", "F8", "q"):
                self.overlay = None
                return True
            if key == "Enter":
                latest = self.toasts.latest()
                if latest is not None:
                    self.toasts.activate(latest.id)
                return True
            return False

        if self.pending_chord:
            chord = self.pending_chord
            self.pending_chord = ""
            if chord == "g":
                targets = {
                    "h": "home",
                    "c": "compiler",
                    "t": "train",
                    "i": "inspect",
                    "r": "run",
                    "m": "chat",
                    "p": "plugins",
                    "d": "doctor",
                }
                if key in targets:
                    self.palette.context.navigate(targets[key])
                    self._update_status_context()
                    return True
                if key == "g":
                    self.palette.context.navigate("home")
                    self._update_status_context()
                    return True
            return True

        if key in ("Ctrl-K", "ctrl+k"):
            self.open_palette()
            return True
        if key == ":":
            self.open_palette(prefix=":")
            return True
        if key in ("?", "F1"):
            self.open_help()
            return True
        if key == "F2":
            self.palette.context.cycle_theme()
            return True
        if key in ("Ctrl-B", "ctrl+b"):
            self.store.toggle_sidebar()
            return True
        if key in ("Ctrl-\\", "ctrl+\\"):
            self.store.toggle_context()
            return True
        if key == "F8":
            self.toggle_notifications()
            return True
        if key in ("Ctrl-R", "ctrl+r"):
            self.set_status(transient="Refreshed", tone=Tone.INFO)
            return True
        if key in ("Ctrl-L", "ctrl+l"):
            self._on_redraw()
            return True
        if key in ("Ctrl-Q", "ctrl+q"):
            self.request_quit()
            return True
        if key == "g":
            self.pending_chord = "g"
            self.set_status(transient="g …")
            return True
        if key in ("[", "]") and self.screen is ScreenKind.WORKSPACE:
            self._cycle_tab(1 if key == "]" else -1)
            return True
        if key.startswith("Alt-"):
            try:
                index = int(key.split("-", 1)[1]) - 1
            except ValueError:
                index = -1
            view = self.views.list()
            if 0 <= index < len(view):
                self.palette.context.navigate(view[index].qualified_id)
                self._update_status_context()
                return True
        if self.screen is ScreenKind.RECENT:
            return self._handle_recent_key(key)
        if key in ("q",) and not self._text_like_focus():
            self.request_quit()
            return True
        if key == "Esc":
            if self.screen is ScreenKind.RECENT:
                self.screen = ScreenKind.WORKSPACE
                return True
            self.pending_chord = ""
            return False
        return False

    def _text_like_focus(self) -> bool:
        return False

    def _handle_modal_key(self, key: str) -> bool:
        state = self.modals.active
        if state is None:
            return False
        spec = state.spec
        if key == "Esc":
            self.close_modal("cancel")
            return True
        if key == "Tab":
            self.modals.move_focus(1)
            return True
        if key == "Shift-Tab":
            self.modals.move_focus(-1)
            return True
        if key in ("Up", "Down") and not spec.has_input:
            self.modals.move_focus(-1 if key == "Up" else 1)
            return True
        if key in ("Up", "Down") and spec.has_input and state.focus != "input":
            self.modals.move_focus(-1 if key == "Up" else 1)
            return True
        if key in ("PageUp", "PageDown"):
            self.modals.scroll(-5 if key == "PageUp" else 5)
            return True
        if key == "Enter":
            outcome = self.modals.activate()
            if self.modals.active is None:
                self.toasts.set_modal_open(False)
            self._handle_modal_outcome(outcome)
            return True
        if spec.has_input:
            if state.focus != "input":
                if key in ("Tab", "Shift-Tab"):
                    return True
                if len(key) == 1 and key.isprintable():
                    self.modals.focus("input")
                else:
                    return False
            if key == "Backspace":
                self.modals.backspace()
                return True
            if key == "Delete":
                self.modals.delete()
                return True
            if key == "Left":
                self.modals.move_cursor(-1)
                return True
            if key == "Right":
                self.modals.move_cursor(1)
                return True
            if key in ("Home", "Ctrl-A"):
                self.modals.move_cursor(0)
                return True
            if key in ("End", "Ctrl-E"):
                self.modals.move_cursor(10000)
                return True
            if key == "Ctrl-U":
                self.modals.set_input("")
                return True
            if len(key) == 1 and key.isprintable():
                self.modals.insert_text(key)
                return True
        return False

    def _handle_palette_key(self, key: str) -> bool:
        state = self.palette.state
        if key == "Esc":
            self.close_palette()
            return True
        if key in ("Ctrl-K", "ctrl+k"):
            self.close_palette()
            return True
        if key == "Enter":
            ok = self.palette.execute_selected()
            if not ok and self.palette.state.error:
                self.toasts.error("Command failed", self.palette.state.error)
            if not self.palette.state.open and self.overlay is self.palette:
                self.overlay = None
            return True
        if key == "Tab":
            self.palette.complete()
            return True
        if key in ("Up", "Ctrl-P"):
            self.palette.move(-1)
            return True
        if key in ("Down", "Ctrl-N"):
            self.palette.move(1)
            return True
        if key == "PageUp":
            self.palette.move(-8)
            return True
        if key == "PageDown":
            self.palette.move(8)
            return True
        if key == "Backspace":
            query = state.query[:-1]
            self.palette.set_query(query)
            return True
        if key == "Ctrl-U":
            self.palette.set_query("")
            return True
        if key == " ":
            self.palette.set_query(state.query + " ")
            return True
        if len(key) == 1 and key.isprintable():
            self.palette.set_query(state.query + key)
            return True
        return False

    def _handle_help_key(self, key: str) -> bool:
        if self.help_filtering:
            if key == "Esc":
                self.help_filtering = False
                self.help.set_query("")
                return True
            if key == "Backspace":
                self.help.set_query(self.help.state.query[:-1])
                return True
            if key == "Enter":
                self.help_filtering = False
                return True
            if len(key) == 1 and key.isprintable():
                self.help.set_query(self.help.state.query + key)
                return True
            return False
        if key == "Esc":
            self.close_help()
            return True
        if key == "/":
            self.help_filtering = True
            return True
        if key in ("Up", "k"):
            self.help.move(-1)
            return True
        if key in ("Down", "j"):
            self.help.move(1)
            return True
        if key == "PageUp":
            self.help.move(-10)
            return True
        if key == "PageDown":
            self.help.move(10)
            return True
        if key == "Enter":
            self.close_help()
            return True
        return False

    def _cycle_tab(self, delta: int) -> None:
        tabs = self._active_tabs()
        if not tabs:
            return
        current = self.store.state.active_tab
        ids = [tab.id for tab in tabs]
        if current not in ids:
            index = 0
        else:
            index = (ids.index(current) + delta) % len(ids)
        self.store.set_tabs(tabs, active=ids[index])

    def _handle_recent_key(self, key: str) -> bool:
        recents = self.store.recent_projects()
        if not recents:
            if key == "Esc":
                self.screen = ScreenKind.WORKSPACE
                return True
            return False
        if key in ("Up", "k"):
            self.recent_index = (self.recent_index - 1) % len(recents)
            return True
        if key in ("Down", "j"):
            self.recent_index = (self.recent_index + 1) % len(recents)
            return True
        if key == "Home":
            self.recent_index = 0
            return True
        if key == "End":
            self.recent_index = len(recents) - 1
            return True
        if key == "Enter":
            item = recents[self.recent_index % len(recents)]
            self.open_recent(item)
            return True
        if key == "p":
            item = recents[self.recent_index % len(recents)]
            self.store.toggle_pin_recent(item.path or item.name)
            return True
        if key == "x":
            item = recents[self.recent_index % len(recents)]
            self.store.remove_recent(item.path or item.name)
            self.recent_index = min(self.recent_index, max(0, len(self.store.recent_projects()) - 1))
            return True
        if key == "n":
            self.open_modal("onboarding")
            return True
        return False

    # -- project / recent --------------------------------------------------

    def open_recent(self, item: RecentProject) -> None:
        self.project_name = item.name
        self.project_path = item.path
        self.model_target = item.model_target
        self.store.record_recent(item)
        self._status = replace(self._status, project=self.project_name)
        self.palette.context.project_name = self.project_name
        self.palette.context.model_target = self.model_target
        self.screen = ScreenKind.WORKSPACE
        self.palette.context.navigate("home")
        self.toasts.success("Workspace opened", f"{item.name} · {item.model_target or item.path}")
        self._update_status_context()

    def show_recent(self) -> None:
        if self.modals.is_open:
            self.close_modal("cancel")
        self.overlay = None
        self.screen = ScreenKind.RECENT
        self.recent_index = 0
        self.set_status(context="recent projects")

    def show_workspace(self) -> None:
        self.screen = ScreenKind.WORKSPACE
        self.overlay = None
        self._update_status_context()

    def active_view(self) -> Optional[ViewSpec]:
        return self.views.resolve(self.palette.context.active_view)

    def _active_tabs(self) -> list[TabSpec]:
        view = self.active_view()
        view_id = view.qualified_id if view is not None else "home"
        tabs = tabs_for_view(view_id)
        saved = {tab.id: tab for tab in self.store.state.tabs}
        if saved:
            merged = []
            for tab in tabs:
                merged.append(saved.get(tab.id, tab))
            tabs = merged
        active = self.store.state.active_tab
        if active not in {t.id for t in tabs}:
            active = tabs[0].id
            self.store.state.active_tab = active
        return tabs

    # -- snapshot ----------------------------------------------------------

    def build_snapshot(self, width: Optional[int] = None, height: Optional[int] = None) -> ShellSnapshot:
        cols = max(1, int(width if width is not None else self.width))
        rows = max(1, int(height if height is not None else self.height))
        bp = Breakpoint.for_size(cols, rows)
        state = self.store.state
        layout = state.layout
        plan = compute_layout(
            cols,
            rows,
            sidebar_collapsed=layout.sidebar_collapsed,
            sidebar_width=layout.sidebar_width,
            context_visible=layout.context_visible,
            context_width=layout.context_width,
            show_tabs=True,
            show_keyhints=True,
        )
        view = self.active_view()
        view_id = view.qualified_id if view is not None else "home"
        view_title = view.title if view is not None else "Workspace"

        tabs = self._active_tabs() if self.screen is ScreenKind.WORKSPACE else []
        active_tab = state.active_tab
        if self.screen is ScreenKind.RECENT:
            view_title = "Recent projects"

        topbar = TopBarState(
            brand="QWAN",
            project=self.project_name,
            profile=self.profile if self.profile else "",
            screen_title=view_title,
            theme_chip=self.themes.current_name,
            palette_hint="Commands",
            palette_key="Ctrl-K",
            running=self._status.state is StatusState.RUNNING,
            no_project=not self.project_name,
        )
        crumbs = self._breadcrumbs(view, view_title)

        sidebar_items: list[SidebarItem] = []
        for candidate in self.views.list():
            active = candidate.qualified_id == view_id and self.screen is ScreenKind.WORKSPACE
            badge = ""
            tone = Tone.NEUTRAL
            if candidate.id == "train" and self._status.state is StatusState.RUNNING:
                badge = "● 1"
                tone = Tone.INFO
            sidebar_items.append(
                SidebarItem(
                    id=candidate.id,
                    label=candidate.title,
                    icon=candidate.icon,
                    badge=badge,
                    tone=tone,
                    active=active,
                )
            )
        sidebar = SidebarState(
            project_name=self.project_name,
            model_target=self.model_target,
            items=tuple(sidebar_items),
            recents=tuple(self.store.sidebar_recents()),
            version=self.version,
            health_warning=self.health_warning,
            no_project=not self.project_name,
            collapsed=layout.sidebar_collapsed or plan.sidebar_collapsed,
        )

        content_width = max(20, plan.main.width - 2 * max(1, plan.gutter))
        if self.screen is ScreenKind.RECENT:
            main_lines = build_recent_lines(self, content_width)
        elif self.screen is ScreenKind.WORKSPACE:
            main_lines = build_view_lines(self, view, content_width, plan)
        else:
            main_lines = build_view_lines(self, view, content_width, plan)

        context_lines = self._context_lines(view)

        status = replace(
            self._status,
            project=self.project_name,
            profile=self.profile,
            theme=self.themes.current_name,
            health_warning=self.health_warning,
        )
        if not status.context:
            status = replace(status, context=f"{view_title.lower()} · {self.project_name or 'no project'}")

        overlay = self.overlay
        modal = self.modals.active
        # Palette/help/notification overlays are exclusive; snapshot carries both
        # only if a modal somehow coexists (modal always wins focus).
        if overlay is not None and not getattr(overlay, "state", None):
            if overlay is self.palette and not self.palette.state.open:
                overlay = None
            elif overlay is self.help and not self.help.state.open:
                overlay = None

        hints = default_key_hints(self.screen, view_id)
        if bp is Breakpoint.NARROW:
            hints = (KeyHint("?", "help"), KeyHint("Ctrl-K", "commands"))

        return ShellSnapshot(
            width=cols,
            height=rows,
            breakpoint=bp,
            theme_name=self.themes.current_name,
            topbar=topbar,
            breadcrumbs=crumbs,
            sidebar=sidebar,
            tabs=tuple(tabs),
            active_tab=active_tab,
            main_lines=tuple(main_lines),
            context_lines=tuple(context_lines),
            key_hints=hints,
            status=status,
            toasts=tuple(self.toasts.visible),
            modal=modal,
            overlay=overlay,
            active_region=self.active_region,
            show_context=layout.context_visible,
            screen=self.screen,
        )

    def _breadcrumbs(self, view: Optional[ViewSpec], view_title: str) -> tuple[BreadcrumbSegment, ...]:
        crumbs: list[BreadcrumbSegment] = []
        if self.project_name:
            crumbs.append(BreadcrumbSegment(self.project_name, "home"))
        if self.model_target:
            crumbs.append(BreadcrumbSegment(self.model_target, "inspect"))
        if view is not None and self.screen is ScreenKind.WORKSPACE:
            crumbs.append(BreadcrumbSegment(view.title, view.qualified_id))
        elif self.screen is ScreenKind.RECENT:
            crumbs.append(BreadcrumbSegment("Recent projects", None))
        if not crumbs:
            crumbs.append(BreadcrumbSegment(view_title, None))
        return tuple(crumbs)

    def _context_lines(self, view: Optional[ViewSpec]) -> list[str]:
        lines: list[str] = []
        lines.append("PROJECT")
        lines.append(self.project_name or "No project")
        if self.model_target:
            lines.append(self.model_target)
        if self.project_path:
            lines.append(truncate_middle(self.project_path, 30, self.glyphs.ellipsis))
        lines.append("")
        lines.append("VIEW")
        lines.append(view.title if view is not None else "Recent projects")
        if view is not None and view.description:
            lines.extend(wrap(view.description, 30, max_lines=2))
        lines.append("")
        lines.append("SESSION")
        lines.append(f"theme   {self.themes.current_name}")
        lines.append(f"profile {self.profile or 'none'}")
        lines.append(f"keymap  {self.store.state.keymap}")
        lines.append(f"colour  {self.tier.value}")
        lines.append("")
        lines.append("KEYS")
        lines.append("Ctrl-K  commands")
        lines.append("? / F1  help")
        lines.append("Ctrl-B  sidebar")
        lines.append("Ctrl-\\  context")
        lines.append("F2      theme")
        lines.append("F8      notifications")
        if self.toasts.visible:
            lines.append("")
            lines.append("NOTIFICATIONS")
            for toast in self.toasts.visible[:3]:
                lines.append(f"{self.glyphs.tone_glyph(toast.tone)} {toast.title}")
        return lines

    # -- rendering ---------------------------------------------------------

    def render_canvas(
        self,
        width: Optional[int] = None,
        height: Optional[int] = None,
        *,
        plan: Optional[LayoutPlan] = None,
    ) -> Canvas:
        cols = int(width if width is not None else self.width)
        rows = int(height if height is not None else self.height)
        if plan is None:
            plan = self.current_layout(cols, rows)
        snapshot = self.build_snapshot(cols, rows)
        return render_snapshot(
            snapshot,
            theme=self.themes.current,
            resolver=self.resolver,
            glyphs=self.glyphs,
            plan=plan,
        )

    def render_plain(self, width: Optional[int] = None, height: Optional[int] = None) -> str:
        return self.render_canvas(width, height).to_plain()

    def render_rich(self, width: Optional[int] = None, height: Optional[int] = None) -> Any:
        return self.render_canvas(width, height).to_rich()

    def tick(self, *, now: Optional[float] = None) -> list[Toast]:
        return self.toasts.tick(now=now, modal_open=self.modals.is_open)

    def current_layout(self, width: Optional[int] = None, height: Optional[int] = None) -> LayoutPlan:
        state = self.store.state.layout
        return compute_layout(
            int(width if width is not None else self.width),
            int(height if height is not None else self.height),
            sidebar_collapsed=state.sidebar_collapsed,
            sidebar_width=state.sidebar_width,
            context_visible=state.context_visible,
            context_width=state.context_width,
        )


# ---------------------------------------------------------------------------
# Content builders
# ---------------------------------------------------------------------------

def _boxed_lines(glyphs: ShellGlyphs, title: str, body: Sequence[str], width: int) -> list[str]:
    inner = max(10, width - 2)
    content: list[str] = []
    for line in body:
        if line == "":
            content.append("")
            continue
        for wrapped in wrap(line, inner - 2) or [""]:
            content.append(" " + wrapped)
    return glyphs.boxed(content, width, title=title)


def build_view_lines(
    engine: ShellEngine,
    view: Optional[ViewSpec],
    width: int,
    plan: Optional[LayoutPlan] = None,
) -> list[str]:
    glyphs = engine.glyphs
    lines: list[str] = []
    if view is not None and callable(view.factory):
        try:
            custom = view.factory(engine.palette.context)
        except TypeError:
            try:
                custom = view.factory()
            except Exception as exc:
                custom = [f"! View error: {exc}"]
        except Exception as exc:
            custom = [f"! View error: {exc}"]
        if isinstance(custom, str):
            lines.extend(custom.splitlines())
        elif isinstance(custom, Iterable):
            for item in custom:
                if isinstance(item, str):
                    lines.extend(item.splitlines() or [""])
                else:
                    lines.append(str(item))
        return lines
    if view is None:
        view_id = "home"
        title = "Home"
        description = "Workspace overview"
    else:
        view_id = view.id
        title = view.title
        description = view.description
    project = engine.project_name or "no project"
    target = engine.model_target or "model.qms"

    if view_id == "home":
        lines.append(f"Ready when you are.  {project} · {target}")
        lines.append("")
        if not engine.project_name:
            lines.extend(
                _boxed_lines(
                    glyphs,
                    "Project",
                    [
                        "No project selected",
                        "Run `qwan init` in a terminal, or open a recent workspace.",
                        "",
                        "[ Open recent ]  [ Replay onboarding ]",
                    ],
                    max(24, min(width, 64)),
                )
            )
            lines.append("")
        else:
            lines.extend(
                _boxed_lines(
                    glyphs,
                    "Project",
                    [
                        f"{project} · {target}",
                        f"spec {target}   out compiled/{project}.qbin",
                        f"{glyphs.glyph('status_ready')} ready   {project} workspace",
                        "",
                        "[ Compile ]  [ Train ]  [ Inspect ]  [ Chat ]",
                    ],
                    max(24, min(width, 68)),
                )
            )
            lines.append("")
        lines.extend(
            _boxed_lines(
                glyphs,
                "Pipeline",
                [
                    f"{glyphs.glyph('status_ready')} Parse → {glyphs.glyph('status_ready')} Lower → {glyphs.glyph('status_ready')} Write",
                    f"{glyphs.glyph('status_running')} Ready for training",
                ],
                max(24, min(width, 52)),
            )
        )
        lines.append("")
        lines.append("Quick actions:  Ctrl-K Commands   ? Help   F2 Theme   F8 Notifications")
        return lines

    templates: dict[str, tuple[list[str], list[str]]] = {
        "compiler": (
            [
                f"Spec: {target}",
                "Compile the QWAN model spec into a runnable artifact.",
            ],
            [
                "No compile has run in this session.",
                "Run `qwan compile model.qms` or open the palette → Go: Compiler.",
            ],
        ),
        "train": (
            [
                "Training runs, checkpoints, and live metrics.",
                "Start a run from the CLI or the training dashboard.",
            ],
            [
                "No active training run.",
                "Checkpoints appear here after the first run.",
            ],
        ),
        "inspect": (
            [
                f"Model target: {target}",
                "Inspect tensors, graph structure, and validation details.",
            ],
            [
                "No compiled model loaded yet.",
                "Compile the spec first, then return to Inspect.",
            ],
        ),
        "run": (
            [
                f"Run inference with {project}.",
                "Jobs and recent outputs are listed here.",
            ],
            [
                "No run jobs yet.",
                "Use Ctrl-K → Run: Jobs after compiling a model.",
            ],
        ),
        "chat": (
            [
                f"Chat session for {project}.",
                "Prompts and partial responses stay visible while generating.",
            ],
            [
                "No messages in this session.",
                "Type in the composer to begin; Ctrl-C cancels a turn.",
            ],
        ),
        "plugins": (
            [
                "Installed plugins and discovered capabilities.",
                "Plugin errors stay contained to their pane.",
            ],
            [
                "No plugins installed yet.",
                "Register plugins through the palette registry or CLI.",
            ],
        ),
        "doctor": (
            [
                "Environment, terminal, and model health checks.",
                "Warnings are summarized in the status bar.",
            ],
            [
                f"{glyphs.glyph('status_ready')} No doctor issues recorded in this session.",
                "Run `qwan doctor` for the full report.",
            ],
        ),
    }
    intro, empty = templates.get(view_id, ([description or f"{title} view"], ["Nothing here yet."]))
    lines.append(f"{title}")
    for line in intro:
        lines.append(line)
    lines.append("")
    lines.extend(
        _boxed_lines(
            glyphs,
            title,
            empty + ["", "[ Refresh ]  [ Open in CLI ]"],
            max(24, min(width, 68)),
        )
    )
    lines.append("")
    lines.append(f"{glyphs.glyph('info')} Integration point: register content with ViewRegistry or supply a factory.")
    return lines


def build_recent_lines(engine: ShellEngine, width: int) -> list[str]:
    glyphs = engine.glyphs
    recents = engine.store.recent_projects()
    lines: list[str] = ["Recent projects", ""]
    if not recents:
        lines.extend(
            _boxed_lines(
                glyphs,
                "Recent projects",
                [
                    f"{glyphs.glyph('ring')} No recent projects yet",
                    "Open a project with `qwan studio <path>` or initialize one with `qwan init`.",
                    "",
                    "[ Replay onboarding ]",
                ],
                max(24, min(width, 68)),
            )
        )
        return lines
    for index, item in enumerate(recents[:12]):
        selected = index == engine.recent_index
        marker = glyphs.glyph("active_bar") if selected else " "
        pin = glyphs.glyph("pin") if item.pinned else " "
        label = item.name
        target = item.model_target or item.path
        line = f"{marker} {pin} {label}  ·  {target}"
        if selected:
            line = f"{marker} {pin} {label}  ·  {target}   [Enter open]"
        lines.append(truncate(line, max(20, width), glyphs.ellipsis))
    lines.append("")
    lines.append("↑↓ select · Enter open · p pin · x remove · Esc back · n replay onboarding")
    return lines


__all__ = [
    "ShellEngine",
    "build_recent_lines",
    "build_view_lines",
    "default_key_hints",
    "tabs_for_view",
]
