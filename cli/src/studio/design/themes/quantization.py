"""Terminal colour tiers, fallback quantisation and ANSI SGR helpers.

The theme system produces truecolor values as its source of truth.  Terminal
renderers may request a lower capability tier:

``truecolor``
    24-bit colour; translucent values are composited when requested.
``256``
    XTerm-256 palette indices (curated fallbacks win over nearest match).
``16``
    Standard/bright ANSI-16 colours using the same curated-first policy.
``mono``
    No colour; bold/reverse/underline attributes and glyphs carry meaning.

A curated fallback of ``-1`` means "terminal default/monochrome fallback";
formatters skip the colour component and quantisers fall back to nearest match
so exports never emit an invalid palette index.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from enum import Enum
from typing import Any

from .color import (
    ANSI16_PALETTE,
    ANSI256_PALETTE,
    Color,
    ansi16_index,
    nearest_ansi16,
    nearest_ansi256,
)

__all__ = [
    "ColorTier",
    "ANSI_ATTR_CODES",
    "parse_tier",
    "detect_color_tier",
    "detect_ascii_mode",
    "detect_reduced_motion",
    "palette_for_tier",
    "palette_index",
    "quantize_color",
    "quantize_tokens",
    "quantize_theme",
    "format_terminal_color",
    "format_background_color",
    "style_sequence",
    "paint",
]


class ColorTier(str, Enum):
    """Terminal colour capability."""

    TRUECOLOR = "truecolor"
    ANSI256 = "256"
    ANSI16 = "16"
    MONO = "mono"

    @classmethod
    def parse(cls, value: "ColorTier | str | None") -> "ColorTier":
        if isinstance(value, cls):
            return value
        if value is None:
            return cls.TRUECOLOR
        text = str(value).strip().lower().replace("_", "-").replace(" ", "")
        aliases = {
            "truecolor": cls.TRUECOLOR,
            "true-color": cls.TRUECOLOR,
            "true": cls.TRUECOLOR,
            "24bit": cls.TRUECOLOR,
            "24-bit": cls.TRUECOLOR,
            "24": cls.TRUECOLOR,
            "rgb": cls.TRUECOLOR,
            "full": cls.TRUECOLOR,
            "auto": cls.TRUECOLOR,
            "256": cls.ANSI256,
            "ansi256": cls.ANSI256,
            "ansi-256": cls.ANSI256,
            "8bit": cls.ANSI256,
            "8-bit": cls.ANSI256,
            "xterm256": cls.ANSI256,
            "xterm-256": cls.ANSI256,
            "16": cls.ANSI16,
            "ansi16": cls.ANSI16,
            "ansi-16": cls.ANSI16,
            "4bit": cls.ANSI16,
            "4-bit": cls.ANSI16,
            "basic": cls.ANSI16,
            "ansi": cls.ANSI16,
            "tty": cls.ANSI16,
            "dumb": cls.ANSI16,
            "mono": cls.MONO,
            "monochrome": cls.MONO,
            "none": cls.MONO,
            "no": cls.MONO,
            "nocolor": cls.MONO,
            "no-color": cls.MONO,
            "never": cls.MONO,
            "off": cls.MONO,
            "0": cls.MONO,
        }
        if text in aliases:
            return aliases[text]
        raise ValueError(f"unknown colour tier: {value!r}")

    @property
    def is_truecolor(self) -> bool:
        return self is ColorTier.TRUECOLOR

    @property
    def is_256(self) -> bool:
        return self is ColorTier.ANSI256

    @property
    def is_16(self) -> bool:
        return self is ColorTier.ANSI16

    @property
    def is_mono(self) -> bool:
        return self is ColorTier.MONO

    @property
    def supports_color(self) -> bool:
        return self is not ColorTier.MONO

    @property
    def depth_bits(self) -> int:
        if self is ColorTier.TRUECOLOR:
            return 24
        if self is ColorTier.ANSI256:
            return 8
        if self is ColorTier.ANSI16:
            return 4
        return 0


def parse_tier(value: "ColorTier | str | None", *, default: ColorTier = ColorTier.TRUECOLOR) -> ColorTier:
    """Parse a tier or return ``default`` for ``None``/empty/auto."""
    if value is None:
        return default
    if isinstance(value, ColorTier):
        return value
    if str(value).strip().lower() in ("", "auto"):
        return default
    return ColorTier.parse(value)


TRUE_TERMS: tuple[str, ...] = (
    "kitty",
    "wezterm",
    "alacritty",
    "foot",
    "ghostty",
    "iterm2",
    "iterm.app",
    "rio",
)


def detect_color_tier(
    env: Mapping[str, str] | None = None,
    *,
    force: "ColorTier | str | None" = None,
    default: ColorTier = ColorTier.ANSI16,
) -> ColorTier:
    """Infer terminal colour capability from environment variables.

    Precedence: ``force`` argument -> explicit ``QWAN_COLOR_MODE`` /
    ``QWAN_COLOR_DEPTH`` / ``QWAN_COLOR_TIER`` -> ``QWAN_COLOR=never`` or
    ``NO_COLOR`` -> ``FORCE_COLOR`` -> ``COLORTERM`` -> ``TERM`` -> default.
    """
    if force is not None and str(force).strip().lower() not in ("", "auto"):
        return ColorTier.parse(force)
    environment = os.environ if env is None else env
    for key in ("QWAN_COLOR_MODE", "QWAN_COLOR_DEPTH", "QWAN_COLOR_TIER"):
        raw = environment.get(key)
        if raw and str(raw).strip().lower() not in ("auto", ""):
            try:
                return ColorTier.parse(raw)
            except ValueError:
                pass
    qwan_color = str(environment.get("QWAN_COLOR", "") or "").strip().lower()
    if qwan_color in ("never", "none", "no", "off"):
        return ColorTier.MONO
    if qwan_color in ("always", "truecolor", "24bit"):
        return ColorTier.TRUECOLOR
    if environment.get("NO_COLOR") not in (None, ""):
        return ColorTier.MONO
    force_color = environment.get("FORCE_COLOR")
    if force_color not in (None, ""):
        text = str(force_color).strip().lower()
        if text in ("0", "false", "no"):
            return ColorTier.MONO
        if text in ("3", "truecolor", "24bit"):
            return ColorTier.TRUECOLOR
        if text == "2":
            return ColorTier.ANSI256
        if text in ("1", "true", "yes"):
            return ColorTier.ANSI16
    term = str(environment.get("TERM", "") or "").strip().lower()
    colorterm = str(environment.get("COLORTERM", "") or "").strip().lower()
    if term in ("dumb", "unknown"):
        return ColorTier.MONO
    if "truecolor" in colorterm or "24bit" in colorterm:
        return ColorTier.TRUECOLOR
    if any(name in term for name in TRUE_TERMS):
        return ColorTier.TRUECOLOR
    if "direct" in term or "truecolor" in term:
        return ColorTier.TRUECOLOR
    if "256color" in term or "256" in colorterm:
        return ColorTier.ANSI256
    if term.startswith("xterm") or any(
        token in term for token in ("screen", "tmux", "rxvt", "vt100", "linux", "ansi")
    ):
        return ColorTier.ANSI16
    if not term and not colorterm:
        return default
    return default


def detect_ascii_mode(env: Mapping[str, str] | None = None) -> bool:
    """Return true when ASCII glyph fallbacks are requested."""
    environment = os.environ if env is None else env
    for key in ("QWAN_ASCII", "QWAN_ASCII_ONLY"):
        value = str(environment.get(key, "") or "").strip().lower()
        if value in ("1", "true", "yes", "on"):
            return True
        if value in ("0", "false", "no", "off"):
            return False
    if str(environment.get("QWAN_UNICODE", "") or "").strip().lower() in ("0", "false", "no", "off"):
        return True
    return False


def detect_reduced_motion(
    env: Mapping[str, str] | None = None,
    *,
    explicit: bool | None = None,
) -> bool:
    """Return true when motion should collapse to zero duration."""
    if explicit is not None:
        return bool(explicit)
    environment = os.environ if env is None else env
    for key in ("QWAN_NO_MOTION", "QWAN_REDUCED_MOTION"):
        value = str(environment.get(key, "") or "").strip().lower()
        if value in ("1", "true", "yes", "on"):
            return True
    if str(environment.get("TERM", "") or "").strip().lower() == "dumb":
        return True
    if environment.get("CI"):
        return True
    return False


def palette_for_tier(tier: "ColorTier | str") -> tuple[Color, ...] | None:
    """Return the fallback palette for ``tier`` (``None`` for truecolor/mono)."""
    resolved = ColorTier.parse(tier)
    if resolved is ColorTier.ANSI256:
        return ANSI256_PALETTE
    if resolved is ColorTier.ANSI16:
        return ANSI16_PALETTE
    return None


def palette_index(
    color: "Color | str",
    tier: "ColorTier | str",
    *,
    background: "Color | str | None" = None,
    x256: int | None = None,
    ansi16: int | None = None,
) -> int | None:
    """Return the fallback palette index for ``color`` or ``None``."""
    resolved = ColorTier.parse(tier)
    if resolved is ColorTier.TRUECOLOR or resolved is ColorTier.MONO:
        return None
    value = Color.parse(color)
    if resolved is ColorTier.ANSI256:
        if x256 is not None and 0 <= int(x256) <= 255:
            return int(x256)
        return nearest_ansi256(value, background=background)
    if ansi16 is not None:
        index = int(ansi16)
        if 0 <= index <= 15:
            return index
    return nearest_ansi16(value, background=background)


def quantize_color(
    color: "Color | str",
    tier: "ColorTier | str" = ColorTier.TRUECOLOR,
    *,
    background: "Color | str | None" = None,
    flatten: bool = True,
    x256: int | None = None,
    ansi16: int | None = None,
    monochrome: bool = False,
) -> Color:
    """Quantise ``color`` to the palette of ``tier``.

    Truecolor preserves alpha unless ``flatten`` is true and a background is
    supplied/implied.  Mono maps to black/white by luminance.  Explicit curated
    fallback indices take precedence, except the sentinel ``-1`` which is
    ignored here (formatters handle default colour separately).
    """
    resolved = ColorTier.MONO if monochrome else ColorTier.parse(tier)
    value = Color.parse(color)
    bg = Color.parse(background) if background is not None else Color(0, 0, 0, 1.0)
    if resolved is ColorTier.TRUECOLOR:
        if flatten and value.a < 1.0:
            return value.flatten(bg)
        return value
    if resolved is ColorTier.MONO:
        if value.a < 1.0:
            value = value.flatten(bg)
        luminance = value.relative_luminance()
        return Color(255, 255, 255, 1.0) if luminance >= 0.5 else Color(0, 0, 0, 1.0)
    if resolved is ColorTier.ANSI256:
        index = x256 if (x256 is not None and 0 <= int(x256) <= 255) else None
        if index is None:
            if value.a < 1.0:
                value = value.flatten(bg)
            index = nearest_ansi256(value)
        return ANSI256_PALETTE[int(index)]
    # ANSI-16
    index = ansi16 if (ansi16 is not None and 0 <= int(ansi16) <= 15) else None
    if index is None:
        if value.a < 1.0:
            value = value.flatten(bg)
        index = nearest_ansi16(value)
    return ANSI16_PALETTE[int(index)]


def quantize_tokens(
    tokens: Mapping[str, Color | str],
    tier: "ColorTier | str" = ColorTier.TRUECOLOR,
    *,
    background: Color | str | None = None,
    flatten: bool = True,
    x256: Mapping[str, Any] | None = None,
    ansi16: Mapping[str, Any] | None = None,
    monochrome: bool = False,
) -> dict[str, Color]:
    """Quantise a token mapping for ``tier`` using optional curated fallbacks."""
    resolved = ColorTier.MONO if monochrome else ColorTier.parse(tier)
    parsed = {str(name): Color.parse(value) for name, value in tokens.items()}
    bg = Color.parse(background) if background is not None else parsed.get(
        "bg.canvas", Color(0, 0, 0, 1.0)
    )
    result: dict[str, Color] = {}
    for name, color in parsed.items():
        x_index = None
        a_index = None
        if x256 is not None and name in x256:
            x_index = int(x256[name])
        if ansi16 is not None and name in ansi16:
            a_index = int(ansi16[name])
        result[name] = quantize_color(
            color,
            resolved,
            background=bg,
            flatten=flatten or resolved is not ColorTier.TRUECOLOR,
            x256=x_index,
            ansi16=a_index,
            monochrome=monochrome,
        )
    return result


def quantize_theme(theme: Any, tier: "ColorTier | str" = ColorTier.TRUECOLOR, *, flatten: bool = True) -> Any:
    """Return a copy of ``theme`` with tokens quantised for ``tier``."""
    from .theme import Theme

    resolved = ColorTier.MONO if getattr(theme, "monochrome", False) else ColorTier.parse(tier)
    tokens = quantize_tokens(
        theme.tokens,
        resolved,
        background=theme.tokens.get("bg.canvas"),
        flatten=flatten,
        x256=getattr(theme, "x256", None),
        ansi16=getattr(theme, "ansi16", None),
        monochrome=resolved is ColorTier.MONO,
    )
    extra = dict(getattr(theme, "extra", {}) or {})
    return Theme(
        name=theme.name,
        mode=theme.mode,
        tokens=tokens,
        label=theme.label,
        description=theme.description,
        aliases=tuple(theme.aliases),
        base=theme.base,
        source=theme.source,
        x256=dict(theme.x256),
        ansi16=dict(theme.ansi16),
        glyphs=theme.glyphs.merged(),
        durations_ms=dict(theme.durations_ms),
        gradients=dict(theme.gradients),
        monochrome=theme.monochrome,
        extra=extra,
    )


# ---------------------------------------------------------------------------
# ANSI SGR
# ---------------------------------------------------------------------------

ANSI_ATTR_CODES: dict[str, int] = {
    "bold": 1,
    "dim": 2,
    "italic": 3,
    "underline": 4,
    "blink": 5,
    "reverse": 7,
    "hidden": 8,
    "strike": 9,
}

_ANSI16_FG_OFFSETS: tuple[int, ...] = (30, 31, 32, 33, 34, 35, 36, 37)


def _resolve_fg_index(
    color: "Color | str",
    tier: ColorTier,
    background: Color | None,
    x256: int | None,
    ansi16: int | None,
) -> int:
    value = Color.parse(color)
    if tier is ColorTier.ANSI256:
        if x256 is not None and 0 <= int(x256) <= 255:
            return int(x256)
        return nearest_ansi256(value, background=background)
    if ansi16 is not None:
        index = int(ansi16)
        if 0 <= index <= 15:
            return index
    return nearest_ansi16(value, background=background)


def format_terminal_color(
    color: "Color | str",
    tier: "ColorTier | str" = ColorTier.TRUECOLOR,
    *,
    background: "Color | str | None" = None,
    x256: int | None = None,
    ansi16: int | None = None,
) -> str:
    """Format a foreground SGR sequence for ``color`` (no reset)."""
    resolved = ColorTier.parse(tier)
    value = Color.parse(color)
    if resolved is ColorTier.MONO:
        return ""
    bg = Color.parse(background) if background is not None else None
    if resolved is ColorTier.TRUECOLOR:
        if value.a < 1.0:
            value = value.flatten(bg if bg is not None else Color(0, 0, 0, 1.0))
        return f"\x1b[38;2;{value.r};{value.g};{value.b}m"
    if resolved is ColorTier.ANSI256:
        index = _resolve_fg_index(value, resolved, bg, x256, ansi16)
        return f"\x1b[38;5;{index}m"
    index = _resolve_fg_index(value, resolved, bg, x256, ansi16)
    if index < 8:
        return f"\x1b[{_ANSI16_FG_OFFSETS[index]}m"
    return f"\x1b[{90 + (index - 8)}m"


def format_background_color(
    color: "Color | str",
    tier: "ColorTier | str" = ColorTier.TRUECOLOR,
    *,
    background: "Color | str | None" = None,
    x256: int | None = None,
    ansi16: int | None = None,
) -> str:
    """Format a background SGR sequence for ``color`` (no reset)."""
    resolved = ColorTier.parse(tier)
    value = Color.parse(color)
    if resolved is ColorTier.MONO:
        return ""
    bg = Color.parse(background) if background is not None else None
    if resolved is ColorTier.TRUECOLOR:
        if value.a < 1.0:
            value = value.flatten(bg if bg is not None else Color(0, 0, 0, 1.0))
        return f"\x1b[48;2;{value.r};{value.g};{value.b}m"
    if resolved is ColorTier.ANSI256:
        index = _resolve_fg_index(value, resolved, bg, x256, ansi16)
        return f"\x1b[48;5;{index}m"
    index = _resolve_fg_index(value, resolved, bg, x256, ansi16)
    if index < 8:
        return f"\x1b[{40 + index}m"
    return f"\x1b[{100 + (index - 8)}m"


def _attr_codes(attrs: Iterable[str] | None) -> list[str]:
    codes: list[str] = []
    for attr in attrs or ():
        text = str(attr).strip().lower().replace("_", "-")
        if text in ("strong",):
            text = "bold"
        if text in ("reverse-video", "inverse"):
            text = "reverse"
        if text == "none" or not text:
            continue
        if text in ANSI_ATTR_CODES:
            codes.append(str(ANSI_ATTR_CODES[text]))
    return codes


def style_sequence(
    tier: "ColorTier | str" = ColorTier.TRUECOLOR,
    *,
    fg: "Color | str | None" = None,
    bg: "Color | str | None" = None,
    attrs: Iterable[str] | None = None,
    background: "Color | str | None" = None,
    x256: int | None = None,
    ansi16: int | None = None,
    bg_x256: int | None = None,
    bg_ansi16: int | None = None,
) -> str:
    """Build a combined SGR sequence; mono emits only attribute codes."""
    resolved = ColorTier.parse(tier)
    parts: list[str] = []
    if resolved is ColorTier.MONO:
        codes = _attr_codes(attrs)
        # In mono every styled token gets at least reverse/bold; callers that
        # only pass colours still get a visible reverse marker for emphasis.
        if not codes and (fg is not None or bg is not None):
            codes = ["7"]
        return f"\x1b[{';'.join(codes)}m" if codes else ""
    parts.extend(_attr_codes(attrs))
    bg_context = Color.parse(background) if background is not None else None
    if fg is not None:
        value = Color.parse(fg)
        if resolved is ColorTier.TRUECOLOR:
            if value.a < 1.0:
                value = value.flatten(bg_context if bg_context is not None else Color(0, 0, 0, 1.0))
            parts.append(f"38;2;{value.r};{value.g};{value.b}")
        elif resolved is ColorTier.ANSI256:
            parts.append(f"38;5;{_resolve_fg_index(value, resolved, bg_context, x256, ansi16)}")
        else:
            index = _resolve_fg_index(value, resolved, bg_context, x256, ansi16)
            parts.append(str(30 + index if index < 8 else 90 + (index - 8)))
    if bg is not None:
        value = Color.parse(bg)
        if resolved is ColorTier.TRUECOLOR:
            if value.a < 1.0:
                value = value.flatten(bg_context if bg_context is not None else Color(0, 0, 0, 1.0))
            parts.append(f"48;2;{value.r};{value.g};{value.b}")
        elif resolved is ColorTier.ANSI256:
            parts.append(f"48;5;{_resolve_fg_index(value, resolved, bg_context, bg_x256, bg_ansi16)}")
        else:
            index = _resolve_fg_index(value, resolved, bg_context, bg_x256, bg_ansi16)
            parts.append(str(40 + index if index < 8 else 100 + (index - 8)))
    return f"\x1b[{';'.join(parts)}m" if parts else ""


def paint(
    text: str,
    fg: "Color | str | None" = None,
    bg: "Color | str | None" = None,
    tier: "ColorTier | str" = ColorTier.TRUECOLOR,
    *,
    attrs: Iterable[str] | None = None,
    background: "Color | str | None" = None,
    x256: int | None = None,
    ansi16: int | None = None,
) -> str:
    """Wrap ``text`` in SGR styling and reset; returns plain text if unstyled."""
    sequence = style_sequence(
        tier,
        fg=fg,
        bg=bg,
        attrs=attrs,
        background=background,
        x256=x256,
        ansi16=ansi16,
    )
    if not sequence:
        return text
    return f"{sequence}{text}\x1b[0m"


def ansi_name_for_index(index: int) -> str:
    """Return the ANSI-16 colour name for a palette index (``default`` for -1)."""
    if index < 0:
        return "default"
    names = (
        "black",
        "red",
        "green",
        "yellow",
        "blue",
        "magenta",
        "cyan",
        "white",
        "bright_black",
        "bright_red",
        "bright_green",
        "bright_yellow",
        "bright_blue",
        "bright_magenta",
        "bright_cyan",
        "bright_white",
    )
    if index >= len(names):
        raise ValueError(f"ANSI-16 index out of range: {index}")
    return names[index]


# Re-exported convenience for callers parsing fallback metadata.
def parse_ansi16(value: int | str) -> int:
    return ansi16_index(value)
