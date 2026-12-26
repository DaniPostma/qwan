"""Colour parsing and interpolation for hex, xterm-256, and ANSI colours.

The motion layer only needs colour values to mix between endpoints.  This
module keeps that logic independent of Rich/Textual: colours are parsed to a
small RGB+alpha value object, mixed in sRGB space, and formatted back to hex,
xterm-256, or ANSI forms on demand.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Final, Union

__all__ = [
    "Color",
    "ColorLike",
    "ANSI_COLOR_NAMES",
    "XTERM_PALETTE",
    "parse_color",
    "mix_colors",
    "interpolate_color",
    "blend_hex",
    "format_color",
]

_HEX_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"
)
_HEX_NO_HASH_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"
)

ANSI_COLOR_NAMES: Final[tuple[str, ...]] = (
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

_ANSI_NAME_ALIASES: Final[dict[str, str]] = {
    "grey": "bright_black",
    "gray": "bright_black",
    "bright_grey": "bright_black",
    "bright_gray": "bright_black",
    "light_black": "bright_black",
    "light_red": "bright_red",
    "light_green": "bright_green",
    "light_yellow": "bright_yellow",
    "light_blue": "bright_blue",
    "light_magenta": "bright_magenta",
    "light_cyan": "bright_cyan",
    "light_white": "bright_white",
    "purple": "magenta",
    "aqua": "cyan",
}

_ANSI_BASE_RGB: Final[tuple[tuple[int, int, int], ...]] = (
    (0, 0, 0),          # 0 black
    (128, 0, 0),        # 1 red
    (0, 128, 0),        # 2 green
    (128, 128, 0),      # 3 yellow
    (0, 0, 128),        # 4 blue
    (128, 0, 128),      # 5 magenta
    (0, 128, 128),      # 6 cyan
    (192, 192, 192),    # 7 white
    (128, 128, 128),    # 8 bright black
    (255, 0, 0),        # 9 bright red
    (0, 255, 0),        # 10 bright green
    (255, 255, 0),      # 11 bright yellow
    (0, 0, 255),        # 12 bright blue
    (255, 0, 255),      # 13 bright magenta
    (0, 255, 255),      # 14 bright cyan
    (255, 255, 255),    # 15 bright white
)

_ANSI_NAME_TO_INDEX: Final[dict[str, int]] = {
    name: index for index, name in enumerate(ANSI_COLOR_NAMES)
}


def _build_xterm_palette() -> tuple["Color", ...]:
    rgb: list[tuple[int, int, int]] = list(_ANSI_BASE_RGB)
    cube_levels = (0, 95, 135, 175, 215, 255)
    for red in cube_levels:
        for green in cube_levels:
            for blue in cube_levels:
                rgb.append((red, green, blue))
    for index in range(24):
        value = 8 + index * 10
        rgb.append((value, value, value))
    return tuple(Color(red, green, blue) for red, green, blue in rgb)


@dataclass(frozen=True)
class Color:
    """An sRGB colour with an alpha component in ``[0, 1]``."""

    r: int
    g: int
    b: int
    a: float = 1.0

    def __post_init__(self) -> None:
        for name, value in (("r", self.r), ("g", self.g), ("b", self.b)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"colour channel {name!r} must be an int in [0, 255]")
            if value < 0 or value > 255:
                raise ValueError(f"colour channel {name!r} must be in [0, 255]")
        alpha = float(self.a)
        if not math.isfinite(alpha) or alpha < 0.0 or alpha > 1.0:
            raise ValueError("alpha must be a finite number in [0, 1]")
        object.__setattr__(self, "a", alpha)

    # -- constructors -----------------------------------------------------

    @classmethod
    def from_hex(cls, value: str) -> "Color":
        """Parse ``#rgb``, ``#rgba``, ``#rrggbb``, or ``#rrggbbaa``."""

        if not isinstance(value, str):
            raise TypeError("hex colour must be a string")
        text = value.strip()
        if text.startswith("#"):
            text = text[1:]
        if not _HEX_RE.fullmatch(text):
            raise ValueError(
                f"invalid hex colour {value!r}; expected #rgb, #rgba, #rrggbb, or #rrggbbaa"
            )
        if len(text) in (3, 4):
            red = int(text[0] * 2, 16)
            green = int(text[1] * 2, 16)
            blue = int(text[2] * 2, 16)
            alpha = int(text[3] * 2, 16) / 255.0 if len(text) == 4 else 1.0
            return cls(red, green, blue, alpha)
        red = int(text[0:2], 16)
        green = int(text[2:4], 16)
        blue = int(text[4:6], 16)
        alpha = int(text[6:8], 16) / 255.0 if len(text) == 8 else 1.0
        return cls(red, green, blue, alpha)

    @classmethod
    def from_256(cls, index: int) -> "Color":
        """Return the xterm-256 palette colour for ``index`` (0..255)."""

        if isinstance(index, bool) or not isinstance(index, int):
            raise TypeError("xterm-256 colour index must be an int")
        if index < 0 or index > 255:
            raise ValueError("xterm-256 colour index must be in [0, 255]")
        return XTERM_PALETTE[index]

    @classmethod
    def from_ansi(cls, code: Union[int, str]) -> "Color":
        """Parse an ANSI SGR foreground code or sequence.

        Accepts the basic foreground codes (30..37, 90..97), indexed
        ``38;5;n``, truecolour ``38;2;r;g;b``, and full SGR escape sequences
        such as ``"\\x1b[31m"``.  Use :meth:`from_256` for a bare palette
        index.
        """

        if isinstance(code, bool):
            raise TypeError("ANSI code must be an int or str")
        if isinstance(code, int):
            if 30 <= code <= 37:
                return cls.from_256(code - 30)
            if 90 <= code <= 97:
                return cls.from_256(8 + (code - 90))
            raise ValueError(f"unsupported ANSI foreground code {code}")

        if not isinstance(code, str):
            raise TypeError("ANSI code must be an int or str")

        text = code.strip().lower()
        if text.startswith("\x1b["):
            text = text[2:]
        elif text.startswith("["):
            text = text[1:]
        if text.endswith("m"):
            text = text[:-1]
        parts = [part for part in re.split(r"[;,\s]+", text) if part]
        if not parts:
            raise ValueError(f"invalid ANSI colour sequence {code!r}")
        try:
            numbers = [int(part) for part in parts]
        except ValueError as exc:
            raise ValueError(f"invalid ANSI colour sequence {code!r}") from exc

        if len(numbers) == 1 and (30 <= numbers[0] <= 37 or 90 <= numbers[0] <= 97):
            return cls.from_ansi(numbers[0])
        if len(numbers) >= 3 and numbers[0] == 38 and numbers[1] == 5:
            return cls.from_256(numbers[2])
        if len(numbers) >= 5 and numbers[0] == 38 and numbers[1] == 2:
            red, green, blue = numbers[2], numbers[3], numbers[4]
            return cls(red, green, blue)
        raise ValueError(f"unsupported ANSI colour sequence {code!r}")

    @classmethod
    def from_name(cls, name: str) -> "Color":
        """Parse an ANSI colour name such as ``red`` or ``bright_blue``."""

        if not isinstance(name, str):
            raise TypeError("colour name must be a string")
        key = name.strip().lower().replace("-", "_").replace(" ", "_")
        key = _ANSI_NAME_ALIASES.get(key, key)
        try:
            index = _ANSI_NAME_TO_INDEX[key]
        except KeyError as exc:
            raise ValueError(f"unknown ANSI colour name {name!r}") from exc
        return cls.from_256(index)

    # -- properties -------------------------------------------------------

    @property
    def rgb(self) -> tuple[int, int, int]:
        return (self.r, self.g, self.b)

    @property
    def rgba(self) -> tuple[int, int, int, float]:
        return (self.r, self.g, self.b, self.a)

    @property
    def is_opaque(self) -> bool:
        return self.a >= 1.0 - 1e-9

    @property
    def hex(self) -> str:
        return self.to_hex()

    # -- conversions ------------------------------------------------------

    def to_hex(self, include_alpha: bool | None = None) -> str:
        """Format as hex.

        ``include_alpha=None`` includes the alpha byte only when the colour is
        not fully opaque.  ``True`` always emits 8 digits; ``False`` always
        emits 6.
        """

        if include_alpha is None:
            include_alpha = not self.is_opaque
        base = f"#{self.r:02x}{self.g:02x}{self.b:02x}"
        if include_alpha:
            alpha_byte = max(0, min(255, int(round(self.a * 255.0))))
            return f"{base}{alpha_byte:02x}"
        return base

    def to_256(self) -> int:
        """Return the nearest xterm-256 palette index."""

        return _nearest_xterm_index(self.r, self.g, self.b)

    def to_ansi_index(self) -> int:
        """Return the nearest basic ANSI palette index (0..15)."""

        return _nearest_ansi_index(self.r, self.g, self.b)

    def to_ansi_name(self) -> str:
        """Return the nearest named ANSI colour (e.g. ``bright_red``)."""

        return ANSI_COLOR_NAMES[self.to_ansi_index()]

    def to_ansi_code(self) -> int:
        """Return the nearest basic ANSI SGR foreground code (30..37, 90..97)."""

        index = self.to_ansi_index()
        if index < 8:
            return 30 + index
        return 90 + (index - 8)

    def with_alpha(self, alpha: float) -> "Color":
        return Color(self.r, self.g, self.b, alpha)

    def mix(self, other: "ColorLike", t: float) -> "Color":
        """Mix from this colour toward ``other`` by ``t`` (clamped output)."""

        return mix_colors(self, other, t)

    def __str__(self) -> str:
        return self.to_hex()


