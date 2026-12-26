"""Integration helpers binding the palette to the Studio shell engine.

These helpers are intentionally defensive: they work with the Run 3
``ShellEngine`` attributes when present and degrade to context-only behavior
for headless/plain hosts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional

from .controller import PaletteController
from .models import PaletteEntry, PaletteState
from .registry import request_action


@dataclass(frozen=True)
class PaletteHelpEntry:
    """Minimal help-overlay row derived from a palette command."""

    id: str
    title: str
    keys: tuple[str, ...]
    description: str
    group: str
    enabled: bool
    disabled_reason: str = ""
    plugin: str = ""


def attach_to_engine(engine: Any) -> PaletteController:
    """Return the engine's palette controller, creating and wiring one if absent."""

    existing = getattr(engine, "palette", None)
    if isinstance(existing, PaletteController):
        controller = existing
    elif existing is not None and hasattr(existing, "context") and hasattr(existing, "model"):
        controller = existing  # type: ignore[assignment]
    else:
        context = getattr(engine, "context", None)
        if context is None:
            context = _context_from_engine(engine)
        controller = PaletteController(context)
        try:
            setattr(engine, "palette", controller)
        except Exception:
            pass
    wire_engine_handler(engine, controller)
    return controller


def _context_from_engine(engine: Any) -> Any:
    try:
        from ..registry import ShellViewContext  # type: ignore

        context = ShellViewContext(
            store=getattr(engine, "store", None),
            views=getattr(engine, "views", None),
            commands=getattr(engine, "commands", None),
        ) if getattr(engine, "store", None) is not None else None
        if context is not None:
            return context
    except Exception:
        pass
    return SimplePaletteContext(
        store=getattr(engine, "store", None),
        views=getattr(engine, "views", None),
        commands=getattr(engine, "commands", None),
    )


@dataclass
class SimplePaletteContext:
    """Fallback context for hosts that do not provide ShellViewContext."""

    store: Any = None
    views: Any = None
    commands: Any = None
    status: Any = None
    active_view: str = "home"
    project_name: str = ""
    model_target: str = ""
    on_navigate: Optional[Callable[[str], Any]] = None
    on_status: Optional[Callable[[Any], Any]] = None
    on_toast: Optional[Callable[..., Any]] = None
    on_palette: Optional[Callable[..., Any]] = None
    extra: dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.extra is None:
            self.extra = {}

    def navigate(self, view_id: str) -> bool:
        if self.views is not None and hasattr(self.views, "resolve"):
            view = self.views.resolve(view_id)
            if view is None:
                return False
            self.active_view = getattr(view, "qualified_id", view_id)
        else:
            self.active_view = str(view_id)
        if callable(self.on_navigate):
            self.on_navigate(self.active_view)
        return True

    def set_status(self, *, message: str = "", **changes: Any) -> Any:
        self.status = message or self.status
        if callable(self.on_status):
            self.on_status(self.status)
        return self.status

    def notify(self, title: str, message: str = "", **kwargs: Any) -> None:
        if callable(self.on_toast):
            try:
                self.on_toast(title, message, **kwargs)
            except TypeError:
                self.on_toast(title, message)

    def invoke(self, action_id: str) -> Any:
        if self.commands is not None and hasattr(self.commands, "get"):
            action = self.commands.get(action_id)
            if action is None:
                return None
            callback = getattr(action, "callback", None)
            if callable(callback):
                try:
                    return callback(self)
                except TypeError:
                    return callback()
        return None


def wire_engine_handler(engine: Any, controller: PaletteController) -> None:
    """Bind ``context.extra['palette_action_handler']`` to engine operations.

    Engine attributes are matched by action id (dots and dashes normalized to
    underscores) only when callable; otherwise the request falls through to
    the registered shell command or the pending-action queue.
    """

    context = controller.context
    extra = getattr(context, "extra", None)
    if not isinstance(extra, dict):
        return

    def handler(action_id: str, values: Mapping[str, Any]) -> Any:
        method = _engine_method_for(engine, action_id)
        if callable(method):
            try:
                return method(dict(values))
            except TypeError:
                try:
                    return method(**dict(values))
                except TypeError:
                    return method()
        commands = getattr(engine, "commands", None)
        invoke = getattr(context, "invoke", None)
        if commands is not None and callable(invoke):
            try:
                if commands.get(action_id) is not None:
                    return invoke(action_id)
            except Exception:
                pass
        return request_action_without_handler(context, action_id, values)

    extra["palette_action_handler"] = handler


