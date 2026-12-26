"""Normalized keyboard and mouse events plus overlay hit-testing.

The shell adapters (Textual, Rich, raw ANSI) produce slightly different key
and mouse spellings.  This module canonicalizes them into the key names used
by ``screens.py`` (``Esc``, ``Enter``, ``Tab``, ``Shift-Tab``, ``Up`` ...)
and hit-tests mouse coordinates against modal and sheet geometry.  All
coordinates are terminal cell coordinates with ``(0, 0)`` top-left.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Optional, Sequence

from .layout import ModalGeometry, OverlayRect, point_in


class MouseButton(str, Enum):
    LEFT = "left"
    RIGHT = "right"
    MIDDLE = "middle"
    WHEEL_UP = "wheel_up"
    WHEEL_DOWN = "wheel_down"
    MOVE = "move"
    NONE = "none"


class HitKind(str, Enum):
    """Semantic hit-test result inside a dialog or sheet."""

    OUTSIDE = "outside"
    FRAME = "frame"
    BODY = "body"
    INPUT = "input"
    BUTTON = "button"
    CLOSE = "close"
    HEADER = "header"
    FOOTER = "footer"


@dataclass(frozen=True)
class KeyEvent:
    """Canonical keyboard event."""

    key: str
    text: str = ""
    ctrl: bool = False
    shift: bool = False
    alt: bool = False
    repeat: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", normalize_key(self.key, text=self.text))

    @property
    def printable(self) -> bool:
        return len(self.key) == 1 and self.key.isprintable()


@dataclass(frozen=True)
class MouseEvent:
    """Canonical mouse event."""

    x: int
    y: int
    action: str = "click"
    button: MouseButton | str = MouseButton.LEFT
    ctrl: bool = False
    shift: bool = False
    alt: bool = False
    clicks: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", int(self.x))
        object.__setattr__(self, "y", int(self.y))
        object.__setattr__(self, "action", str(self.action or "click").lower())
        if not isinstance(self.button, MouseButton):
            object.__setattr__(self, "button", normalize_button(self.button))
        object.__setattr__(self, "clicks", max(1, int(self.clicks)))

    @property
    def is_wheel(self) -> bool:
        return self.button in (MouseButton.WHEEL_UP, MouseButton.WHEEL_DOWN)

    @property
    def is_click(self) -> bool:
        return self.action in ("click", "press", "down", "release", "up") and not self.is_wheel

    @property
    def wheel_delta(self) -> int:
        if self.button is MouseButton.WHEEL_UP:
            return -3
        if self.button is MouseButton.WHEEL_DOWN:
            return 3
        return 0


@dataclass(frozen=True)
class HitResult:
    """Resolved target of a pointer coordinate."""

    kind: HitKind
    value: str = ""
    rect: Optional[OverlayRect] = None

    @property
    def is_inside(self) -> bool:
        return self.kind is not HitKind.OUTSIDE

    @property
    def is_button(self) -> bool:
        return self.kind is HitKind.BUTTON


@dataclass
class KeyResult:
    """Result of routing one key into an overlay."""

    handled: bool = False
    action: str = ""
    value: str = ""
    outcome: Any = None
    close: bool = False
    blocked: bool = False
    announcement: str = ""
    repeat: bool = False
    key: str = ""

    def __bool__(self) -> bool:
        return self.handled


@dataclass
class MouseResult:
    """Result of routing one mouse event into an overlay."""

    handled: bool = False
    hit: HitKind = HitKind.OUTSIDE
    value: str = ""
    action: str = ""
    outcome: Any = None
    close: bool = False
    blocked: bool = False
    announcement: str = ""
    scroll: int = 0

    def __bool__(self) -> bool:
        return self.handled


_KEY_ALIASES = {
    "escape": "Esc",
    "esc": "Esc",
    "return": "Enter",
    "enter": "Enter",
    "cr": "Enter",
    "tab": "Tab",
    "backtab": "Shift-Tab",
    "shift-tab": "Shift-Tab",
    "shift_tab": "Shift-Tab",
    "shift+tab": "Shift-Tab",
    "backspace": "Backspace",
    "bs": "Backspace",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "page_up": "PageUp",
    "pgup": "PageUp",
    "pagedown": "PageDown",
    "page_down": "PageDown",
    "pgdn": "PageDown",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "space": " ",
    "spacebar": " ",
    "ctrl-c": "Ctrl-C",
    "ctrl-a": "Ctrl-A",
    "ctrl-e": "Ctrl-E",
    "ctrl-u": "Ctrl-U",
    "ctrl-k": "Ctrl-K",
    "ctrl-n": "Ctrl-N",
    "ctrl-p": "Ctrl-P",
    "f1": "F1",
    "f2": "F2",
    "f6": "F6",
    "f8": "F8",
    "f10": "F10",
}


def normalize_key(key: Any, *, text: str = "") -> str:
    """Canonicalize a key name while preserving printable characters."""

    if isinstance(key, KeyEvent):
        return key.key
    raw = str(key if key is not None else "")
    if len(raw) == 1:
        if raw == "\x1b":
            return "Esc"
        if raw in ("\r", "\n"):
            return "Enter"
        if raw == "\t":
            return "Tab"
        if raw == "\x7f" or raw == "\b":
            return "Backspace"
        return raw
    stripped = raw.strip()
    if not stripped:
        return raw
    lowered = stripped.lower()
    lowered = lowered.replace("control-", "ctrl-").replace("ctrl+", "ctrl-")
    if lowered in _KEY_ALIASES:
        return _KEY_ALIASES[lowered]
    if lowered.startswith("ctrl-") and len(lowered) == 6:
        return "Ctrl-" + lowered[-1].upper()
    if lowered.startswith("alt-") and len(lowered) == 5:
        return "Alt-" + lowered[-1].upper()
    # Vendored terminals use e.g. "shift+tab", "pageup".
    compact = lowered.replace("_", "").replace("-", "")
    compact_aliases = {
        "shifttab": "Shift-Tab",
        "pageup": "PageUp",
        "pagedown": "PageDown",
        "backtab": "Shift-Tab",
    }
    if compact in compact_aliases:
        return compact_aliases[compact]
    if text and len(str(text)) == 1:
        return str(text)
    if len(stripped) == 1:
        return stripped
    return raw


def normalize_button(button: Any) -> MouseButton:
    if isinstance(button, MouseButton):
        return button
    text = str(button if button is not None else "left").strip().lower()
    mapping = {
        "left": MouseButton.LEFT,
        "1": MouseButton.LEFT,
        "l": MouseButton.LEFT,
        "right": MouseButton.RIGHT,
        "2": MouseButton.RIGHT,
        "r": MouseButton.RIGHT,
        "middle": MouseButton.MIDDLE,
        "3": MouseButton.MIDDLE,
        "m": MouseButton.MIDDLE,
        "wheel_up": MouseButton.WHEEL_UP,
        "wheelup": MouseButton.WHEEL_UP,
        "scroll_up": MouseButton.WHEEL_UP,
        "up": MouseButton.WHEEL_UP,
        "4": MouseButton.WHEEL_UP,
        "wheel_down": MouseButton.WHEEL_DOWN,
        "wheeldown": MouseButton.WHEEL_DOWN,
        "scroll_down": MouseButton.WHEEL_DOWN,
        "down": MouseButton.WHEEL_DOWN,
        "5": MouseButton.WHEEL_DOWN,
        "move": MouseButton.MOVE,
        "hover": MouseButton.MOVE,
        "none": MouseButton.NONE,
    }
    return mapping.get(text, MouseButton.LEFT)


def key_event(key: Any, *, text: str = "", ctrl: bool = False, shift: bool = False) -> KeyEvent:
    """Build a canonical :class:`KeyEvent` from terminal key data."""

    normalized = normalize_key(key, text=text)
    if normalized == "Shift-Tab":
        shift = True
    if normalized.startswith("Ctrl-"):
        ctrl = True
    return KeyEvent(normalized, text=text, ctrl=ctrl, shift=shift)


def mouse_event(
    x: int,
    y: int,
    *,
    button: Any = MouseButton.LEFT,
    action: str = "click",
    ctrl: bool = False,
    shift: bool = False,
    alt: bool = False,
    clicks: int = 1,
) -> MouseEvent:
    """Build a canonical :class:`MouseEvent` from terminal mouse data."""

    return MouseEvent(x, y, action=action, button=button, ctrl=ctrl, shift=shift, alt=alt, clicks=clicks)


def geometry_hit(geometry: ModalGeometry, x: int, y: int) -> HitResult:
    """Hit-test ``(x, y)`` against a modal geometry."""

    if not geometry.inside(x, y):
        return HitResult(HitKind.OUTSIDE, "", None)
    if geometry.close_rect is not None and geometry.close_rect.contains(x, y):
        return HitResult(HitKind.CLOSE, "close", geometry.close_rect)
    button_value = geometry.button_at(x, y)
    if button_value:
        return HitResult(HitKind.BUTTON, button_value, geometry.buttons.get(button_value))
    if geometry.input_rect is not None and geometry.input_rect.contains(x, y):
        return HitResult(HitKind.INPUT, "input", geometry.input_rect)
    if geometry.footer.contains(x, y):
        return HitResult(HitKind.FOOTER, "", geometry.footer)
    if geometry.body.contains(x, y):
        return HitResult(HitKind.BODY, "", geometry.body)
    return HitResult(HitKind.FRAME, "", geometry.frame)


def sheet_hit(rect: OverlayRect, x: int, y: int, *, header_rows: int = 1) -> HitResult:
    """Hit-test ``(x, y)`` against a sheet/drawer rectangle."""

    if not point_in(rect, x, y):
        return HitResult(HitKind.OUTSIDE, "", None)
    rel_y = int(y) - rect.y
    if rel_y < header_rows:
        return HitResult(HitKind.HEADER, "", OverlayRect(rect.x, rect.y, rect.width, header_rows))
    if rect.height >= 2 and rel_y >= rect.height - 1:
        return HitResult(HitKind.FOOTER, "", OverlayRect(rect.x, rect.bottom - 1, rect.width, 1))
    return HitResult(HitKind.BODY, "", OverlayRect(rect.x, rect.y + header_rows, rect.width, max(0, rect.height - header_rows - 1)))


def filter_items(items: Iterable[Any], query: str) -> tuple[Any, ...]:
    """Case-insensitive substring filter for help/notification rows."""

    needle = str(query or "").strip().lower()
    result: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            candidate = " ".join(str(item.get(key, "")) for key in ("title", "label", "body", "detail", "text", "severity", "hint"))
        else:
            candidate = str(item)
        if not needle or needle in candidate.lower():
            result.append(item)
    return tuple(result)


__all__ = [
    "HitKind",
    "HitResult",
    "KeyEvent",
    "KeyResult",
    "MouseButton",
    "MouseEvent",
    "MouseResult",
    "filter_items",
    "geometry_hit",
    "key_event",
    "mouse_event",
    "normalize_button",
    "normalize_key",
    "sheet_hit",
]