ColorLike = Union[Color, str, int, tuple[float, ...], list[float]]

XTERM_PALETTE: Final[tuple[Color, ...]] = _build_xterm_palette()

if len(XTERM_PALETTE) != 256:  # pragma: no cover - guarded at import for safety
    raise RuntimeError("xterm palette construction produced an unexpected size")


def _distance_sq(
    red: int,
    green: int,
    blue: int,
    other_red: int,
    other_green: int,
    other_blue: int,
) -> int:
    return (
        (red - other_red) * (red - other_red)
        + (green - other_green) * (green - other_green)
        + (blue - other_blue) * (blue - other_blue)
    )


@lru_cache(maxsize=4096)
def _nearest_xterm_index(red: int, green: int, blue: int) -> int:
    # Exact matches prefer the stable 6x6x6 cube / greyscale range (16..255)
    # over the terminal-theme-dependent base colours (0..15).  This also keeps
    # round-trips such as from_256(196).to_256() == 196 predictable.
    for index in range(16, 256):
        colour = XTERM_PALETTE[index]
        if red == colour.r and green == colour.g and blue == colour.b:
            return index
    best_index = 0
    best_distance = 1 << 30
    for index, colour in enumerate(XTERM_PALETTE):
        distance = _distance_sq(red, green, blue, colour.r, colour.g, colour.b)
        if distance < best_distance:
            best_distance = distance
            best_index = index
            if distance == 0:
                break
    return best_index