def _engine_method_for(engine: Any, action_id: str) -> Optional[Callable[..., Any]]:
    candidates = [
        action_id,
        action_id.replace(".", "_").replace("-", "_").replace(":", "_"),
        action_id.split(".")[-1].replace("-", "_").replace(":", "_"),
        action_id.split(":")[-1].replace("-", "_"),
    ]
    for name in candidates:
        method = getattr(engine, name, None)
        if callable(method):
            return method
    palette_methods = getattr(engine, "palette_actions", None)
    if isinstance(palette_methods, Mapping):
        method = palette_methods.get(action_id)
        if callable(method):
            return method
    return None


def request_action_without_handler(
    context: Any, action_id: str, values: Mapping[str, Any]
) -> Any:
    extra = getattr(context, "extra", None)
    if isinstance(extra, dict):
        extra["pending_palette_action"] = {"id": action_id, "arguments": dict(values)}
    notify = getattr(context, "notify", None)
    if callable(notify):
        try:
            notify("Command queued", f"Requested {action_id}")
        except Exception:
            pass
    return None


def consume_pending_action(context: Any) -> Optional[dict[str, Any]]:
    """Pop and return the last queued palette request, if any."""

    extra = getattr(context, "extra", None)
    if not isinstance(extra, dict):
        return None
    pending = extra.pop("pending_palette_action", None)
    return dict(pending) if isinstance(pending, Mapping) else None


def refresh_context(controller: PaletteController, engine: Any) -> None:
    """Mirror engine project/model/active-view state into the palette context."""

    context = controller.context
    for attr in ("active_view", "project_name", "model_target", "profile", "version"):
        value = getattr(engine, attr, None)
        if value is not None:
            try:
                setattr(context, attr, value)
            except Exception:
                pass
    if controller.state.open:
        controller.model.refresh_enablement()


def help_entries(controller: PaletteController) -> list[PaletteHelpEntry]:
    """Build help overlay rows from current palette entries."""

    out: list[PaletteHelpEntry] = []
    for entry in controller.model.all_entries():
        out.append(
            PaletteHelpEntry(
                id=entry.id,
                title=entry.title,
                keys=entry.keys,
                description=entry.subtitle,
                group=entry.group_name,
                enabled=entry.enabled,
                disabled_reason=entry.disabled_reason,
                plugin=entry.plugin,
            )
        )
    return out


def handle_engine_key(engine: Any, key: str) -> bool:
    """Route a shell key through the attached palette controller."""

    controller = getattr(engine, "palette", None)
    if not isinstance(controller, PaletteController):
        return False
    handled = controller.handle_key(key)
    if handled:
        if controller.state.open:
            try:
                engine.overlay = controller
            except Exception:
                pass
        elif getattr(engine, "overlay", None) is controller:
            try:
                engine.overlay = None
            except Exception:
                pass
        redraw = getattr(engine, "render_canvas", None)
        if callable(redraw):
            # Renderers pull fresh state on next frame; no forced repaint here.
            pass
    return handled


def status_hint(state: PaletteState, *, ascii_only: bool = False) -> str:
    """One-line status-bar discoverability hint reflecting palette state."""

    if state.confirm is not None:
        return "Confirm: y accept · n/Esc cancel (default Cancel)"
    if state.argument_prompt is not None:
        return "Arguments: fill fields · Enter submit · Esc cancel"
    if state.error:
        code = f"[{state.error_code}] " if state.error_code else ""
        return f"error{code}{state.error}"
    if state.loading:
        return state.loading_label or "Loading commands…"
    if state.inline_help:
        return state.inline_help
    return "Ctrl-K commands" if ascii_only else "Ctrl-K commands · : command mode"


__all__ = [
    "PaletteHelpEntry",
    "SimplePaletteContext",
    "attach_to_engine",
    "consume_pending_action",
    "handle_engine_key",
    "help_entries",
    "refresh_context",
    "request_action_without_handler",
    "status_hint",
    "wire_engine_handler",
]
