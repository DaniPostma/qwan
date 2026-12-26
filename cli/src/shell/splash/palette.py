"""Colour palette, terminal colour-depth detection and gradient helpers.

The splash ships a self-contained brand palette so it renders correctly before
the design-system themes have loaded.  Callers may override any palette key
through :class:`SplashConfig.palette_overrides` or pass a resolved palette.
All colour math is pure standard library.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from .config import ColorDepth

RGB = tuple[int, int, int]

# Canonical ANSI 16 colours (xterm defaults) used for nearest-colour mapping.
ANSI16_PALETTE: tuple[tuple[str, RGB], ...] = (
    ("black", (0, 0, 0)),
    ("red", (205, 49, 49)),
    ("green", (13, 188, 121)),
    ("yellow", (229, 229, 16)),
    ("blue", (36, 114, 200)),
    ("magenta", (188, 63, 188)),
    ("cyan", (17, 168, 205)),
    ("white", (229, 229, 229)),
    ("bright_black", (102, 102, 102)),
    ("bright_red", (241, 76, 76)),
    ("bright_green", (35, 209, 139)),
    ("bright_yellow", (245, 245, 67)),
    ("bright_blue", (59, 142, 234)),
    ("bright_magenta", (214, 112, 214)),
    ("bright_cyan", (41, 184, 219)),
    ("bright_white", (255, 255, 255)),
)

ANSI16_NAMES: tuple[str, ...] = tuple(name for name, _ in ANSI16_PALETTE)
ANSI16_RGB: tuple[RGB, ...] = tuple(rgb for _, rgb in ANSI16_PALETTE)

DEFAULT_BRAND_STOPS: tuple[str, ...] = ("#22d3ee", "#60a5fa", "#818cf8", "#c084fc", "#f472b6")


def _clamp_byte(value: float) -> int:
    return 0 if value <= 0 else 255 if value >= 255 else int(round(value))


def parse_color(value: str | RGB | tuple[int, ...], fallback: RGB = (129, 140, 248)) -> RGB:
    """Parse ``#rgb``, ``#rrggbb``, ``r,g,b`` or an RGB tuple."""
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        try:
            return (_clamp_byte(float(value[0])), _clamp_byte(float(value[1])), _clamp_byte(float(value[2])))
        except (TypeError, ValueError):
            return fallback
    if not isinstance(value, str):
        return fallback
    text = value.strip()
    if not text:
        return fallback
    if text.startswith("#"):
        text = text[1:]
    if "," in text:
        parts = [p.strip() for p in text.split(",")]
        if len(parts) >= 3:
            try:
                return (_clamp_byte(float(parts[0])), _clamp_byte(float(parts[1])), _clamp_byte(float(parts[2])))
            except (TypeError, ValueError):
                return fallback
    if len(text) == 3 and all(c in "0123456789abcdefABCDEF" for c in text):
        return tuple(int(c * 2, 16) for c in text)  # type: ignore[return-value]
    if len(text) == 6 and all(c in "0123456789abcdefABCDEF" for c in text):
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    named = {name.replace("_", ""): rgb for name, rgb in ANSI16_PALETTE}
    lowered = text.lower().replace("_", "").replace("-", "")
    if lowered in named:
        return named[lowered]
    return fallback


def rgb_to_hex(rgb: RGB) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def rgb_to_ansi256(rgb: RGB) -> int:
    r, g, b = rgb
    # Grayscale ramp 232..255 plus 6x6x6 cube 16..231; pick nearest.
    if abs(r - g) < 8 and abs(g - b) < 8:
        avg = (r + g + b) // 3
        if avg < 8:
            return 16
        if avg > 248:
            return 231
        gray_index = round((avg - 8) / 10)
        return 232 + max(0, min(23, gray_index))
    ri = round(r / 255 * 5)
    gi = round(g / 255 * 5)
    bi = round(b / 255 * 5)
    cube = 16 + 36 * ri + 6 * gi + bi
    # Compare against gray candidate too.
    avg = (r + g + b) // 3
    gray_index = max(0, min(23, round((avg - 8) / 10)))
    gray = 232 + gray_index
    cube_rgb = _ansi256_rgb(cube)
    gray_rgb = _ansi256_rgb(gray)
    if _color_distance(rgb, cube_rgb) <= _color_distance(rgb, gray_rgb):
        return cube
    return gray


def _ansi256_rgb(index: int) -> RGB:
    if index >= 232:
        level = 8 + (index - 232) * 10
        return (level, level, level)
    if index >= 16:
        i = index - 16
        ri = i // 36
        gi = (i % 36) // 6
        bi = i % 6
        levels = (0, 95, 135, 175, 215, 255)
        return (levels[ri], levels[gi], levels[bi])
    return ANSI16_RGB[index] if 0 <= index < 16 else (0, 0, 0)


def _color_distance(a: RGB, b: RGB) -> int:
    # Weighted Euclidean distance works better than plain RGB for terminal use.
    dr = a[0] - b[0]
    dg = a[1] - b[1]
    db = a[2] - b[2]
    return 2 * dr * dr + 4 * dg * dg + 3 * db * db