@lru_cache(maxsize=4096)
def _nearest_ansi_index(red: int, green: int, blue: int) -> int:
    best_index = 0
    best_distance = 1 << 30
    for index, (other_red, other_green, other_blue) in enumerate(_ANSI_BASE_RGB):
        distance = _distance_sq(red, green, blue, other_red, other_green, other_blue)
        if distance < best_distance:
            best_distance = distance
            best_index = index
            if distance == 0:
                break
    return best_index


def _parse_rgb_function(value: str, *, has_alpha: bool) -> Color:
    prefix = "rgba(" if has_alpha else "rgb("
    if not value.startswith(prefix) or not value.endswith(")"):
        raise ValueError(f"invalid {prefix[:-1]} colour {value!r}")
    inner = value[len(prefix):-1]
    parts = [part.strip() for part in inner.split(",")]
    expected = 4 if has_alpha else 3
    if len(parts) != expected:
        raise ValueError(f"invalid {prefix[:-1]} colour {value!r}")
    try:
        channels = [float(part) for part in parts[:3]]
    except ValueError as exc:
        raise ValueError(f"invalid {prefix[:-1]} colour {value!r}") from exc
    for channel in channels:
        if not math.isfinite(channel) or channel < 0.0 or channel > 255.0:
            raise ValueError(f"RGB channels must be in [0, 255] in {value!r}")
    alpha = 1.0
    if has_alpha:
        try:
            alpha = float(parts[3])
        except ValueError as exc:
            raise ValueError(f"invalid alpha in {value!r}") from exc
        if not math.isfinite(alpha) or alpha < 0.0 or alpha > 1.0:
            raise ValueError(f"alpha must be in [0, 1] in {value!r}")
    return Color(
        int(round(channels[0])),
        int(round(channels[1])),
        int(round(channels[2])),
        alpha,
    )


