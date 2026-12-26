"""Toast and ToastStack: transient notifications with timed auto-dismiss.

A :class:`Toast` is a small framed message with a semantic tone
(``info``/``success``/``warning``/``error``/``neutral``), an optional action
button and an optional auto-dismiss timeout.  :class:`ToastStack` (also exported
as :class:`ToastHost`) arranges several toasts in a scrollable, selectable
stack.  Timers only advance through :meth:`Toast.tick` / :meth:`ToastStack.tick`
so hosts stay in control of the clock and tests never depend on wall time.
Hovering a toast pauses its timer; keyboard and mouse interaction remain fully
available without colour, and all timers become inert under reduced motion
(hosts can still dismiss manually).
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width, wrap_text


_TONE_TOKENS: Dict[str, Tuple[str, str]] = {
    "neutral": ("text", "neutral_soft"),
    "default": ("text", "neutral_soft"),
    "info": ("info", "info_soft"),
    "success": ("success", "success_soft"),
    "ok": ("success", "success_soft"),
    "warning": ("warning", "warning_soft"),
    "warn": ("warning", "warning_soft"),
    "error": ("error", "error_soft"),
    "danger": ("error", "error_soft"),
    "accent": ("accent", "accent_soft"),
    "muted": ("text_muted", "surface_raised"),
}

_TONE_ICONS: Dict[str, Tuple[str, str]] = {
    "neutral": ("info", "i"),
    "default": ("info", "i"),
    "info": ("info", "i"),
    "success": ("success", "+"),
    "ok": ("success", "+"),
    "warning": ("warning", "!"),
    "warn": ("warning", "!"),
    "error": ("error", "x"),
    "danger": ("error", "x"),
    "accent": ("info", "i"),
    "muted": ("info", "i"),
}


def _normalize_tone(tone: Any) -> str:
    key = str(tone or "neutral").strip().lower()
    return key if key in _TONE_TOKENS else "neutral"


def _format_seconds(ms: float) -> str:
    seconds = max(0.0, float(ms)) / 1000.0
    if seconds >= 10:
        return f"{int(round(seconds))}s"
    if seconds >= 1:
        return f"{seconds:.0f}s" if abs(seconds - round(seconds)) < 0.25 else f"{seconds:.1f}s"
    return f"{max(0.1, seconds):.1f}s"


class Toast(Widget):
    """A single transient notification.

    ``duration_ms`` of ``None`` or ``0`` makes the toast persistent.  Call
    :meth:`tick` with elapsed milliseconds to count down; hovering or calling
    :meth:`set_paused` pauses the countdown.  When the timer reaches zero the
    toast calls :meth:`dismiss` exactly once.
    """

    widget_name = "Toast"
    focusable = True

    def __init__(
        self,
        message: str = "",
        *,
        title: str = "",
        tone: str = "info",
        duration_ms: Optional[float] = 5000.0,
        dismissible: bool = True,
        action_label: str = "",
        close_on_action: bool = True,
        border: str = "rounded",
        width: Optional[int] = None,
        paused: bool = False,
        id: str = "",
        on_action: Optional[Callable[..., Any]] = None,
        on_dismiss: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.message = str(message)
        self.title = str(title)
        if self.title and self._accessible_label is None:
            self._accessible_label = self.title
        elif self.message and self._accessible_label is None:
            self._accessible_label = self.message
        self.tone = _normalize_tone(tone)
        duration = None if duration_ms is None else float(duration_ms)
        self.duration_ms: Optional[float] = duration if duration is not None and duration > 0 else None
        self.remaining_ms: Optional[float] = self.duration_ms
        self.dismissible = bool(dismissible)
        self.action_label = str(action_label)
        self.close_on_action = bool(close_on_action)
        self.border = str(border or "rounded")
        self.width = int(width) if width is not None else None
        self.paused = bool(paused)
        self.id = str(id)
        self.on_action = on_action
        self.on_dismiss = on_dismiss
        self.dismissed = False
        self.dismissed_reason = ""
        self._action_row: Optional[int] = None

    # -- data / state ------------------------------------------------------
    def set_message(
        self,
        message: Any,
        *,
        title: Optional[str] = None,
        tone: Optional[str] = None,
        duration_ms: Optional[float] = None,
        restart_timer: bool = False,
    ) -> "Toast":
        self.message = str(message if message is not None else "")
        if title is not None:
            self.title = str(title)
        if tone is not None:
            self.tone = _normalize_tone(tone)
        if duration_ms is not None:
            duration = float(duration_ms)
            self.duration_ms = duration if duration > 0 else None
            if restart_timer or self.remaining_ms is None or self.remaining_ms > self.duration_ms:
                self.remaining_ms = self.duration_ms
        elif restart_timer:
            self.remaining_ms = self.duration_ms
        self.dismissed = False
        self.dismissed_reason = ""
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            self.set_message(
                value.get("message", value.get("text", self.message)),
                title=value.get("title") if "title" in value else None,
                tone=value.get("tone", value.get("severity")) if ("tone" in value or "severity" in value) else None,
                duration_ms=value.get("duration_ms") if "duration_ms" in value else None,
                restart_timer=bool(value.get("restart_timer", False)),
            )
            if "action_label" in value:
                self.action_label = str(value.get("action_label") or "")
            if "dismissible" in value:
                self.dismissible = bool(value.get("dismissible"))
            self.refresh()
            return
        self.set_message(value)

    def set_paused(self, paused: bool = True) -> "Toast":
        self.paused = bool(paused)
        self.refresh()
        return self

    def set_tone(self, tone: str) -> "Toast":
        self.tone = _normalize_tone(tone)
        self.refresh()
        return self

    # -- timer -------------------------------------------------------------
    @property
    def timer_paused(self) -> bool:
        return bool(self.paused or self.hovered)

    def tick(self, dt_ms: float = 100.0) -> bool:
        """Advance the auto-dismiss timer.  Returns True when repaint is due."""
        if self.dismissed or self.remaining_ms is None or self.state == "disabled":
            return False
        if self.timer_paused or self.resolver.reduced_motion:
            # Reduced motion freezes animated affordances; timers still
            # advance only when a host explicitly opts in via tick.
            if self.timer_paused:
                return False
        delta = max(0.0, float(dt_ms))
        if delta <= 0:
            return False
        before = self.remaining_ms
        self.remaining_ms = max(0.0, before - delta)
        changed = self.remaining_ms != before
        if self.remaining_ms <= 0:
            self.dismiss("timeout")
            return True
        if changed:
            self.refresh()
        return changed

    # -- actions -----------------------------------------------------------
    def activate(self) -> bool:
        """Invoke the action callback (and optionally close the toast)."""
        if self.disabled or self.dismissed:
            return False
        if not self.action_label:
            return False
        self._emit_action()
        if self.close_on_action:
            self.dismiss("action")
        self.refresh()
        return True

    def _emit_action(self) -> None:
        if self.on_action is None:
            return
        try:
            self.on_action(self)
        except TypeError:
            try:
                self.on_action(self.action_label, self)
            except TypeError:
                try:
                    self.on_action(self.action_label)
                except TypeError:
                    self.on_action()

    def dismiss(self, reason: str = "dismiss") -> bool:
        """Dismiss once and notify ``on_dismiss``."""
        if self.dismissed:
            return False
        self.dismissed = True
        self.dismissed_reason = str(reason)
        if self.on_dismiss is not None:
            try:
                self.on_dismiss(self, reason)
            except TypeError:
                try:
                    self.on_dismiss(reason)
                except TypeError:
                    self.on_dismiss()
        self.refresh()
        return True

    # -- styling -----------------------------------------------------------
    def _tone(self) -> Tuple[str, str]:
        return _TONE_TOKENS.get(self.tone, _TONE_TOKENS["neutral"])

    def _state_token(self) -> str:
        if self.state == "disabled":
            return "text_subtle"
        if self.state == "error":
            return "error"
        if self.state == "loading":
            return "info"
        return self._tone()[0]

    def _accent_style(self, *, bold: bool = False, bg: Optional[str] = None) -> str:
        token = self._state_token()
        dim = self.state == "disabled"
        if self.state == "focus":
            token = "focus"
            bold = True
            bg = bg or "focus_soft"
        elif self.state == "active":
            token = "accent"
            bg = bg or "accent_soft"
            bold = True
        elif self.state == "hover" and bg is None:
            bg = "hover"
        return self.style(token, bg=bg, bold=bold, dim=dim)

    def _surface(self) -> str:
        if self.state == "disabled":
            return "surface_raised"
        if self.state == "error":
            return "error_soft"
        if self.state == "loading":
            return "info_soft"
        return self._tone()[1]

    def _icon(self) -> str:
        token, fallback = _TONE_ICONS.get(self.tone, _TONE_ICONS["neutral"])
        if self.state == "error":
            name, default = "error", "x"
        elif self.state == "loading":
            name, default = "static_spinner" if self.reduced_motion else "running", "*"
        elif self.state == "disabled":
            name, default = "idle", "."
        else:
            name, default = token, fallback
        return self.resolver.glyph(name, default)

    def _status_text(self) -> str:
        parts: List[str] = []
        if self.remaining_ms is not None:
            if self.timer_paused:
                parts.append(f"paused {_format_seconds(self.remaining_ms)}")
            else:
                parts.append(_format_seconds(self.remaining_ms))
        if self.action_label:
            enter = self.resolver.glyph("enter", "Enter")
            action = self.resolver.glyph("toast_action", ">")
            parts.append(f"{action} {self.action_label} [{enter}]")
        if self.dismissible:
            parts.append("esc dismiss")
        return "  ".join(parts)

    # -- rendering ---------------------------------------------------------
    def _render_compact(self, outer: int) -> List[Line]:
        token = self._state_token()
        line = Line()
        icon = self._icon()
        style = self.style(token, bold=self.state in {"focus", "active", "error"})
        line.add(f"{icon} ", style)
        text = self.message or self.title
        if self.title and self.message:
            text = f"{self.title}: {self.message}"
        room = max(1, outer - display_width(icon) - 1)
        line.add(self.resolver.truncate(text.replace("\n", " "), room), self.style("text_muted" if self.state == "disabled" else "text"))
        lines = [line.truncate(outer)]
        status = self._status_text()
        if status and outer >= 12:
            hint = Line("  " + self.resolver.truncate(status, max(1, outer - 2)), self.style("text_subtle"))
            self._action_row = len(lines)
            lines.append(hint)
        else:
            self._action_row = None
        return lines

    def _render(self, width: int) -> List[Line]:
        outer = min(self.width, width) if self.width is not None else width
        outer = max(1, int(outer))
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width, self.message or self.error)
        if self.state == "empty":
            return self.empty_lines(width, self.empty_text if self.message else None)

        if outer < 14 or self.border in {"none"}:
            return self._render_compact(outer)

        chars = self.resolver.box_chars("ascii" if self.border in {"none", "ascii"} else self.border)
        border_style = self._accent_style(bold=self.state in {"focus", "active", "error"})
        title_style = self._accent_style(bold=True)
        body_style = self.style("text", dim=self.state == "disabled")
        muted_style = self.style("text_subtle", dim=self.state == "disabled")

        lines: List[Line] = []
        inner = max(0, outer - 2)
        title_text = ""
        if self.title:
            icon = self._icon()
            title_text = f" {icon} {self.title} "
        elif self.tone not in {"neutral", "default"}:
            icon = self._icon()
            title_text = f" {icon} {self.tone.capitalize()} "

        top = Line()
        top.add(chars["tl"], border_style)
        if title_text and inner >= 4:
            title_text = self.resolver.truncate(title_text, max(1, inner - 2))
            top.add(chars["h"], border_style)
            top.add(title_text, title_style)
            used = display_width(title_text) + 2
            remaining = max(0, outer - used - 1)
            top.add(chars["h"] * remaining, border_style)
        else:
            top.add(chars["h"] * inner, border_style)
        top.add(chars["tr"], border_style)
        lines.append(top.truncate(outer))

        content_width = max(1, outer - 4)
        message_lines: List[Line] = []
        raw_message = self.message or (self.title if not self.message else "")
        if raw_message:
            for raw in raw_message.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
                wrapped = wrap_text(raw, content_width) if raw else [""]
                for chunk in wrapped or [""]:
                    row = Line()
                    row.add(chars["v"], border_style)
                    row.add(" ", body_style)
                    padded = self.resolver.pad(self.resolver.truncate(chunk, content_width), content_width)
                    row.add(padded, body_style)
                    row.add(" ", body_style)
                    row.add(chars["v"], border_style)
                    message_lines.append(row.truncate(outer))
        else:
            row = Line()
            row.add(chars["v"] + " " + " " * content_width + " " + chars["v"], border_style)
            message_lines.append(row.truncate(outer))
        lines.extend(message_lines)

        status = self._status_text()
        if status:
            hint = Line()
            hint.add(chars["v"], border_style)
            hint.add(" ", body_style)
            status_text = self.resolver.truncate(status, content_width)
            if self.action_label:
                # Split action prefix from timing/dismiss hints so the action
                # button gets the accent style.
                action_part = f"{self.resolver.glyph('toast_action', '>')} {self.action_label}"
                if status_text.startswith("paused ") and action_part in status_text:
                    prefix, rest = status_text.split(action_part, 1)
                    hint.add(self.resolver.pad(prefix, min(content_width, display_width(prefix))), muted_style)
                    used = display_width(prefix)
                    room = max(0, content_width - used)
                    shown = action_part[:room]
                    self._action_row = len(lines)
                    hint.add(shown, self._accent_style(bold=True, bg="selection" if self.state == "focus" else None))
                    tail = rest[: max(0, room - display_width(shown))]
                    hint.add(tail, muted_style)
                    hint.add(" " * max(0, content_width - used - display_width(shown) - display_width(tail)), body_style)
                else:
                    at = status_text.find(action_part)
                    if at >= 0:
                        before = status_text[:at]
                        after = status_text[at + len(action_part) :]
                        self._action_row = len(lines)
                        hint.add(before, muted_style)
                        hint.add(action_part, self._accent_style(bold=True, bg="selection" if self.state == "focus" else None))
                        after = after[: max(0, content_width - display_width(before) - display_width(action_part))]
                        hint.add(after, muted_style)
                        hint.add(
                            " " * max(0, content_width - display_width(before) - display_width(action_part) - display_width(after)),
                            body_style,
                        )
                    else:
                        hint.add(self.resolver.pad(status_text, content_width), muted_style)
            else:
                hint.add(self.resolver.pad(status_text, content_width), muted_style)
            hint.add(" ", body_style)
            hint.add(chars["v"], border_style)
            lines.append(hint.truncate(outer))
        else:
            self._action_row = None

        bottom = Line()
        bottom.add(chars["bl"] + chars["h"] * inner + chars["br"], border_style)
        lines.append(bottom.truncate(outer))
        return lines

    # -- interaction -------------------------------------------------------
    def _handle_key(self, key: str) -> bool:
        if key in {"enter", "space"}:
            if self.action_label:
                return self.activate()
            if self.dismissible:
                return self.dismiss("key")
            return False
        if key in {"escape", "delete", "backspace"}:
            if self.dismissible:
                return self.dismiss("key")
            return False
        return super()._handle_key(key)

    def _handle_click(self, row: int, col: int) -> bool:
        if not self.dismissible and not self.action_label:
            return False
        if self.action_label:
            return self.activate()
        return self.dismiss("click")

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "alert"
        info["tone"] = self.tone
        info["message"] = self.message
        if self.title:
            info["title"] = self.title
        if self.action_label:
            info["action"] = self.action_label
        if self.duration_ms is not None:
            info["duration_ms"] = self.duration_ms
            info["remaining_ms"] = self.remaining_ms
            info["paused"] = self.timer_paused
        info["dismissed"] = self.dismissed
        return info

    def describe(self) -> str:
        label = self.title or self.accessible_label
        pieces = [f"{label}: {self.state}, {self.tone}"]
        if self.message:
            text = self.message.replace("\n", " ")
            if len(text) > 80:
                text = text[:77] + "..."
            pieces.append(text)
        if self.action_label:
            pieces.append(f"action {self.action_label}")
        if self.duration_ms is not None:
            status = "paused" if self.timer_paused else f"{_format_seconds(self.remaining_ms or 0)} remaining"
            pieces.append(status)
        if self.dismissed:
            pieces.append("dismissed")
        return ", ".join(pieces)


class ToastStack(Widget):
    """Vertical stack of toasts with scrolling and keyboard navigation.

    Up/Down (``j``/``k``) select a visible toast, Home/End jump, Enter/Space
    activates the selected toast's action, and Escape/Delete dismisses the
    selected toast.  Clicking a toast selects and activates (or dismisses) it.
    Hovering pauses only the hovered toast's timer.  ``max_visible`` limits the
    window; the stack scrolls to keep the selected toast in view.
    """

    widget_name = "ToastStack"
    focusable = True

    def __init__(
        self,
        toasts: Any = None,
        *,
        items: Any = None,
        label: str = "",
        width: Optional[int] = None,
        max_visible: int = 3,
        selected: int = 0,
        default_duration_ms: Optional[float] = 5000.0,
        on_action: Optional[Callable[..., Any]] = None,
        on_dismiss: Optional[Callable[..., Any]] = None,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.width = int(width) if width is not None else None
        self.max_visible = max(1, int(max_visible))
        self.default_duration_ms = default_duration_ms
        self.on_action = on_action
        self.on_dismiss = on_dismiss
        self.selected = max(0, int(selected))
        self.hover_index: Optional[int] = None
        self.scroll_offset = 0
        self._toasts: List[Toast] = []
        self._next_id = 0
        self._row_map: List[Tuple[int, int, int]] = []  # (toast index, start row, end row)
        self._row_start = 0
        source = toasts if toasts is not None else items
        if source is not None:
            self.set_toasts(source)
        self._clamp_selected()

    # -- data API ----------------------------------------------------------
    @property
    def toasts(self) -> List[Toast]:
        return list(self._toasts)

    def __len__(self) -> int:
        return len(self._toasts)

    def _next_identifier(self) -> str:
        self._next_id += 1
        return f"toast-{self._next_id}"

    def _make_toast(self, entry: Any, defaults: Optional[Mapping[str, Any]] = None) -> Toast:
        defaults = dict(defaults or {})
        if isinstance(entry, Toast):
            toast = entry
        elif isinstance(entry, Mapping):
            options = dict(defaults)
            options.update(entry)
            message = options.get("message", options.get("text", options.get("body", "")))
            duration = options.get("duration_ms", self.default_duration_ms)
            toast = Toast(
                str(message if message is not None else ""),
                title=str(options.get("title", "") or ""),
                tone=str(options.get("tone", options.get("severity", "info")) or "info"),
                duration_ms=duration,
                dismissible=bool(options.get("dismissible", True)),
                action_label=str(options.get("action_label", options.get("action", "")) or ""),
                close_on_action=bool(options.get("close_on_action", True)),
                border=str(options.get("border", "rounded") or "rounded"),
                width=options.get("width"),
                paused=bool(options.get("paused", False)),
                id=str(options.get("id", "") or ""),
                theme=self.resolver,
            )
        elif isinstance(entry, (tuple, list)) and entry:
            message = entry[0]
            tone = entry[1] if len(entry) > 1 and entry[1] else defaults.get("tone", "info")
            title = entry[2] if len(entry) > 2 and entry[2] else defaults.get("title", "")
            duration = entry[3] if len(entry) > 3 else defaults.get("duration_ms", self.default_duration_ms)
            toast = Toast(
                str(message),
                title=str(title or ""),
                tone=str(tone or "info"),
                duration_ms=duration,
                theme=self.resolver,
            )
        else:
            toast = Toast(
                str(entry if entry is not None else ""),
                title=str(defaults.get("title", "") or ""),
                tone=str(defaults.get("tone", "info") or "info"),
                duration_ms=defaults.get("duration_ms", self.default_duration_ms),
                theme=self.resolver,
            )
        if not toast.id:
            toast.id = self._next_identifier()
        return toast

    def add(self, entry: Any = "", **kwargs: Any) -> Toast:
        """Append a toast.  ``entry`` may be text, a mapping or a Toast."""
        user_action = kwargs.pop("on_action", None)
        user_dismiss = kwargs.pop("on_dismiss", None)
        existing_action = None
        existing_dismiss = None
        if isinstance(entry, Toast):
            toast = entry
            existing_action = toast.on_action
            existing_dismiss = toast.on_dismiss
            if kwargs:
                # Explicit keyword overrides update a supplied toast.
                if "message" in kwargs:
                    toast.message = str(kwargs["message"])
                if "title" in kwargs:
                    toast.title = str(kwargs["title"])
                if "tone" in kwargs:
                    toast.tone = _normalize_tone(kwargs["tone"])
                if "duration_ms" in kwargs:
                    duration = kwargs["duration_ms"]
                    toast.duration_ms = float(duration) if duration and float(duration) > 0 else None
                    toast.remaining_ms = toast.duration_ms
                if "action_label" in kwargs:
                    toast.action_label = str(kwargs["action_label"] or "")
                if "dismissible" in kwargs:
                    toast.dismissible = bool(kwargs["dismissible"])
                if "paused" in kwargs:
                    toast.paused = bool(kwargs["paused"])
        else:
            if isinstance(entry, Mapping):
                options = dict(entry)
                if user_action is None:
                    user_action = options.pop("on_action", None)
                else:
                    options.pop("on_action", None)
                if user_dismiss is None:
                    user_dismiss = options.pop("on_dismiss", None)
                else:
                    options.pop("on_dismiss", None)
                options.update(kwargs)
                toast = self._make_toast(options)
            else:
                options = dict(kwargs)
                options["message"] = entry
                toast = self._make_toast(options)
        if not toast.id:
            toast.id = self._next_identifier()

        def handle_dismiss(*args: Any, _toast: Toast = toast) -> None:
            callback = user_dismiss if user_dismiss is not None else existing_dismiss
            if callback is not None:
                try:
                    callback(*args)
                except TypeError:
                    try:
                        callback(_toast, args[1] if len(args) > 1 else "")
                    except TypeError:
                        try:
                            callback(_toast)
                        except TypeError:
                            try:
                                callback()
                            except Exception:
                                pass
                except Exception:
                    pass
            self._remove_toast(_toast, notify=True)

        def handle_action(*args: Any, _toast: Toast = toast) -> None:
            callback = user_action if user_action is not None else existing_action
            if callback is not None:
                try:
                    callback(*args)
                except TypeError:
                    try:
                        callback(_toast, _toast.action_label)
                    except TypeError:
                        try:
                            callback(_toast)
                        except TypeError:
                            try:
                                callback()
                            except Exception:
                                pass
            if self.on_action is not None:
                try:
                    self.on_action(_toast)
                except TypeError:
                    try:
                        self.on_action(_toast.action_label, _toast)
                    except TypeError:
                        self.on_action(_toast.action_label)

        toast.on_dismiss = handle_dismiss
        if user_action is not None or existing_action is not None or self.on_action is not None:
            toast.on_action = handle_action
        self._toasts.append(toast)
        if len(self._toasts) == 1:
            self.selected = 0
        self._clamp_selected()
        if self.on_change is not None:
            self._emit_change(toast, len(self._toasts) - 1)
        self.refresh()
        return toast

    # Alias used by several host patterns.
    push = add
    show = add

    def set_toasts(self, data: Any, **defaults: Any) -> "ToastStack":
        """Replace the stack contents from live data."""
        if isinstance(data, Mapping):
            source = data
            mapping_defaults = {
                key: source[key]
                for key in ("tone", "title", "dismissible")
                if key in source
            }
            if "default_duration_ms" in source:
                mapping_defaults["duration_ms"] = source["default_duration_ms"]
            inner = source.get("toasts", source.get("items", source.get("messages")))
            if inner is not None and not isinstance(inner, str):
                data = inner
            elif any(key in source for key in ("message", "text", "title", "body")):
                data = [source]
            else:
                # Mapping of arbitrary keys to message dictionaries.
                data = list(source.values())
            defaults = {**mapping_defaults, **defaults}
        elif data is None:
            data = []
        elif isinstance(data, (str, Toast)) or not isinstance(data, Sequence):
            data = [data]
        # Ensure existing toasts are closed cleanly so timers don't fire later.
        for old in self._toasts:
            old.on_dismiss = None
            old.on_action = None
            old.close()
        self._toasts = []
        self.hover_index = None
        self.scroll_offset = 0
        default_options = defaults
        if "toasts" in default_options:
            default_options = {k: v for k, v in default_options.items() if k != "toasts"}
        if isinstance(data, Mapping):
            data = list(data.values())
        for entry in list(data):
            if isinstance(entry, Mapping):
                options = dict(default_options)
                options.update(entry)
                self.add(options)
            else:
                self.add(entry, **default_options)
        self.selected = min(max(0, self.selected), max(0, len(self._toasts) - 1))
        self._clamp_selected()
        self._notify_change()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        self.set_toasts(value)

    def clear(self) -> "ToastStack":
        for toast in self._toasts:
            toast.on_dismiss = None
            toast.on_action = None
            toast.close()
        self._toasts = []
        self.selected = 0
        self.scroll_offset = 0
        self.hover_index = None
        self._notify_change()
        self.refresh()
        return self

    def _notify_change(self) -> None:
        if self.on_change is not None:
            self._emit_change(self._toasts)

    def _remove_toast(self, toast: Toast, *, notify: bool = False) -> bool:
        try:
            index = self._toasts.index(toast)
        except ValueError:
            return False
        self._toasts.pop(index)
        if self.selected > index or self.selected >= len(self._toasts):
            self.selected = max(0, self.selected - (1 if self.selected >= index else 0))
        self.selected = max(0, min(self.selected, max(0, len(self._toasts) - 1)))
        self.hover_index = None
        self._clamp_scroll()
        if notify:
            self._notify_change()
        self.refresh()
        return True

    def remove(self, identifier: Any, reason: str = "removed") -> bool:
        """Remove a toast by index, id or instance."""
        target: Optional[Toast] = None
        if isinstance(identifier, Toast):
            target = identifier
        elif isinstance(identifier, int):
            if 0 <= identifier < len(self._toasts):
                target = self._toasts[identifier]
        else:
            wanted = str(identifier)
            for toast in self._toasts:
                if toast.id == wanted:
                    target = toast
                    break
        if target is None:
            return False
        if not target.dismissed:
            return target.dismiss(reason)
        return self._remove_toast(target)

    def dismiss(self, identifier: Any, reason: str = "dismissed") -> bool:
        return self.remove(identifier, reason)

    def dismiss_selected(self, reason: str = "dismiss") -> bool:
        if not self._toasts:
            return False
        return self.remove(self._toasts[self.selected], reason)

    def activate_selected(self) -> bool:
        if not self._toasts:
            return False
        toast = self._toasts[self.selected]
        if toast.action_label:
            return toast.activate()
        if toast.dismissible:
            return toast.dismiss("key")
        return False

    # -- scrolling / selection -------------------------------------------
    def _clamp_selected(self) -> None:
        if not self._toasts:
            self.selected = 0
            self.scroll_offset = 0
            return
        self.selected = max(0, min(int(self.selected), len(self._toasts) - 1))
        self._clamp_scroll()

    def _clamp_scroll(self) -> None:
        total = len(self._toasts)
        if total <= self.max_visible:
            self.scroll_offset = 0
            return
        if self.selected < self.scroll_offset:
            self.scroll_offset = self.selected
        elif self.selected >= self.scroll_offset + self.max_visible:
            self.scroll_offset = self.selected - self.max_visible + 1
        self.scroll_offset = max(0, min(self.scroll_offset, total - self.max_visible))

    def _select(self, index: int) -> bool:
        if not self._toasts:
            return False
        target = max(0, min(int(index), len(self._toasts) - 1))
        changed = target != self.selected
        self.selected = target
        self._clamp_scroll()
        if changed:
            self.hover_index = None
            self._notify_change()
            self.refresh()
        return changed

    def _visible_range(self) -> Tuple[int, int]:
        total = len(self._toasts)
        if total <= self.max_visible:
            return 0, total
        start = max(0, min(self.scroll_offset, total - self.max_visible))
        return start, start + self.max_visible

    def tick(self, dt_ms: float = 100.0) -> bool:
        """Advance all toast timers; remove expired toasts.  Returns repaint need."""
        if self.state == "loading":
            return super().tick(dt_ms)
        if not self._toasts:
            return False
        changed = False
        for toast in list(self._toasts):
            if toast.hovered and self.hover_index is None:
                # Keep hovering controlled by stack mapping; direct toast
                # hover still pauses through Toast.timer_paused.
                pass
            try:
                if toast.tick(dt_ms):
                    changed = True
            except Exception:
                continue
        if changed:
            self._clamp_selected()
            self.refresh()
        return changed

    # -- rendering ---------------------------------------------------------
    def _render(self, width: int) -> List[Line]:
        outer = min(self.width, width) if self.width is not None else width
        outer = max(1, int(outer))
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty" or not self._toasts:
            return self.empty_lines(width, self.empty_text if self._toasts or self.state == "empty" else "No notifications")

        self._clamp_selected()
        lines: List[Line] = []
        if self.label:
            lines.append(Line(self.resolver.truncate(self.label, outer), self.style("text_muted", bold=True)))
        self._row_start = len(lines)
        start, end = self._visible_range()
        self._row_map = []
        marker_width = 2
        content_width = max(1, outer - marker_width)
        for index in range(start, end):
            toast = self._toasts[index]
            selected = index == self.selected
            hovered = index == self.hover_index
            block_start = len(lines)
            if selected:
                marker = self.resolver.glyph("focus", ">") if self.state == "focus" else self.resolver.glyph("selected", ">")
                marker_style = self.style("focus", bold=True) if self.state == "focus" else self.style("accent", bold=True)
            else:
                marker = " "
                marker_style = self.style("text_subtle")
            # Render the toast into a child width and prefix each line.
            child_width = max(1, content_width)
            if selected and self.state == "focus":
                child = toast.render_lines(child_width)
            else:
                child = toast.render_lines(child_width)
            for local_idx, child_line in enumerate(child):
                row = Line()
                if local_idx == 0:
                    row.add(f"{marker} ", marker_style)
                else:
                    row.add("  ", marker_style)
                for chunk, style in child_line.parts:
                    if self.state == "disabled":
                        row.add(chunk, self.style("text_subtle", dim=True))
                    elif hovered and not selected:
                        row.add(chunk, self.style("text", bg="hover"))
                    else:
                        row.add(chunk, style)
                lines.append(row.truncate(outer))
            block_end = len(lines)
            self._row_map.append((index, block_start, block_end))
            if index != end - 1:
                lines.append(Line("", self.style("text_subtle")))

        total = len(self._toasts)
        if total > self.max_visible:
            footer = Line()
            footer.add(f"{start + 1}-{end} of {total}", self.style("text_muted"))
            if self.state == "focus":
                arrows = self.resolver.glyph("arrow_up", "^") + self.resolver.glyph("arrow_down", "v")
                footer.add(f"  {arrows} move  enter activate  esc dismiss", self.style("text_subtle"))
            lines.append(footer.truncate(outer))
        return lines

    # -- interaction -------------------------------------------------------
    def _page_size(self) -> int:
        return max(1, self.max_visible)

    def _handle_key(self, key: str) -> bool:
        if not self._toasts:
            return False
        if key in {"down", "j"}:
            return self._select(self.selected + 1)
        if key in {"up", "k"}:
            return self._select(self.selected - 1)
        if key == "home":
            return self._select(0)
        if key == "end":
            return self._select(len(self._toasts) - 1)
        if key == "pagedown":
            return self._select(self.selected + self._page_size())
        if key == "pageup":
            return self._select(self.selected - self._page_size())
        if key in {"enter", "space"}:
            return self.activate_selected()
        if key in {"escape", "delete", "backspace"}:
            return self.dismiss_selected("key")
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        return self.activate_selected()

    def _toast_at_row(self, row: int) -> Optional[Tuple[int, int, Toast]]:
        for index, start, end in self._row_map:
            if start <= row < end:
                return index, row - start, self._toasts[index]
        return None

    def _clear_hover(self) -> None:
        for toast in self._toasts:
            if toast.hovered:
                toast.handle_mouse(0, 0, action="leave")

    def _handle_hover(self, row: int, col: int) -> bool:
        hit = self._toast_at_row(row)
        if hit is None:
            changed = self.hover_index is not None
            self.hover_index = None
            self._clear_hover()
            return changed
        index, local_row, toast = hit
        changed = index != self.hover_index
        if changed:
            for other_index, other in enumerate(self._toasts):
                if other_index != index and other.hovered:
                    other.handle_mouse(0, 0, action="leave")
            self.hover_index = index
        # Keep the toast's own hover flag in sync so its timer pauses.
        if not toast.hovered:
            toast.handle_mouse(local_row, col, action="hover")
        return changed

    def _handle_click(self, row: int, col: int) -> bool:
        hit = self._toast_at_row(row)
        if hit is None:
            return False
        index, local_row, toast = hit
        if index != self.selected:
            self._select(index)
        if toast.disabled:
            return False
        return toast.handle_mouse(local_row, max(0, col - 2), action="click")

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "region"
        info["count"] = len(self._toasts)
        if self._toasts:
            toast = self._toasts[self.selected]
            info["selected_index"] = self.selected
            info["valuetext"] = toast.message or toast.title
            info["tone"] = toast.tone
        return info

    def describe(self) -> str:
        label = self.label or self.accessible_label
        if not self._toasts:
            return f"{label}: {self.state}, no notifications"
        toast = self._toasts[self.selected]
        preview = (toast.message or toast.title).replace("\n", " ")
        if len(preview) > 60:
            preview = preview[:57] + "..."
        return (
            f"{label}: {self.state}, {self.selected + 1} of {len(self._toasts)}, "
            f"{toast.tone}: {preview}"
        )


ToastHost = ToastStack
ToastStackWidget = ToastStack
ToastWidget = Toast

__all__ = [
    "Toast",
    "ToastHost",
    "ToastStack",
    "ToastStackWidget",
    "ToastWidget",
]