def rgb_to_ansi16_index(rgb: RGB) -> int:
    best_index = 0
    best_distance = 1 << 60
    for index, candidate in enumerate(ANSI16_RGB):
        distance = _color_distance(rgb, candidate)
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def rgb_to_ansi16_name(rgb: RGB) -> str:
    return ANSI16_NAMES[rgb_to_ansi16_index(rgb)]


def palette_index_for_depth(rgb: RGB, depth: ColorDepth) -> int | None:
    if depth == ColorDepth.TRUECOLOR:
        return None
    if depth == ColorDepth.ANSI256:
        return rgb_to_ansi256(rgb)
    if depth == ColorDepth.ANSI16:
        return rgb_to_ansi16_index(rgb)
    return None


def detect_color_depth(
    requested: ColorDepth | str = ColorDepth.AUTO,
    *,
    env: Mapping[str, str] | None = None,
    stream: Any = None,
    force_tty: bool | None = None,
) -> ColorDepth:
    """Resolve the effective colour depth for a stream.

    Honors ``NO_COLOR``, ``FORCE_COLOR``, ``COLORTERM``, ``TERM`` and
    ``QWAN_COLOR_DEPTH``.  When ``AUTO`` and the stream is not a TTY (or
    ``TERM=dumb``) the result is :attr:`ColorDepth.MONO`.
    """
    env = os.environ if env is None else env
    if isinstance(requested, str):
        token = requested.strip().lower()
        mapping = {
            "auto": ColorDepth.AUTO,
            "truecolor": ColorDepth.TRUECOLOR,
            "true": ColorDepth.TRUECOLOR,
            "24bit": ColorDepth.TRUECOLOR,
            "256": ColorDepth.ANSI256,
            "ansi256": ColorDepth.ANSI256,
            "16": ColorDepth.ANSI16,
            "ansi16": ColorDepth.ANSI16,
            "ansi": ColorDepth.ANSI16,
            "basic": ColorDepth.ANSI16,
            "mono": ColorDepth.MONO,
            "none": ColorDepth.MONO,
            "off": ColorDepth.MONO,
        }
        requested = mapping.get(token, ColorDepth.AUTO)
    if requested != ColorDepth.AUTO:
        return requested
    env_override = env.get("QWAN_COLOR_DEPTH") or env.get("QWAN_SPLASH_COLOR")
    if env_override:
        lowered = env_override.strip().lower()
        mapping = {
            "truecolor": ColorDepth.TRUECOLOR,
            "true": ColorDepth.TRUECOLOR,
            "256": ColorDepth.ANSI256,
            "ansi256": ColorDepth.ANSI256,
            "16": ColorDepth.ANSI16,
            "ansi16": ColorDepth.ANSI16,
            "mono": ColorDepth.MONO,
            "none": ColorDepth.MONO,
            "off": ColorDepth.MONO,
        }
        if lowered in mapping:
            return mapping[lowered]
    if "NO_COLOR" in env and env.get("NO_COLOR", "") != "0":
        return ColorDepth.MONO
    if env.get("TERM", "").strip().lower() == "dumb":
        return ColorDepth.MONO
    if force_tty is None:
        try:
            force_tty = bool(stream.isatty()) if stream is not None else bool(sys.stdout.isatty())
        except Exception:
            force_tty = False
    force_color = env.get("FORCE_COLOR")
    if force_color is not None and force_color.strip().lower() not in ("0", "false", "no", "off", ""):
        force_tty = True
    if not force_tty:
        return ColorDepth.MONO
    colorterm = env.get("COLORTERM", "").lower()
    if colorterm in ("truecolor", "24bit") or env.get("QWAN_TRUECOLOR"):
        return ColorDepth.TRUECOLOR
    term = env.get("TERM", "").lower()
    if "256color" in term or "truecolor" in term or "kitty" in term or "direct" in term:
        # Windows Terminal / kitty / iTerm usually support truecolor; be
        # conservative for plain 256color.
        if "truecolor" in term or "kitty" in term or "direct" in term:
            return ColorDepth.TRUECOLOR
        return ColorDepth.ANSI256
    if env.get("WT_SESSION") or env.get("TERM_PROGRAM") in ("iTerm.app", "WezTerm", "vscode"):
        return ColorDepth.TRUECOLOR
    return ColorDepth.ANSI16