def parse_color(value: ColorLike) -> Color:
    """Parse any supported colour representation into :class:`Color`.

    Supported inputs:

    - :class:`Color`
    - hex strings ``#rgb``, ``#rgba``, ``#rrggbb``, ``#rrggbbaa`` (the ``#``
      is optional for hex strings containing a hex letter, or of length 6/8)
    - xterm-256 palette index as an int ``0..255``, a decimal string
      ``"196"``, ``"color(196)"``, ``"ansi256(196)"``, or ``"256:196"``
    - ANSI SGR codes/sequences via ``"ansi(31)"``, ``"ansi:31"``,
      ``"ansi(38;5;196)"``, or ``"sgr:31"``
    - ANSI colour names such as ``"red"``, ``"bright_blue"``, ``"grey"``
    - CSS-like ``rgb(r, g, b)`` / ``rgba(r, g, b, a)`` strings
    - ``(r, g, b)`` or ``(r, g, b, a)`` tuples/lists, channels in 0..255 and
      alpha in 0..1
    """

    if isinstance(value, Color):
        return value
    if isinstance(value, bool):
        raise TypeError("bool is not a colour value")
    if isinstance(value, int):
        return Color.from_256(value)
    if isinstance(value, (tuple, list)):
        if len(value) not in (3, 4):
            raise ValueError("colour sequences must contain 3 RGB or 4 RGBA values")
        numbers: list[float] = []
        for item in value:
            if isinstance(item, bool):
                raise TypeError("colour sequence values must be numbers")
            try:
                numbers.append(float(item))
            except (TypeError, ValueError) as exc:
                raise TypeError("colour sequence values must be numbers") from exc
        for channel in numbers:
            if not math.isfinite(channel):
                raise ValueError("colour sequence values must be finite")
        if any(channel < 0.0 or channel > 255.0 for channel in numbers[:3]):
            raise ValueError("RGB channels must be in [0, 255]")
        alpha = numbers[3] if len(numbers) == 4 else 1.0
        if alpha < 0.0 or alpha > 1.0:
            raise ValueError("alpha must be in [0, 1]")
        return Color(
            int(round(numbers[0])),
            int(round(numbers[1])),
            int(round(numbers[2])),
            alpha,
        )
    if not isinstance(value, str):
        raise TypeError(f"unsupported colour value of type {type(value).__name__}")

    text = value.strip()
    if not text:
        raise ValueError("colour value must not be empty")
    lower = text.lower()

    if lower.startswith("#"):
        return Color.from_hex(lower)
    if lower.startswith("rgba("):
        return _parse_rgb_function(lower, has_alpha=True)
    if lower.startswith("rgb("):
        return _parse_rgb_function(lower, has_alpha=False)
    if lower.startswith("color(") and lower.endswith(")"):
        inner = lower[len("color("):-1].strip()
        if inner.isdigit():
            return Color.from_256(int(inner))
        raise ValueError(f"invalid color(...) value {value!r}")
    if lower.startswith("color256(") and lower.endswith(")"):
        inner = lower[len("color256("):-1].strip()
        if inner.isdigit():
            return Color.from_256(int(inner))
        raise ValueError(f"invalid color256(...) value {value!r}")
    if lower.startswith("ansi256(") and lower.endswith(")"):
        inner = lower[len("ansi256("):-1].strip()
        if inner.isdigit():
            return Color.from_256(int(inner))
        raise ValueError(f"invalid ansi256(...) value {value!r}")
    if lower.startswith("256:"):
        inner = lower[4:].strip()
        if inner.isdigit():
            return Color.from_256(int(inner))
        raise ValueError(f"invalid 256: colour value {value!r}")
    if lower.startswith("ansi(") and lower.endswith(")"):
        return Color.from_ansi(lower[len("ansi("):-1])
    if lower.startswith("ansi:"):
        return Color.from_ansi(lower[len("ansi:"):])
    if lower.startswith("sgr:"):
        return Color.from_ansi(lower[len("sgr:"):])
    if lower.startswith("\x1b[") or (lower.startswith("[") and lower.endswith("m")):
        return Color.from_ansi(lower)

    if lower.isdigit():
        number = int(lower)
        # A bare 1-3 digit number is an xterm-256 palette index.  Longer digit
        # strings (e.g. "000000") are accepted below as hex.
        if len(lower) <= 3 and 0 <= number <= 255:
            return Color.from_256(number)
    if _HEX_NO_HASH_RE.fullmatch(lower) and (
        len(lower) in (6, 8) or any(ch in "abcdef" for ch in lower)
    ):
        return Color.from_hex(lower)
    return Color.from_name(lower)


