"""Central key-binding definitions for the command palette."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .theme import PaletteTheme, supports_unicode

__all__ = [
    "KeyBinding",
    "PALETTE_BINDINGS",
    "binding_for_action",
    "format_footer",
    "textual_palette_bindings",
    "textual_open_bindings",
]


@dataclass(frozen=True)
class KeyBinding:
    action: str
    keys: tuple[str, ...]
    label: str
    description: str = ""
    show_footer: bool = True


PALETTE_BINDINGS: tuple[KeyBinding, ...] = (
    KeyBinding("cursor_up", ("up", "ctrl+p"), "Up", "Move selection up"),
    KeyBinding("cursor_down", ("down", "ctrl+n"), "Down", "Move selection down"),
    KeyBinding("page_up", ("pageup",), "PgUp", "Move selection up one page", False),
    KeyBinding("page_down", ("pagedown",), "PgDn", "Move selection down one page", False),
    KeyBinding("cursor_home", ("home",), "Home", "Jump to first result", False),
    KeyBinding("cursor_end", ("end",), "End", "Jump to last result", False),
    KeyBinding("accept", ("enter",), "Enter", "Run selected command"),
    KeyBinding("toggle_preview", ("tab",), "Tab", "Toggle preview pane"),
    KeyBinding("prev_category", ("ctrl+left",), "Ctrl-Left", "Previous category", False),
    KeyBinding("next_category", ("ctrl+right",), "Ctrl-Right", "Next category", False),
    KeyBinding("confirm", ("enter",), "Enter again", "Confirm dangerous command", False),
    KeyBinding("cancel", ("escape",), "Esc", "Clear query / close"),
)


def binding_for_action(action: str) -> KeyBinding | None:
    for binding in PALETTE_BINDINGS:
        if binding.action == action:
            return binding
    return None


def format_footer(theme: PaletteTheme, *, width: int = 100, compact: bool = False) -> str:
    """Build a plain footer line of key hints sized to *width*."""
    unicode = supports_unicode()
    sep = theme.glyph("separator") if unicode else theme.glyph("separator", " | ")
    parts: list[str] = []
    for binding in PALETTE_BINDINGS:
        if not binding.show_footer:
            continue
        if compact and binding.action not in {"cursor_up", "cursor_down", "accept", "toggle_preview", "cancel"}:
            continue
        keys = binding.keys
        key_label = keys[0]
        if binding.action in {"cursor_up", "cursor_down"}:
            key_label = theme.glyph("arrows") or key_label
        elif binding.action == "accept":
            key_label = theme.glyph("enter") or "Enter"
        elif binding.action == "toggle_preview":
            key_label = theme.glyph("tab") or "Tab"
        elif binding.action == "cancel":
            key_label = "Esc"
        parts.append(f"{key_label} {_short_label(binding)}")
    line = sep.join(parts)
    if len(line) <= width:
        return line
    # Progressively trim from the end.
    trimmed: list[str] = []
    current = ""
    for part in parts:
        candidate = f"{current}{sep}{part}" if current else part
        if len(candidate) > width:
            break
        current = candidate
        trimmed.append(part)
    return current or (line[: max(1, width - 1)] + ("…" if unicode else "..."))


def _short_label(binding: KeyBinding) -> str:
    mapping = {
        "cursor_up": "up",
        "cursor_down": "down",
        "accept": "run",
        "toggle_preview": "preview",
        "cancel": "close",
        "prev_category": "prev category",
        "next_category": "next category",
    }
    return mapping.get(binding.action, binding.label.lower())


def textual_palette_bindings() -> list[Any]:
    """Return Textual ``Binding`` objects for the modal screen.

    Returns an empty list when Textual is not installed.
    """
    try:
        from textual.binding import Binding  # type: ignore
    except Exception:
        return []
    out: list[Any] = []
    for binding in PALETTE_BINDINGS:
        if binding.action == "confirm":
            continue
        for key in binding.keys:
            try:
                out.append(
                    Binding(
                        key,
                        binding.action,
                        binding.label,
                        show=False,
                        priority=True,
                    )
                )
            except Exception:
                try:
                    out.append(Binding(key, binding.action, binding.label, show=False))
                except Exception:
                    continue
    return out


def textual_open_bindings(action: str = "open_command_palette") -> list[Any]:
    """App-level Ctrl-K / ':' bindings opening the palette."""
    try:
        from textual.binding import Binding  # type: ignore
    except Exception:
        return []
    out: list[Any] = []
    for key, show in (("ctrl+k", True), ("colon", False), (":", False)):
        try:
            out.append(Binding(key, action, "Commands", show=show, priority=True))
        except Exception:
            try:
                out.append(Binding(key, action, "Commands", show=show))
            except Exception:
                continue
    return out