@dataclass(frozen=True)
class SplashPalette:
    """Semantic splash palette.  Hex strings are the source of truth."""

    accent: str = "#22d3ee"
    accent2: str = "#818cf8"
    accent3: str = "#f472b6"
    text: str = "#e5e7eb"
    muted: str = "#94a3b8"
    dim: str = "#64748b"
    success: str = "#34d399"
    warning: str = "#fbbf24"
    error: str = "#f87171"
    border: str = "#334155"
    chip_fg: str = "#0b1120"
    chip_bg: str = "#22d3ee"
    key_fg: str = "#0b1120"
    key_bg: str = "#c4b5fd"
    gradient: tuple[str, ...] = DEFAULT_BRAND_STOPS

    def rgb(self, name: str) -> RGB:
        value = getattr(self, name, self.text)
        if isinstance(value, (tuple, list)):
            return parse_color(value)
        return parse_color(value)

    def hex(self, name: str) -> str:
        value = getattr(self, name, self.text)
        return rgb_to_hex(parse_color(value)) if not isinstance(value, str) or not value.startswith("#") else value

    @property
    def gradient_rgb(self) -> tuple[RGB, ...]:
        stops = tuple(parse_color(stop) for stop in self.gradient)
        return stops if stops else tuple(parse_color(s) for s in DEFAULT_BRAND_STOPS)

    def override(self, overrides: Mapping[str, Any] | None) -> "SplashPalette":
        if not overrides:
            return self
        valid = {f for f in self.__dataclass_fields__}
        updates: dict[str, Any] = {}
        for key, value in overrides.items():
            if key not in valid or value is None:
                continue
            if key == "gradient":
                if isinstance(value, (list, tuple)) and value:
                    updates[key] = tuple(str(v) for v in value)
                elif isinstance(value, str):
                    updates[key] = tuple(part.strip() for part in value.split(",") if part.strip())
            else:
                if isinstance(value, (tuple, list)) and len(value) >= 3:
                    updates[key] = rgb_to_hex(parse_color(value))
                else:
                    updates[key] = str(value)
        return replace(self, **updates) if updates else self

    def rich_style(self, name: str, depth: ColorDepth) -> str:
        """Return a Rich style string for the named colour at ``depth``."""
        if depth == ColorDepth.MONO:
            return ""
        rgb = self.rgb(name)
        if depth == ColorDepth.TRUECOLOR:
            return rgb_to_hex(rgb)
        if depth == ColorDepth.ANSI256:
            return f"color({rgb_to_ansi256(rgb)})"
        return rgb_to_ansi16_name(rgb)


def resolve_palette(
    config: Any | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> SplashPalette:
    """Resolve the palette from defaults, config gradient and overrides."""
    palette = SplashPalette()
    if config is not None:
        gradient = getattr(config, "gradient_start", None), getattr(config, "gradient_mid", None), getattr(config, "gradient_end", None)
        stops: list[str] = []
        for stop in gradient:
            if isinstance(stop, str) and stop.strip():
                stops.append(stop.strip())
        if stops:
            palette = replace(palette, gradient=tuple(stops))
        config_overrides = getattr(config, "palette_overrides", None) or {}
        palette = palette.override(config_overrides)
    if overrides:
        palette = palette.override(overrides)
    return palette


def interpolate_rgb(a: RGB, b: RGB, t: float) -> RGB:
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    return (
        _clamp_byte(a[0] + (b[0] - a[0]) * t),
        _clamp_byte(a[1] + (b[1] - a[1]) * t),
        _clamp_byte(a[2] + (b[2] - a[2]) * t),
    )


def gradient_rgb_at(stops: tuple[RGB, ...] | list[RGB], t: float) -> RGB:
    if not stops:
        return (129, 140, 248)
    if len(stops) == 1:
        return stops[0]
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    scaled = t * (len(stops) - 1)
    index = int(scaled)
    if index >= len(stops) - 1:
        return stops[-1]
    local = scaled - index
    return interpolate_rgb(stops[index], stops[index + 1], local)


def gradient_rgb_sequence(stops: tuple[RGB, ...] | list[RGB], count: int) -> list[RGB]:
    if count <= 0:
        return []
    if count == 1:
        return [gradient_rgb_at(stops, 0.5)]
    return [gradient_rgb_at(stops, i / (count - 1)) for i in range(count)]


# ANSI SGR escape codes.
_ANSI_RESET = "\x1b[0m"


def ansi_fg(rgb: RGB, depth: ColorDepth) -> str:
    if depth == ColorDepth.MONO:
        return ""
    if depth == ColorDepth.TRUECOLOR:
        return f"\x1b[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m"
    if depth == ColorDepth.ANSI256:
        return f"\x1b[38;5;{rgb_to_ansi256(rgb)}m"
    # ANSI 16 foreground colours (30-37 / 90-97).
    index = rgb_to_ansi16_index(rgb)
    code = 30 + index if index < 8 else 90 + (index - 8)
    return f"\x1b[{code}m"


def ansi_bg(rgb: RGB, depth: ColorDepth) -> str:
    if depth == ColorDepth.MONO:
        return ""
    if depth == ColorDepth.TRUECOLOR:
        return f"\x1b[48;2;{rgb[0]};{rgb[1]};{rgb[2]}m"
    if depth == ColorDepth.ANSI256:
        return f"\x1b[48;5;{rgb_to_ansi256(rgb)}m"
    index = rgb_to_ansi16_index(rgb)
    code = 40 + index if index < 8 else 100 + (index - 8)
    return f"\x1b[{code}m"


def ansi_reset() -> str:
    return _ANSI_RESET
