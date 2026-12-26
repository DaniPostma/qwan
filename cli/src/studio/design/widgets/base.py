"""Shared widget foundation: styled lines, states, events, binding, adapters.

The studio widget library renders to a list of :class:`Line` objects.  A line
is a sequence of styled spans that can be emitted as a Rich ``Text`` when Rich
is installed, or as plain text with no styling dependency at all.  Every widget
inherits :class:`Widget`, which provides:

* the full interaction state model (default / hover / focus / active /
  disabled / loading / error / empty);
* accessible labels and ``describe()`` summaries;
* keyboard and mouse dispatch hooks;
* live data binding through :mod:`studio.design.widgets.binding`;
* reduced-motion, theme, colour-tier and ASCII fallbacks;
* conversion to a Textual widget adapter when Textual is installed.

No widget performs I/O or hard-codes colours/glyphs.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .binding import BindingRecord, subscribe
from .theme import (
    ThemeResolver,
    _char_width,
    display_width,
    pad_text,
    resolve_theme,
    truncate_text,
    wrap_text,
)

try:  # Rich is an optional dependency; plain output never needs it.
    from rich.console import Group as _RichGroup
    from rich.text import Text as _RichText

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - exercised only without Rich
    _RichGroup = None  # type: ignore[assignment]
    _RichText = None  # type: ignore[assignment]
    RICH_AVAILABLE = False

try:  # Textual presence is reported by adapters; widgets import it lazily.
    import textual as _textual  # type: ignore  # noqa: F401

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover
    TEXTUAL_AVAILABLE = False


STATES: Tuple[str, ...] = (
    "default",
    "hover",
    "focus",
    "active",
    "disabled",
    "loading",
    "error",
    "empty",
)

DEFAULT_LOADING_TEXT = "Loading…"
DEFAULT_EMPTY_TEXT = "Nothing to display"
DEFAULT_ERROR_TEXT = "Something went wrong"


# ---------------------------------------------------------------------------
# Styled line
# ---------------------------------------------------------------------------


class Line:
    """A width-aware line composed of ``(text, rich_style)`` spans."""

    __slots__ = ("parts",)

    def __init__(self, text: str = "", style: str = "") -> None:
        self.parts: List[Tuple[str, str]] = []
        if text:
            self.parts.append((str(text), style or ""))

    @classmethod
    def from_text(cls, text: Any, style: str = "") -> "Line":
        if isinstance(text, Line):
            return text.copy()
        return cls(str(text), style)

    @classmethod
    def coerce(cls, value: Any, style: str = "") -> "Line":
        if isinstance(value, Line):
            return value
        if isinstance(value, (list, tuple)):
            line = cls()
            for item in value:
                line.parts.extend(Line.coerce(item).parts)
            return line
        return cls(str(value), style)

    def copy(self) -> "Line":
        clone = Line()
        clone.parts = list(self.parts)
        return clone

    def add(self, text: Any, style: str = "") -> "Line":
        value = str(text)
        if value:
            self.parts.append((value, style or ""))
        return self

    def styled(self, text: Any, style: str = "") -> "Line":
        return self.add(text, style)

    @property
    def plain(self) -> str:
        return "".join(text for text, _ in self.parts)

    def __str__(self) -> str:
        return self.plain

    def __len__(self) -> int:
        return display_width(self.plain)

    def __bool__(self) -> bool:
        return bool(self.plain)

    @property
    def width(self) -> int:
        return display_width(self.plain)

    def truncate(self, width: int, ellipsis: Optional[str] = None) -> "Line":
        if width <= 0:
            return Line()
        if self.width <= width:
            return self.copy()
        marker = ellipsis if ellipsis is not None else "…"
        marker_width = display_width(marker)
        if marker_width >= width:
            clipped = truncate_text(marker, width, "")
            return Line(clipped, self.parts[-1][1] if self.parts else "")
        budget = width - marker_width
        result = Line()
        used = 0
        last_style = self.parts[-1][1] if self.parts else ""
        for text, style in self.parts:
            last_style = style
            if used >= budget:
                break
            chunk = ""
            for ch in text:
                w = _char_width(ch)
                if used + w > budget:
                    break
                chunk += ch
                used += w
            if chunk:
                result.add(chunk, style)
            if used >= budget:
                break
        result.add(marker, last_style)
        return result

    def truncate_middle(self, width: int, ellipsis: Optional[str] = None) -> "Line":
        if width <= 0:
            return Line()
        if self.width <= width:
            return self.copy()
        marker = ellipsis if ellipsis is not None else "…"
        from .theme import truncate_middle

        return Line(truncate_middle(self.plain, width, marker), self.parts[0][1] if self.parts else "")

    def pad(self, width: int, align: str = "left", fill: str = " ") -> "Line":
        current = self.width
        if current >= width:
            return self
        gap = width - current
        fill_char = fill[0] if fill else " "
        if align == "right":
            prefix, suffix = fill_char * gap, ""
        elif align == "center":
            left = gap // 2
            prefix, suffix = fill_char * left, fill_char * (gap - left)
        else:
            prefix, suffix = "", fill_char * gap
        result = Line(prefix, self.parts[0][1] if self.parts else "")
        result.parts.extend(self.parts)
        if suffix:
            result.add(suffix, self.parts[-1][1] if self.parts else "")
        return result

    def wrap(self, width: int, *, max_lines: Optional[int] = None, ellipsis: Optional[str] = None) -> List["Line"]:
        if width <= 0:
            return []
        style = self.parts[0][1] if self.parts else ""
        chunks = wrap_text(self.plain, width, max_lines=max_lines, ellipsis=ellipsis or "…")
        return [Line(chunk, style) for chunk in chunks]

    def to_rich(self) -> Any:
        if not RICH_AVAILABLE:
            return self.plain
        text = _RichText()
        for chunk, style in self.parts:
            if style:
                text.append(chunk, style=style)
            else:
                text.append(chunk)
        return text

    def __repr__(self) -> str:
        return f"Line({self.plain!r})"


def lines_from_text(text: Any, style: str = "", width: Optional[int] = None) -> List[Line]:
    """Coerce strings, widgets, Line lists or objects to a list of Lines."""
    if text is None:
        return []
    if isinstance(text, Line):
        return [text]
    if isinstance(text, Widget):
        return text.render_lines(width if width is not None else 80)
    if isinstance(text, (list, tuple)):
        result: List[Line] = []
        for item in text:
            result.extend(lines_from_text(item, style=style, width=width))
        return result
    if callable(text) and not isinstance(text, (str, bytes)):
        try:
            produced = text(width) if width is not None else text()
        except TypeError:
            produced = text()
        return lines_from_text(produced, style=style, width=width)
    raw = str(text)
    return [Line(part, style) for part in raw.splitlines()] if raw else [Line("", style)]


def join_lines(left: Sequence[Line], right: Sequence[Line], *, left_width: int, gap: str = " ", right_align: str = "left") -> List[Line]:
    """Place two blocks side by side (useful for split panes and cards)."""
    height = max(len(left), len(right))
    result: List[Line] = []
    for index in range(height):
        l_line = left[index].copy() if index < len(left) else Line()
        r_line = right[index].copy() if index < len(right) else Line()
        l_line = l_line.truncate(left_width).pad(left_width)
        l_line.add(gap)
        if right_align == "right":
            r_line = r_line.pad(left_width)
        result.append(l_line)
        result[-1].parts.extend(r_line.parts)
    return result


# ---------------------------------------------------------------------------
# Widget events
# ---------------------------------------------------------------------------


class KeyEvent:
    """Lightweight key event usable without Textual."""

    __slots__ = ("key", "shift", "ctrl", "alt")

    def __init__(self, key: str, *, shift: bool = False, ctrl: bool = False, alt: bool = False) -> None:
        self.key = key
        self.shift = shift
        self.ctrl = ctrl
        self.alt = alt

    def __repr__(self) -> str:
        mods = "".join(name[0] + "+" for name, on in (("shift", self.shift), ("ctrl", self.ctrl), ("alt", self.alt)) if on)
        return f"KeyEvent({mods}{self.key!r})"


class MouseEvent:
    """Lightweight mouse event with widget-local cell coordinates."""

    __slots__ = ("row", "col", "button", "action")

    def __init__(self, row: int = 0, col: int = 0, button: str = "left", action: str = "click") -> None:
        self.row = int(row)
        self.col = int(col)
        self.button = button
        self.action = action

    def __repr__(self) -> str:
        return f"MouseEvent(row={self.row}, col={self.col}, button={self.button!r}, action={self.action!r})"


def normalize_key(key: Any) -> str:
    """Normalise key names/events to lowercase canonical strings."""
    if isinstance(key, KeyEvent):
        base = key.key
        prefix = ""
        if key.ctrl:
            prefix += "ctrl+"
        if key.alt:
            prefix += "alt+"
        if key.shift:
            prefix += "shift+"
        return prefix + str(base).lower()
    if hasattr(key, "key") and not isinstance(key, (str, bytes)):
        try:
            return normalize_key(key.key)
        except Exception:
            pass
    raw = str(key).strip().lower()
    aliases = {
        "return": "enter", " ": "space", "spacebar": "space",
        "esc": "escape", "del": "delete", "pgup": "pageup",
        "pgdn": "pagedown", "up": "up", "down": "down",
        "left": "left", "right": "right",
    }
    return aliases.get(raw, raw)


# ---------------------------------------------------------------------------
# Base widget
# ---------------------------------------------------------------------------


class Widget:
    """Base class for every studio widget.

    Subclasses implement :meth:`_render`, returning ``Line`` objects.  State,
    fallback resolution, keyboard/mouse dispatch, binding and adapter support
    are handled here so widgets stay focused on presentation and semantics.
    """

    widget_name = "Widget"
    focusable = True
    default_loading_text = DEFAULT_LOADING_TEXT
    default_empty_text = DEFAULT_EMPTY_TEXT
    default_error_text = DEFAULT_ERROR_TEXT

    def __init__(
        self,
        *,
        accessible_label: Optional[str] = None,
        theme: Any = None,
        tier: Optional[str] = None,
        reduced_motion: Optional[bool] = None,
        plain: bool = False,
        ascii_glyphs: Optional[bool] = None,
        density: Optional[str] = None,
        disabled: bool = False,
        loading: bool = False,
        error: Any = None,
        empty: bool = False,
        loading_text: Optional[str] = None,
        empty_text: Optional[str] = None,
        error_text: Optional[str] = None,
        on_change: Optional[Callable[..., Any]] = None,
        on_submit: Optional[Callable[..., Any]] = None,
        binding: Any = None,
        name: Optional[str] = None,
    ) -> None:
        if isinstance(theme, ThemeResolver):
            self.resolver = theme
            if any(value is not None for value in (tier, reduced_motion, ascii_glyphs, density)) or plain:
                self.resolver = theme.derive(
                    tier=tier if tier is not None else theme.tier,
                    reduced_motion=reduced_motion if reduced_motion is not None else theme.reduced_motion,
                    plain=plain or theme.plain,
                    ascii_glyphs=ascii_glyphs if ascii_glyphs is not None else theme.ascii_glyphs,
                    density=density if density is not None else theme.density,
                )
        else:
            self.resolver = resolve_theme(
                theme=theme,
                tier=tier,
                reduced_motion=reduced_motion,
                plain=plain,
                ascii_glyphs=ascii_glyphs,
                density=density,
            )
        self.name = name or self.widget_name

        self.focused = False
        self.hovered = False
        self.pressed = False
        self.disabled = bool(disabled)
        self.loading = bool(loading)
        self.error = self._normalize_message(error)
        self.empty = bool(empty)
        self.loading_text = str(loading_text) if loading_text is not None else str(self.default_loading_text)
        self.empty_text = str(empty_text) if empty_text is not None else str(self.default_empty_text)
        self.error_text = str(error_text) if error_text is not None else str(self.default_error_text)
        self._accessible_label = accessible_label
        self.on_change = on_change
        self.on_submit = on_submit
        self._bindings: List[BindingRecord] = []
        self.version = 0
        self._last_width = 80
        self._dirty = True

        # Textual adapter(s) created lazily; the host may also call to_textual.
        self._textual_adapters: List[Any] = []

        if binding is not None:
            self.bind(binding)

    # -- identity / accessibility -----------------------------------------
    @property
    def accessible_label(self) -> str:
        if self._accessible_label:
            return self._accessible_label
        for attr in ("label", "title"):
            value = getattr(self, attr, None)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return self.widget_name

    @accessible_label.setter
    def accessible_label(self, value: Optional[str]) -> None:
        self._accessible_label = value

    def describe(self) -> str:
        """Return a concise screen-reader friendly description."""
        return f"{self.accessible_label}: {self.state}"

    def aria(self) -> Dict[str, Any]:
        return {
            "label": self.accessible_label,
            "state": self.state,
            "disabled": self.disabled,
            "widget": self.widget_name,
        }

    # -- states ------------------------------------------------------------
    @property
    def state(self) -> str:
        if self.disabled:
            return "disabled"
        if self.loading:
            return "loading"
        if self.error:
            return "error"
        if self.empty:
            return "empty"
        if self.pressed:
            return "active"
        if self.focused:
            return "focus"
        if self.hovered:
            return "hover"
        return "default"

    def set_state(self, state: str) -> None:
        """Force one of the eight semantic states on this widget."""
        key = str(state).strip().lower()
        if key not in STATES:
            raise ValueError(f"Unknown widget state {state!r}; expected one of {', '.join(STATES)}")
        self.disabled = key == "disabled"
        self.loading = key == "loading"
        self.error = self.error_text if key == "error" else None
        self.empty = key == "empty"
        self.pressed = key == "active"
        self.focused = key == "focus"
        self.hovered = key == "hover"
        self.refresh()

    def set_loading(self, loading: bool = True, text: Optional[str] = None) -> None:
        if text is not None:
            self.loading_text = str(text)
        self.loading = bool(loading)
        if self.loading:
            self.error = None
            self.empty = False
        self.refresh()

    def set_error(self, error: Any = True, text: Optional[str] = None) -> None:
        if text is not None:
            self.error_text = str(text)
        self.error = self._normalize_message(error if error is not False else None)
        if self.error is None and error is True:
            self.error = self.error_text
        if self.error:
            self.loading = False
            self.empty = False
        self.refresh()

    def clear_error(self) -> None:
        self.error = None
        self.refresh()

    def set_empty(self, empty: bool = True, text: Optional[str] = None) -> None:
        if text is not None:
            self.empty_text = str(text)
        self.empty = bool(empty)
        if self.empty:
            self.loading = False
            self.error = None
        self.refresh()

    def set_disabled(self, disabled: bool = True) -> None:
        self.disabled = bool(disabled)
        self.refresh()

    def clear_states(self) -> None:
        self.loading = False
        self.error = None
        self.empty = False
        self.disabled = False
        self.refresh()

    def _normalize_message(self, value: Any) -> Optional[str]:
        if value is None or value is False:
            return None
        if value is True:
            return self.error_text
        if isinstance(value, Exception):
            return str(value) or value.__class__.__name__
        text = str(value)
        return text or self.error_text

    def focus(self) -> "Widget":
        if not self.disabled:
            self.focused = True
            self.refresh()
        return self

    def blur(self) -> "Widget":
        self.focused = False
        self.pressed = False
        self.refresh()
        return self

    def hover(self, hovered: bool = True) -> "Widget":
        self.hovered = bool(hovered)
        self.refresh()
        return self

    def press(self, pressed: bool = True) -> "Widget":
        if not self.disabled:
            self.pressed = bool(pressed)
            self.refresh()
        return self

    # -- theme / motion ----------------------------------------------------
    @property
    def theme(self) -> ThemeResolver:
        return self.resolver

    def set_theme(self, theme: Any = None, **kwargs: Any) -> "Widget":
        if isinstance(theme, ThemeResolver):
            self.resolver = theme
        else:
            changes = {}
            if theme is not None:
                changes["theme"] = theme
            if "tier" in kwargs and kwargs["tier"] is not None:
                changes["tier"] = kwargs["tier"]
            if "reduced_motion" in kwargs and kwargs["reduced_motion"] is not None:
                changes["reduced_motion"] = kwargs["reduced_motion"]
            if "plain" in kwargs and kwargs["plain"] is not None:
                changes["plain"] = kwargs["plain"]
            if "ascii_glyphs" in kwargs and kwargs["ascii_glyphs"] is not None:
                changes["ascii_glyphs"] = kwargs["ascii_glyphs"]
            if "density" in kwargs and kwargs["density"] is not None:
                changes["density"] = kwargs["density"]
            self.resolver = resolve_theme(**changes) if changes else self.resolver
        self.refresh()
        return self

    def set_reduced_motion(self, reduced: bool = True) -> "Widget":
        self.resolver = self.resolver.derive(reduced_motion=bool(reduced))
        self.refresh()
        return self

    @property
    def reduced_motion(self) -> bool:
        return self.resolver.reduced_motion

    def tick(self, dt_ms: float = 100.0) -> bool:
        """Advance animation by ``dt_ms``; returns True when a repaint is due."""
        return False

    # -- styling helpers ---------------------------------------------------
    def style(
        self,
        token_name: str = "text",
        *,
        bg: Optional[str] = None,
        bold: bool = False,
        dim: bool = False,
        italic: bool = False,
        underline: bool = False,
        reverse: bool = False,
    ) -> str:
        return self.resolver.style(
            token_name, bg=bg, bold=bold, dim=dim, italic=italic, underline=underline, reverse=reverse
        )

    def state_style(self, *, bg: Optional[str] = None, interactive: bool = False) -> str:
        return self.resolver.state_style(self.state, bg=bg, interactive=interactive)

    def focus_prefix(self) -> str:
        return self.resolver.glyph("focus", ">") if self.state == "focus" else ""

    def loading_lines(self, width: int, text: Optional[str] = None) -> List[Line]:
        message = text if text is not None else self.loading_text
        frame = self.resolver.glyph("static_spinner", "...") if self.resolver.reduced_motion else self.resolver.glyph("running", "*")
        line = Line()
        line.add(f"{frame} ", self.style("info", bold=True))
        line.add(self.resolver.truncate(message, max(1, width - display_width(frame) - 1)), self.style("text"))
        return [line]

    def empty_lines(self, width: int, text: Optional[str] = None) -> List[Line]:
        message = text if text is not None else self.empty_text
        icon = self.resolver.glyph("empty", "o")
        line = Line()
        line.add(f"{icon} ", self.style("text_muted"))
        line.add(self.resolver.truncate(message, max(1, width - display_width(icon) - 1)), self.style("text_muted"))
        return [line]

    def error_lines(self, width: int, text: Optional[str] = None) -> List[Line]:
        message = text if text is not None else (self.error or self.error_text)
        icon = self.resolver.glyph("error", "x")
        line = Line()
        line.add(f"{icon} ", self.style("error", bold=True))
        line.add(self.resolver.truncate(f"error: {message}", max(1, width - display_width(icon) - 1)), self.style("text"))
        return [line]

    def compose_state(self, width: int, content: Sequence[Line], *, show_loading_text: Optional[str] = None, show_empty_text: Optional[str] = None) -> List[Line]:
        state = self.state
        if state == "loading":
            return self.loading_lines(width, show_loading_text)
        if state == "error":
            return self.error_lines(width)
        if state == "empty":
            return self.empty_lines(width, show_empty_text)
        return list(content)

    # -- refresh -----------------------------------------------------------
    def refresh(self) -> None:
        self.version += 1
        self._dirty = True
        for adapter in list(self._textual_adapters):
            try:
                adapter.refresh(layout=True)
            except Exception:
                try:
                    adapter.refresh()
                except Exception:
                    pass

    # -- rendering ---------------------------------------------------------
    def _render(self, width: int) -> Sequence[Line]:
        if self.state == "empty":
            return self.empty_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "loading":
            return self.loading_lines(width)
        return [Line(self.accessible_label)]

    def render_lines(self, width: Optional[int] = None) -> List[Line]:
        w = int(width) if width is not None else 80
        if w <= 0:
            return []
        self._last_width = w
        produced = self._render(w)
        result: List[Line] = []
        for item in produced or []:
            line = item if isinstance(item, Line) else Line.coerce(item)
            result.append(line.truncate(w) if line.width > w else line)
        self._dirty = False
        return result

    def render_plain(self, width: int = 80, *, height: Optional[int] = None) -> str:
        lines = self.render_lines(width)
        if height is not None and height >= 0:
            lines = lines[:height]
        return "\n".join(line.plain for line in lines)

    def render_rich(self, width: int = 80) -> Any:
        lines = self.render_lines(width)
        if not RICH_AVAILABLE:
            return "\n".join(line.plain for line in lines)
        return _RichGroup(*[line.to_rich() for line in lines])

    def __rich_console__(self, console: Any, options: Any) -> Any:
        width = int(getattr(options, "max_width", 80) or 80)
        lines = self.render_lines(width)
        if RICH_AVAILABLE:
            yield _RichGroup(*[line.to_rich() for line in lines])
        else:
            for line in lines:
                yield line.plain

    def to_textual(self, **kwargs: Any) -> Any:
        from .adapters import TextualWidgetAdapter

        adapter = TextualWidgetAdapter(self, **kwargs)
        self._textual_adapters.append(adapter)
        return adapter

    # -- keyboard / mouse --------------------------------------------------
    def handle_key(self, key: Any) -> bool:
        """Dispatch a key event.  Returns True when the event was handled."""
        if self.disabled:
            return False
        normalized = normalize_key(key)
        if normalized in {"enter", "space"}:
            self.pressed = True
            handled = self._handle_key(normalized)
            self.pressed = False
            if handled:
                self.refresh()
                return True
            if self.on_submit is not None:
                try:
                    self.on_submit(self)
                except TypeError:
                    self.on_submit()
                self.refresh()
                return True
            if normalized == "enter":
                self.refresh()
                return self._default_activate()
            self.refresh()
            return False
        handled = self._handle_key(normalized)
        if handled:
            self.refresh()
        return bool(handled)

    def _handle_key(self, key: str) -> bool:
        """Widget-specific key handling; ``key`` is normalised."""
        if key in {"left", "right", "up", "down", "home", "end", "pageup", "pagedown"}:
            return True  # acknowledged; non-navigating widgets consume arrows
        return False

    def _default_activate(self) -> bool:
        return False

    def handle_mouse(self, row: int = 0, col: int = 0, button: str = "left", action: str = "click") -> bool:
        """Dispatch a mouse event.  Returns True when it changed widget state."""
        if self.disabled and action != "hover":
            return False
        if action == "hover":
            self.hovered = True
            self._handle_hover(int(row), int(col))
            self.refresh()
            return True
        if action in {"leave", "exit"}:
            self.hovered = False
            self._handle_hover(-1, -1)
            self.refresh()
            return True
        if action == "press":
            self.pressed = True
            self.refresh()
            return True
        if action == "release":
            self.pressed = False
            self.refresh()
            return True
        if action == "drag":
            handled = self._handle_drag(int(row), int(col))
            if handled:
                self.refresh()
            return handled
        if button != "left":
            return False
        self.focused = True
        handled = self._handle_click(int(row), int(col))
        self.refresh()
        return bool(handled)

    def handle_click(self, row: int = 0, col: int = 0) -> bool:
        return self.handle_mouse(row, col, "left", "click")

    def _handle_click(self, row: int, col: int) -> bool:
        return False

    def _handle_hover(self, row: int, col: int) -> bool:
        return False

    def _handle_drag(self, row: int, col: int) -> bool:
        return False

    # -- live bindings -----------------------------------------------------
    def bind(self, binding: Any, *, emit_immediately: bool = True) -> "Widget":
        """Attach a live data source to this widget."""
        self.unbind()
        if binding is None:
            return self
        record = BindingRecord(source=binding, label=self.name)

        def on_value(value: Any) -> None:
            try:
                self.set_data(value)
            except Exception:
                pass

        record.unsubscribe = subscribe(binding, on_value, emit_immediately=emit_immediately)
        self._bindings.append(record)
        return self

    def unbind(self) -> None:
        for record in self._bindings:
            record.close()
        self._bindings.clear()

    def set_data(self, value: Any) -> None:
        """Update the widget from a bound value; subclasses override."""
        self.refresh()

    @property
    def bound(self) -> bool:
        return bool(self._bindings)

    def _emit_change(self, *args: Any) -> None:
        if self.on_change is None:
            return
        try:
            self.on_change(*args)
        except TypeError:
            try:
                self.on_change(self)
            except TypeError:
                self.on_change()

    def _emit_submit(self, *args: Any) -> None:
        if self.on_submit is None:
            return
        try:
            self.on_submit(*args)
        except TypeError:
            try:
                self.on_submit(self)
            except TypeError:
                self.on_submit()

    def close(self) -> None:
        self.unbind()
        for adapter in list(self._textual_adapters):
            try:
                adapter.close() if hasattr(adapter, "close") else None
            except Exception:
                pass
        self._textual_adapters.clear()

    def __enter__(self) -> "Widget":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


# ---------------------------------------------------------------------------
# State widgets convenience mixin for compact state-aware content
# ---------------------------------------------------------------------------


def combine_styles(*styles: str) -> str:
    parts: List[str] = []
    for style in styles:
        if not style:
            continue
        for piece in str(style).split():
            if piece not in parts:
                parts.append(piece)
    return " ".join(parts)


__all__ = [
    "DEFAULT_EMPTY_TEXT",
    "DEFAULT_ERROR_TEXT",
    "DEFAULT_LOADING_TEXT",
    "KeyEvent",
    "Line",
    "MouseEvent",
    "RICH_AVAILABLE",
    "STATES",
    "TEXTUAL_AVAILABLE",
    "Widget",
    "combine_styles",
    "join_lines",
    "lines_from_text",
    "normalize_key",
]
