"""Render helpers combining glyphs, labels, status markers and gradients."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple, Union

from .capabilities import TerminalCapabilities, color_mode as caps_color_mode, detect_capabilities
from .catalog import get_glyph
from .glyphset import GlyphSet
from .gradient import gradient_text, to_rich_text
from .logo import render_logo as _render_logo
from .sanitizer import sanitize_text, strip_ansi
from .spinners import DEFAULT_SPINNER, spinner_frame

Palette = Union[str, Sequence]

STATUS_GLYPHS = {
    "success": "check",
    "ok": "check",
    "done": "check",
    "error": "cross",
    "fail": "cross",
    "failure": "cross",
    "warn": "warn",
    "warning": "warn",
    "info": "info",
    "note": "info",
    "pending": "pending",
    "queued": "pending",
    "running": "running",
    "active": "running",
    "blocked": "blocked",
    "question": "question",
}


def _color_mode(caps: TerminalCapabilities) -> str:
    return caps_color_mode(caps)


def render_glyph(
    name: str,
    mode: str = "unicode",
    palette: Optional[Palette] = None,
    color_mode: Optional[str] = None,
    capabilities: Optional[TerminalCapabilities] = None,
    bold: bool = False,
) -> str:
    """Render one glyph by name, applying optional gradient/color styling."""
    if capabilities is None:
        capabilities = detect_capabilities(mode=mode)
        if mode in ("ascii", "unicode", "nerd"):
            from dataclasses import replace

            # Respect explicit mode even if capability detection chose otherwise.
            capabilities = replace(
                capabilities,
                glyph_mode=mode,
                unicode=capabilities.unicode and mode != "ascii",
                nerd_font=capabilities.nerd_font or mode == "nerd",
            )
    glyphset = GlyphSet(mode=mode, capabilities=capabilities)
    char = glyphset.glyph(name)
    if palette is not None:
        cm = color_mode or _color_mode(capabilities)
        if cm != "none":
            char = gradient_text(char, palette, cm, bold=bold, skip_spaces=False)
        elif bold:
            char = f"\x1b[1m{char}\x1b[0m" if capabilities.color else char
    return char


def render_label(
    name: str,
    text: str = "",
    mode: str = "unicode",
    palette: Optional[Palette] = None,
    color_mode: Optional[str] = None,
    capabilities: Optional[TerminalCapabilities] = None,
    separator: str = " ",
    bold: bool = False,
) -> str:
    """Render ``<icon><separator><text>`` for a glyph name."""
    caps = capabilities if capabilities is not None else detect_capabilities(mode=mode)
    glyphset = GlyphSet(mode=mode, capabilities=caps)
    icon = glyphset.glyph(name)
    clean = sanitize_text(text, capabilities=caps, mode=mode)
    cm = color_mode or _color_mode(caps)
    if palette is not None and cm != "none":
        icon = gradient_text(icon, palette, cm, bold=True, skip_spaces=False)
        if clean.strip():
            clean = gradient_text(clean, palette, cm, bold=bold)
    elif bold and caps.color:
        clean = f"\x1b[1m{clean}\x1b[0m"
    if not clean:
        return icon
    return f"{icon}{separator}{clean}"


def render_status(
    kind: str,
    text: str = "",
    mode: str = "unicode",
    palette: Optional[Palette] = None,
    color_mode: Optional[str] = None,
    capabilities: Optional[TerminalCapabilities] = None,
    bold: bool = False,
) -> str:
    """Render a status line such as ``✓ compiled model``."""
    key = kind.strip().lower()
    if key not in STATUS_GLYPHS:
        raise KeyError(f"unknown status kind: {kind!r} (expected one of {', '.join(sorted(STATUS_GLYPHS))})")
    return render_label(
        STATUS_GLYPHS[key],
        text,
        mode=mode,
        palette=palette,
        color_mode=color_mode,
        capabilities=capabilities,
        bold=bold,
    )


def render_spinner(
    name: str = DEFAULT_SPINNER,
    tick: int = 0,
    mode: str = "unicode",
    palette: Optional[Palette] = None,
    color_mode: Optional[str] = None,
    capabilities: Optional[TerminalCapabilities] = None,
) -> str:
    """Render the current spinner frame for ``tick``."""
    caps = capabilities if capabilities is not None else detect_capabilities(mode=mode)
    glyphset = GlyphSet(mode=mode, capabilities=caps)
    frame = spinner_frame(name, tick, glyphset.mode)
    cm = color_mode or _color_mode(caps)
    if palette is not None and cm != "none":
        frame = gradient_text(frame, palette, cm, skip_spaces=False)
    return frame


def render_progress(
    ratio: float,
    width: int = 24,
    mode: str = "unicode",
    style: str = "block",
    palette: Optional[Palette] = None,
    show_percent: bool = False,
    capabilities: Optional[TerminalCapabilities] = None,
) -> str:
    caps = capabilities if capabilities is not None else detect_capabilities(mode=mode)
    glyphset = GlyphSet(mode=mode, capabilities=caps)
    stops = palette if palette is not None else None
    if palette is not None and caps.color:
        cm = caps_color_mode(caps)
        if cm == "none":
            stops = None
    return glyphset.progress_bar(ratio, width, style, show_percent, stops)


def render_sparkline(
    values: Sequence[float],
    width: Optional[int] = None,
    mode: str = "unicode",
    palette: Optional[Palette] = None,
    capabilities: Optional[TerminalCapabilities] = None,
) -> str:
    caps = capabilities if capabilities is not None else detect_capabilities(mode=mode)
    glyphset = GlyphSet(mode=mode, capabilities=caps)
    stops = palette if palette is not None and caps.color else None
    return glyphset.sparkline(values, width, palette=stops)


def render_box(
    lines: Sequence[str],
    mode: str = "unicode",
    style: str = "rounded",
    width: Optional[int] = None,
    title: Optional[str] = None,
    padding: int = 1,
    align: str = "left",
    capabilities: Optional[TerminalCapabilities] = None,
) -> List[str]:
    caps = capabilities if capabilities is not None else detect_capabilities(mode=mode)
    glyphset = GlyphSet(mode=mode, capabilities=caps)
    clean = [sanitize_text(line, capabilities=caps, mode=mode) for line in lines]
    title_clean = sanitize_text(title, capabilities=caps, mode=mode) if title else None
    return glyphset.box(clean, width=width, style=style, title=title_clean, padding=padding, align=align)


def render_separator(
    width: int = 40,
    mode: str = "unicode",
    style: str = "line",
    label: Optional[str] = None,
    capabilities: Optional[TerminalCapabilities] = None,
) -> str:
    caps = capabilities if capabilities is not None else detect_capabilities(mode=mode)
    glyphset = GlyphSet(mode=mode, capabilities=caps)
    lab = sanitize_text(label, capabilities=caps, mode=mode) if label else None
    return glyphset.separator(width, style, label=lab)


def render_banner(
    text: str,
    mode: str = "unicode",
    palette: Palette = "qwan",
    width: int = 40,
    capabilities: Optional[TerminalCapabilities] = None,
) -> List[str]:
    """Render a gradient title line between separators."""
    caps = capabilities if capabilities is not None else detect_capabilities(mode=mode)
    glyphset = GlyphSet(mode=mode, capabilities=caps)
    clean = sanitize_text(text, capabilities=caps, mode=mode)
    cm = caps_color_mode(caps)
    if cm != "none":
        title = gradient_text(clean, palette, cm, bold=True)
    else:
        title = clean
    return [glyphset.separator(width, "line"), title, glyphset.separator(width, "line")]


@dataclass
class Renderer:
    """Stateful render helper bound to a GlyphSet / terminal capabilities."""

    glyphs: GlyphSet = field(default_factory=GlyphSet)
    palette: Palette = "qwan"
    bold: bool = False

    @property
    def mode(self) -> str:
        return self.glyphs.mode

    @property
    def capabilities(self) -> TerminalCapabilities:
        return self.glyphs.capabilities

    @property
    def color_mode(self) -> str:
        return caps_color_mode(self.capabilities)

    def glyph(self, name: str, palette: Optional[Palette] = None, bold: Optional[bool] = None) -> str:
        char = self.glyphs.glyph(name)
        cm = self.color_mode
        if cm != "none" and (palette is not None or self.palette is not None):
            char = gradient_text(
                char,
                palette if palette is not None else self.palette,
                cm,
                bold=self.bold if bold is None else bold,
                skip_spaces=False,
            )
        return char

    def text(self, text: str, palette: Optional[Palette] = None, bold: Optional[bool] = None) -> str:
        clean = sanitize_text(text, capabilities=self.capabilities, mode=self.mode,
                              preserve_ansi=True)
        cm = self.color_mode
        if palette is None:
            palette = self.palette
        if palette is not None and cm != "none" and clean:
            return gradient_text(
                clean,
                palette,
                cm,
                bold=self.bold if bold is None else bold,
            )
        if (self.bold if bold is None else bold) and cm != "none":
            return f"\x1b[1m{clean}\x1b[0m"
        return clean

    def label(self, name: str, text: str = "", separator: str = " ", palette: Optional[Palette] = None) -> str:
        icon = self.glyph(name, palette=palette, bold=True)
        clean = sanitize_text(text, capabilities=self.capabilities, mode=self.mode)
        if not clean:
            return icon
        return f"{icon}{separator}{self.text(clean, palette=palette)}"

    def status(self, kind: str, text: str = "", palette: Optional[Palette] = None) -> str:
        key = kind.strip().lower()
        if key not in STATUS_GLYPHS:
            raise KeyError(f"unknown status kind: {kind!r}")
        return self.label(STATUS_GLYPHS[key], text, palette=palette)

    def spinner(self, name: str = DEFAULT_SPINNER, tick: int = 0) -> str:
        return render_spinner(
            name,
            tick,
            mode=self.mode,
            palette=self.palette if self.color_mode != "none" else None,
            color_mode=self.color_mode,
            capabilities=self.capabilities,
        )

    def progress(self, ratio: float, width: int = 24, style: str = "block", show_percent: bool = False) -> str:
        return self.glyphs.progress_bar(
            ratio,
            width,
            style,
            show_percent,
            self.palette if self.color_mode != "none" else None,
        )

    def sparkline(self, values: Sequence[float], width: Optional[int] = None) -> str:
        return self.glyphs.sparkline(
            values,
            width,
            palette=self.palette if self.color_mode != "none" else None,
        )

    def box(self, lines: Sequence[str], **kwargs) -> List[str]:
        clean = [sanitize_text(line, capabilities=self.capabilities, mode=self.mode) for line in lines]
        if "title" in kwargs and kwargs["title"]:
            kwargs["title"] = sanitize_text(kwargs["title"], capabilities=self.capabilities, mode=self.mode)
        return self.glyphs.box(clean, **kwargs)

    def separator(self, width: int = 40, style: str = "line", label: Optional[str] = None) -> str:
        lab = sanitize_text(label, capabilities=self.capabilities, mode=self.mode) if label else None
        return self.glyphs.separator(width, style, label=lab)

    def logo(self, variant: str = "full", shade: bool = False, palette: Optional[Palette] = None) -> str:
        return _render_logo(
            mode=self.mode,
            palette=self.palette if palette is None else palette,
            color_mode=self.color_mode,
            variant=variant,
            bold=self.bold,
            shade=shade,
            capabilities=self.capabilities,
        )

    def rich(self, text: str, palette: Optional[Palette] = None):
        return to_rich_text(
            text,
            self.palette if palette is None else palette,
            self.color_mode,
            bold=self.bold,
        )

    def sanitize(self, text: str, fallback: str = "replace") -> str:
        return sanitize_text(text, capabilities=self.capabilities, mode=self.mode, fallback=fallback)


__all__ = [
    "Renderer",
    "STATUS_GLYPHS",
    "render_banner",
    "render_box",
    "render_glyph",
    "render_label",
    "render_progress",
    "render_separator",
    "render_sparkline",
    "render_spinner",
    "render_status",
]
