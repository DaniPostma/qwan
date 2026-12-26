"""Glyph, state and box-drawing maps with Unicode and ASCII forms.

Colour never carries meaning alone: every state maps to a glyph **and** a word
(``✓ ok``, ``✕ fail``, ``● running``), and every Unicode glyph has an ASCII
fallback so layout width is stable in ``--ascii`` mode or non-UTF-8 locales.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Optional, Union

from .palette import RETRIEVAL_CATEGORIES

__all__ = [
    "BORDERS",
    "BOX_ASCII",
    "BOX_ROUNDED",
    "COMPONENT_GLYPHS",
    "ICON_GLYPHS",
    "PROGRESS_GLYPHS",
    "SPINNER_ASCII",
    "SPINNER_UNICODE",
    "STATE_GLYPHS",
    "STATE_GLYPH_ORDER",
    "BorderSet",
    "GlyphSpec",
    "StateGlyph",
    "box_glyphs",
    "glyph",
    "progress_bar",
    "retrieval_glyph",
    "spinner_frame",
    "spinner_frames",
    "state_glyph",
    "state_glyph_text",
    "status_glyph",
]


@dataclass(frozen=True, slots=True)
class GlyphSpec:
    """One glyph with its Unicode and ASCII forms."""

    name: str
    unicode: str
    ascii: str
    description: str = ""

    def get(self, ascii_mode: bool = False) -> str:
        return self.ascii if ascii_mode else self.unicode


@dataclass(frozen=True, slots=True)
class StateGlyph:
    """Visual + textual representation for a UI/runtime state."""

    state: str
    glyph: str
    ascii_glyph: str
    label: str
    tone: str
    attrs: tuple[str, ...] = ()
    description: str = ""

    def symbol(self, ascii_mode: bool = False) -> str:
        return self.ascii_glyph if ascii_mode else self.glyph

    def text(self, ascii_mode: bool = False) -> str:
        """Glyph plus word, never colour-alone meaningful."""
        return f"{self.symbol(ascii_mode)} {self.label}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "glyph": self.glyph,
            "ascii": self.ascii_glyph,
            "label": self.label,
            "tone": self.tone,
            "attrs": list(self.attrs),
        }


STATE_GLYPH_ORDER: tuple[str, ...] = (
    "idle",
    "queued",
    "running",
    "success",
    "warning",
    "error",
    "cancelled",
    "skipped",
    "disabled",
    "selected",
    "focused",
    "collapsed",
    "expanded",
    "locked",
    "info",
    "loading",
)

STATE_GLYPHS: Mapping[str, StateGlyph] = MappingProxyType(
    {
        "idle": StateGlyph("idle", "•", ".", "idle", "status_idle"),
        "queued": StateGlyph("queued", "○", "o", "queued", "info", (), "Waiting for a slot."),
        "running": StateGlyph("running", "●", "*", "running", "accent", (), "Active; no blink."),
        "success": StateGlyph("success", "✓", "+", "ok", "success", ("bold",), "Completed/passed."),
        "warning": StateGlyph("warning", "!", "!", "warn", "warning", ("bold",), "Degraded/fixable."),
        "error": StateGlyph("error", "✕", "x", "fail", "error", ("bold",), "Failed/error."),
        "cancelled": StateGlyph("cancelled", "⊘", "-", "skipped", "text_muted", (), "Cancelled/skipped (tables use -)."),
        "skipped": StateGlyph("skipped", "–", "-", "skipped", "text_subtle", (), "Not run."),
        "disabled": StateGlyph("disabled", "–", "-", "disabled", "text_subtle", ("dim",), "Unavailable control; label explains why."),
        "selected": StateGlyph("selected", "▌", ">", "selected", "accent", ("bold",), "Left bar; ASCII uses > marker."),
        "focused": StateGlyph("focused", "▷", ">", "focused", "focus_ring", ("bold",), "Focus-visible marker; border/ring also shown."),
        "collapsed": StateGlyph("collapsed", "▸", ">", "collapsed", "text_muted"),
        "expanded": StateGlyph("expanded", "▾", "v", "expanded", "text_muted"),
        "locked": StateGlyph("locked", "⊘", "-", "read-only", "text_muted", (), "Word 'read-only'; no padlock emoji."),
        "info": StateGlyph("info", "i", "i", "info", "info", (), "Info badge/callout."),
        "loading": StateGlyph("loading", "…", "...", "loading", "text_muted", (), "Static under reduced motion."),
    }
)


COMPONENT_GLYPHS: Mapping[str, GlyphSpec] = MappingProxyType(
    {
        "brand": GlyphSpec("brand", "◆", "*", "Brand/signal mark."),
        "success": GlyphSpec("success", "✓", "+", "Passed check."),
        "error": GlyphSpec("error", "✕", "x", "Failed check."),
        "warning": GlyphSpec("warning", "▲", "!", "Warning inside dense tables (!)."),
        "info": GlyphSpec("info", "i", "i", "Informational badge."),
        "running": GlyphSpec("running", "●", "*", "Active job."),
        "queued": GlyphSpec("queued", "○", "o", "Queued item."),
        "idle": GlyphSpec("idle", "•", ".", "Idle marker."),
        "cancelled": GlyphSpec("cancelled", "⊘", "-", "Cancelled item."),
        "selected_bar": GlyphSpec("selected_bar", "▌", ">", "Selected row left bar."),
        "collapsed": GlyphSpec("collapsed", "▸", ">", "Collapsed disclosure."),
        "expanded": GlyphSpec("expanded", "▾", "v", "Expanded disclosure."),
        "breadcrumb": GlyphSpec("breadcrumb", "›", ">", "Breadcrumb/prompt separator."),
        "prompt": GlyphSpec("prompt", "›", ">", "Input prompt caret."),
        "arrow_up": GlyphSpec("arrow_up", "↑", "^", "Up arrow / scroll up."),
        "arrow_down": GlyphSpec("arrow_down", "↓", "v", "Down arrow / scroll down."),
        "arrow_left": GlyphSpec("arrow_left", "‹", "<", "Previous tab/page."),
        "arrow_right": GlyphSpec("arrow_right", "›", ">", "Next tab/page."),
        "enter": GlyphSpec("enter", "⏎", "Enter", "Submit/enter key."),
        "bullet": GlyphSpec("bullet", "•", "-", "List bullet."),
        "ellipsis": GlyphSpec("ellipsis", "…", "...", "Truncation."),
        "external": GlyphSpec("external", "↗", "[open]", "Open externally."),
        "rule_heavy": GlyphSpec("rule_heavy", "━", "=", "Heavy rule / progress fill."),
        "rule_light": GlyphSpec("rule_light", "─", "-", "Light rule."),
        "tab_underline": GlyphSpec("tab_underline", "━━", "^^", "Active tab underline."),
        "tree_branch": GlyphSpec("tree_branch", "├─", "|-", "Tree branch."),
        "tree_last": GlyphSpec("tree_last", "└─", "\\-", "Last tree branch."),
        "tree_vertical": GlyphSpec("tree_vertical", "│", "|", "Tree vertical guide."),
        "scrollbar_thumb": GlyphSpec("scrollbar_thumb", "█", "#", "Scrollbar thumb."),
        "scrollbar_track": GlyphSpec("scrollbar_track", "░", ".", "Scrollbar track."),
        "divider_vertical": GlyphSpec("divider_vertical", "│", "|", "Pane divider."),
        "overflow_up": GlyphSpec("overflow_up", "▲", "^", "More content above."),
        "overflow_down": GlyphSpec("overflow_down", "▼", "v", "More content below."),
        "signal_dot": GlyphSpec("signal_dot", "●", "*", "Static brand signal dot."),
    }
)

#: Alias: icons are component glyphs.
ICON_GLYPHS = COMPONENT_GLYPHS

SPINNER_UNICODE: tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
SPINNER_ASCII: tuple[str, ...] = ("|", "/", "-", "\\")

PROGRESS_GLYPHS: Mapping[str, tuple[str, str]] = MappingProxyType(
    {
        "unicode": ("━", "─"),
        "ascii": ("#", "-"),
        "block": ("█", "░"),
    }
)


@dataclass(frozen=True, slots=True)
class BorderSet:
    """Complete box-drawing set for one border style."""

    style: str
    top_left: str
    top_right: str
    bottom_left: str
    bottom_right: str
    horizontal: str
    vertical: str
    tee_left: str
    tee_right: str
    tee_down: str
    tee_up: str
    cross: str

    def corners(self) -> tuple[str, str, str, str]:
        return (self.top_left, self.top_right, self.bottom_left, self.bottom_right)

    def wrap(self, content: str, *, title: str = "", padding: int = 1) -> str:
        """Render a simple padded box (single line content; callers add rows)."""
        inner_width = len(content) + padding * 2
        title_text = f" {title} " if title else ""
        fill = max(0, inner_width - len(title_text))
        top = f"{self.top_left}{self.horizontal}{title_text}{self.horizontal * fill}{self.top_right}"
        if not title:
            top = f"{self.top_left}{self.horizontal * inner_width}{self.top_right}"
        body = f"{self.vertical}{' ' * padding}{content}{' ' * padding}{self.vertical}"
        bottom = f"{self.bottom_left}{self.horizontal * inner_width}{self.bottom_right}"
        return "\n".join((top, body, bottom))

    def as_dict(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


BOX_ROUNDED = BorderSet(
    "rounded", "╭", "╮", "╰", "╯", "─", "│", "├", "┤", "┬", "┴", "┼"
)
BOX_ASCII = BorderSet(
    "ascii", "+", "+", "+", "+", "-", "|", "+", "+", "+", "+", "+"
)
BOX_NONE = BorderSet(
    "none", " ", " ", " ", " ", " ", " ", " ", " ", " ", " ", " "
)
BORDERS: Mapping[str, BorderSet] = MappingProxyType(
    {"rounded": BOX_ROUNDED, "ascii": BOX_ASCII, "square": BOX_ASCII, "none": BOX_NONE}
)


def box_glyphs(style: str = "rounded", *, ascii_mode: bool = False) -> BorderSet:
    """Return a border set; ASCII mode forces the square ``+--+`` frame."""
    if ascii_mode:
        return BOX_ASCII
    key = str(style or "rounded").strip().lower()
    aliases = {"single": "rounded", "default": "rounded", "plain": "ascii", "heavy": "rounded", "double": "rounded"}
    key = aliases.get(key, key)
    if key not in BORDERS:
        raise KeyError(f"Unknown box style {style!r}; expected one of rounded, ascii, none")
    return BORDERS[key]


def glyph(name: str, *, ascii_mode: bool = False) -> str:
    """Look up a component glyph."""
    key = str(name or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key not in COMPONENT_GLYPHS:
        raise KeyError(f"Unknown glyph {name!r}; expected one of {', '.join(COMPONENT_GLYPHS)}")
    return COMPONENT_GLYPHS[key].get(ascii_mode)


def state_glyph(state: str, *, ascii_mode: bool = False) -> StateGlyph:
    """Return the :class:`StateGlyph` for a state name."""
    key = str(state or "idle").strip().lower().replace("-", "_")
    aliases = {
        "ok": "success",
        "pass": "success",
        "passed": "success",
        "done": "success",
        "warn": "warning",
        "fail": "error",
        "failed": "error",
        "err": "error",
        "canceled": "cancelled",
        "skip": "skipped",
        "current": "selected",
        "focus": "focused",
        "active": "running",
        "pending": "queued",
        "locked_read_only": "locked",
        "read_only": "locked",
    }
    key = aliases.get(key, key)
    if key not in STATE_GLYPHS:
        raise KeyError(f"Unknown state glyph {state!r}; expected one of {', '.join(STATE_GLYPH_ORDER)}")
    return STATE_GLYPHS[key]


def status_glyph(state: str, *, ascii_mode: bool = False) -> str:
    """Glyph for status-bar states (same table as state glyphs)."""
    return state_glyph(state, ascii_mode=ascii_mode).symbol(ascii_mode)


def state_glyph_text(state: str, *, ascii_mode: bool = False, label: Optional[str] = None) -> str:
    """``glyph label`` (e.g. ``✓ ok``); status cells should always show the word."""
    token = state_glyph(state, ascii_mode=ascii_mode)
    text = label if label is not None else token.label
    return f"{token.symbol(ascii_mode)} {text}"


def spinner_frames(*, ascii_mode: bool = False, reduced_motion: bool = False) -> tuple[str, ...]:
    """Braille spinner frames; static ``…`` when reduced motion or ASCII."""
    if reduced_motion:
        return ("…",)
    return SPINNER_ASCII if ascii_mode else SPINNER_UNICODE


def spinner_frame(
    tick: int,
    *,
    ascii_mode: bool = False,
    reduced_motion: bool = False,
) -> str:
    frames = spinner_frames(ascii_mode=ascii_mode, reduced_motion=reduced_motion)
    return frames[int(tick) % len(frames)]


def progress_bar(
    percent: float,
    width: int = 24,
    *,
    ascii_mode: bool = False,
    style: str = "unicode",
    show_percent: bool = True,
    brackets: bool = True,
) -> str:
    """Render a deterministic progress bar (clamped 0..100).

    Unicode uses ``━``/``─``; ASCII uses ``#``/``-``.  In ASCII mode with
    brackets the output is ``[####------] 42%``.
    """
    pct = max(0.0, min(100.0, float(percent)))
    count = max(1, int(width))
    filled = int(round(pct / 100.0 * count))
    filled = max(0, min(count, filled))
    if ascii_mode or style == "ascii":
        fill_char, track_char = PROGRESS_GLYPHS["ascii"]
    elif style in PROGRESS_GLYPHS:
        fill_char, track_char = PROGRESS_GLYPHS[style]
    else:
        raise KeyError(f"Unknown progress style {style!r}; expected one of {', '.join(PROGRESS_GLYPHS)}")
    bar = fill_char * filled + track_char * (count - filled)
    if brackets:
        bar = f"[{bar}]"
    if show_percent:
        return f"{bar} {int(round(pct))}%"
    return bar


def retrieval_glyph(category: str, *, ascii_mode: bool = False) -> str:
    """Glyph for a retrieval category (neural/trace/graph/index)."""
    key = str(category or "").strip().lower()
    if key not in RETRIEVAL_CATEGORIES:
        raise KeyError(f"Unknown retrieval category {category!r}; expected one of {', '.join(RETRIEVAL_CATEGORIES)}")
    info = RETRIEVAL_CATEGORIES[key]
    return info.ascii_glyph if ascii_mode else info.glyph