def _interpolation_factor(t: float) -> float:
    factor = float(t)
    if math.isnan(factor):
        return 0.0
    if math.isinf(factor):
        return 1.0 if factor > 0.0 else 0.0
    return factor


def _mix_channel(start: int, end: int, t: float) -> int:
    value = start + (end - start) * t
    if value <= 0.0:
        return 0
    if value >= 255.0:
        return 255
    return int(round(value))


def mix_colors(start: ColorLike, end: ColorLike, t: float) -> Color:
    """Interpolate two colours in sRGB space and return a :class:`Color`.

    The interpolation factor may overshoot (for spring/back easings); output
    channels and alpha are clamped to their valid ranges.
    """

    first = parse_color(start)
    second = parse_color(end)
    factor = _interpolation_factor(t)
    alpha = first.a + (second.a - first.a) * factor
    alpha = 0.0 if alpha <= 0.0 else 1.0 if alpha >= 1.0 else alpha
    return Color(
        _mix_channel(first.r, second.r, factor),
        _mix_channel(first.g, second.g, factor),
        _mix_channel(first.b, second.b, factor),
        alpha,
    )


def interpolate_color(start: ColorLike, end: ColorLike, t: float) -> Color:
    """Alias for :func:`mix_colors` with a name matching the tween API."""

    return mix_colors(start, end, t)


def blend_hex(
    start: ColorLike,
    end: ColorLike,
    t: float,
    *,
    include_alpha: bool | None = None,
) -> str:
    """Mix two colours and format the result as a hex string."""

    return mix_colors(start, end, t).to_hex(include_alpha=include_alpha)


def format_color(
    color: ColorLike,
    style: str = "hex",
    *,
    include_alpha: bool | None = None,
) -> str:
    """Format a colour for a target representation.

    Styles: ``hex``, ``256`` (decimal index), ``color256`` / ``color``
    (Rich-style ``color(n)``), ``ansi`` / ``ansi_name`` (nearest ANSI name),
    ``ansi_code`` (nearest SGR foreground number), and ``sgr_escape``.
    """

    parsed = parse_color(color)
    key = style.strip().lower().replace("-", "_")
    if key in ("hex", "#"):
        return parsed.to_hex(include_alpha=include_alpha)
    if key in ("256", "ansi256"):
        return str(parsed.to_256())
    if key in ("color256", "color"):
        return f"color({parsed.to_256()})"
    if key in ("ansi", "ansi_name", "name"):
        return parsed.to_ansi_name()
    if key in ("ansi_code", "sgr"):
        return str(parsed.to_ansi_code())
    if key == "sgr_escape":
        return f"\x1b[{parsed.to_ansi_code()}m"
    raise ValueError(f"unknown colour output style {style!r}")
