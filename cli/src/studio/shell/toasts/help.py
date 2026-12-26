"""Inline help and key reference for toasts and the notification center.

The text is intentionally plain and ASCII-friendly so it can be shown inside
the notification center overlay, in a plain terminal fallback, or returned by
the palette/help integration without loading Rich or Textual.
"""

from __future__ import annotations

from typing import Optional, Sequence

from ..glyphs import ShellGlyphs, join_hints, wrap


TOAST_SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("F8", "open notifications"),
    ("Enter", "run action / dismiss info"),
    ("Esc", "close center"),
    ("mouse", "click info/success to dismiss"),
)

CENTER_SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("Up/Down", "select notification"),
    ("Home/End", "first / last"),
    ("PgUp/PgDn", "page history"),
    ("Enter", "run selected action"),
    ("d", "dismiss selected record"),
    ("c", "clear visible toasts"),
    ("C", "clear non-persistent history"),
    ("f", "cycle severity filter"),
    ("u", "toggle unread filter"),
    ("/", "search history"),
    ("x", "clear filters/search"),
    ("m", "mark all read"),
    ("Space", "mark selected read"),
    ("r", "reload/retry"),
    ("?", "toggle this help"),
    ("Esc/q", "close center"),
)

TOAST_HELP_LINES: tuple[str, ...] = (
    "Toasts stack newest first, up to 4 cards. Older cards stay in history.",
    "Info and success dismiss after 4s, warnings after 6s; errors stay sticky.",
    "Dwell timers pause while a modal is open. Hover does not pause them.",
    "Error and warning cards carry a glyph plus a severity word, never color alone.",
    "Info/success cards dismiss on body click; errors and warnings require",
    "their action button, a dismiss key in the center, or explicit resolve.",
    "Action buttons show their shortcut; Enter activates the first action.",
    "Sound cues are off unless opted in via sound policy or QWAN_STUDIO_SOUND.",
    "Progress updates redraw the same card in place and never steal focus.",
)

CENTER_HELP_LINES: tuple[str, ...] = (
    "The center lists history newest first with timestamps and severity words.",
    "Select rows with arrows/j/k or the mouse; Enter or double-click runs the",
    "first enabled action. d removes the selected record, c clears visible",
    "toasts, and C clears non-persistent history.",
    "f cycles severity filters, u shows unread only, / searches title, body,",
    "code, and source; x resets all filters. m marks every record read.",
    "Errors are marked with a glyph and the word ERROR; unread rows say unread.",
    "Loading shows a static indicator, empty shows guidance, errors show a",
    "message with r to retry. Press ? again or Esc to return to the list.",
)


def _hints(
    hints: Sequence[tuple[str, str]],
    glyphs: Optional[ShellGlyphs] = None,
) -> list[str]:
    glyphs = glyphs or ShellGlyphs()
    return [join_hints(glyphs, hints)]


def toast_help_lines(
    glyphs: Optional[ShellGlyphs] = None,
    *,
    width: int = 72,
) -> list[str]:
    """Wrapped inline help lines for the toast stack."""

    out: list[str] = []
    for line in TOAST_HELP_LINES:
        out.extend(wrap(line, max(12, int(width))) or [""])
    out.append("")
    out.extend(wrap("Keys: " + join_hints(glyphs or ShellGlyphs(), TOAST_SHORTCUTS), max(12, int(width))))
    return out


def center_help_lines(
    glyphs: Optional[ShellGlyphs] = None,
    *,
    width: int = 72,
) -> list[str]:
    """Wrapped inline help lines for the notification center."""

    out: list[str] = []
    for line in CENTER_HELP_LINES:
        out.extend(wrap(line, max(12, int(width))) or [""])
    out.append("")
    out.extend(wrap("Keys: " + join_hints(glyphs or ShellGlyphs(), CENTER_SHORTCUTS), max(12, int(width))))
    return out


def shortcut_rows(
    section: str = "center",
    glyphs: Optional[ShellGlyphs] = None,
) -> list[tuple[str, str]]:
    """Structured shortcut table for HUD/help integration."""

    items = TOAST_SHORTCUTS if str(section).lower() in ("toast", "toasts", "stack") else CENTER_SHORTCUTS
    return list(items)


def help_text(section: str = "center", *, glyphs: Optional[ShellGlyphs] = None, width: int = 72) -> str:
    lines = (
        toast_help_lines(glyphs, width=width)
        if str(section).lower() in ("toast", "toasts", "stack")
        else center_help_lines(glyphs, width=width)
    )
    return "\n".join(lines)


__all__ = [
    "CENTER_HELP_LINES",
    "CENTER_SHORTCUTS",
    "TOAST_HELP_LINES",
    "TOAST_SHORTCUTS",
    "center_help_lines",
    "help_text",
    "shortcut_rows",
    "toast_help_lines",
]
