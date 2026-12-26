"""Colour parsing, mixing, and terminal formatting for motion.

Colours are represented as an sRGB :class:`Color` (0..255 channels + alpha).
The parser accepts hex strings, ``rgb()``/``rgba()``, ANSI names, xterm-256
indices, and SGR sequences.  Mixing happens in sRGB space and clamps channel
output, so overshooting easings never emit invalid colours.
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
    "is_color_like",
    "mix_colors",
    "interpolate_color",
    "blend_hex",
    "format_color",
]

_HEX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$"
)
_RGB_RE: Final[re.Pattern[str]] = re.compile(
    r"^rgba?\(\s*([^)]*)\)$", re.IGNORECASE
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
    (0, 0, 0),
    (128, 0, 0),
    (0, 128, 0),
    (128, 128, 0),
    (0, 0, 128),
    (128, 0, 128),
    (0, 128, 128),
    (192, 192, 192),
    (128, 128, 128),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (0, 0, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
)

_ANSI_NAME_TO_INDEX: Final[dict[str, int]] = {
    name: index for index, name in enumerate(ANSI_COLOR_NAMES)
}


def _build_xterm_palette() -> tuple["Color", ...]:
    rgb: list[tuple[int, int, int]] = list(_ANSI_BASE_RGB)
    levels = (0, 95, 135, 175, 215, 255)
    for red in levels:
        for green in levels:
            for blue in levels:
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

    @classmethod
    def from_hex(cls, value: str) -> "Color":
        """Parse ``#rgb``, ``#rgba``, ``#rrggbb``, or ``#rrggbbaa``."""

        if not isinstance(value, str):
            raise TypeError("hex colour must be a string")
        text = value.strip()
        if text.startswith("#"):
            text = text[1:]
        if not _HEX_RE.match(text):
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

    @classmethod
    def from_ansi(cls, code: Union[int, str]) -> "Color":
        """Parse an ANSI SGR foreground code or sequence."""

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
            return cls(numbers[2], numbers[3], numbers[4])
        raise ValueError(f"unsupported ANSI colour sequence {code!r}")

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

    def to_hex(self, include_alpha: bool | None = None) -> str:
        if include_alpha is None:
            include_alpha = not self.is_opaque
        base = f"#{self.r:02x}{self.g:02x}{self.b:02x}"
        if include_alpha:
            alpha_byte = max(0, min(255, int(round(self.a * 255.0))))
            return f"{base}{alpha_byte:02x}"
        return base

    def to_256(self) -> int:
        return _nearest_xterm_index(self.r, self.g, self.b)

    def to_ansi_index(self) -> int:
        return _nearest_ansi_index(self.r, self.g, self.b)

    def to_ansi_name(self) -> str:
        return ANSI_COLOR_NAMES[self.to_ansi_index()]

    def to_ansi_code(self) -> int:
        index = self.to_ansi_index()
        if index < 8:
            return 30 + index
        return 90 + (index - 8)

    def with_alpha(self, alpha: float) -> "Color":
        return Color(self.r, self.g, self.b, alpha)

    def mix(self, other: "ColorLike", t: float) -> "Color":
        return mix_colors(self, other, t)

    def __str__(self) -> str:
        return self.to_hex()


ColorLike = Union[Color, str, int, tuple[float, ...], list[float]]

XTERM_PALETTE: Final[tuple[Color, ...]] = _build_xterm_palette()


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


def _nearest_ansi_index(red: int, green: int, blue: int) -> int:
    best_index = 0
    best_distance = 1 << 30
    for index in range(16):
        colour = XTERM_PALETTE[index]
        distance = _distance_sq(red, green, blue, colour.r, colour.g, colour.b)
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def _channel(text: str, maximum: int = 255) -> int:
    item = text.strip()
    if item.endswith("%"):
        try:
            percentage = float(item[:-1])
        except ValueError as exc:
            raise ValueError(f"invalid colour channel {text!r}") from exc
        value = max(0.0, min(100.0, percentage)) / 100.0 * maximum
    else:
        try:
            value = float(item)
        except ValueError as exc:
            raise ValueError(f"invalid colour channel {text!r}") from exc
    if not math.isfinite(value):
        raise ValueError(f"invalid colour channel {text!r}")
    return max(0, min(maximum, int(round(value))))


def _parse_rgb_function(text: str) -> "Color":
    match = _RGB_RE.match(text)
    if not match:
        raise ValueError(f"invalid rgb colour {text!r}")
    body = match.group(1).strip()
    if "/" in body:
        channel_part, alpha_part = body.split("/", 1)
        channel_part = channel_part.replace(",", " ")
        parts = [part for part in channel_part.split() if part]
        if len(parts) != 3:
            raise ValueError(f"invalid rgb colour {text!r}")
        alpha_text = alpha_part.strip()
    else:
        parts = [part for part in re.split(r"[,\s]+", body) if part]
        alpha_text = ""
        if len(parts) == 4:
            alpha_text = parts.pop()
    if len(parts) != 3:
        raise ValueError(f"invalid rgb colour {text!r}")
    red = _channel(parts[0])
    green = _channel(parts[1])
    blue = _channel(parts[2])
    alpha = 1.0
    if alpha_text:
        alpha_item = alpha_text.strip()
        if alpha_item.endswith("%"):
            try:
                alpha = float(alpha_item[:-1]) / 100.0
            except ValueError as exc:
                raise ValueError(f"invalid alpha {alpha_item!r}") from exc
        else:
            try:
                alpha = float(alpha_item)
            except ValueError as exc:
                raise ValueError(f"invalid alpha {alpha_item!r}") from exc
        if not math.isfinite(alpha):
            raise ValueError("alpha must be finite")
        alpha = max(0.0, min(1.0, alpha))
    return Color(red, green, blue, alpha)


def parse_color(value: ColorLike) -> Color:
    """Parse a colour-like value into a :class:`Color`."""

    if isinstance(value, Color):
        return value
    if isinstance(value, bool):
        raise TypeError("colour cannot be a bool")
    if isinstance(value, int):
        return Color.from_256(value)
    if isinstance(value, (tuple, list)):
        if len(value) not in (3, 4):
            raise ValueError("colour sequence must contain 3 or 4 values")
        numbers: list[float] = []
        for item in value:
            if isinstance(item, bool):
                raise TypeError("colour channels must be numbers")
            try:
                number = float(item)
            except (TypeError, ValueError) as exc:
                raise TypeError("colour channels must be numbers") from exc
            if not math.isfinite(number):
                raise ValueError("colour channels must be finite")
            numbers.append(number)
        red = max(0, min(255, int(round(numbers[0]))))
        green = max(0, min(255, int(round(numbers[1]))))
        blue = max(0, min(255, int(round(numbers[2]))))
        alpha = numbers[3] if len(numbers) == 4 else 1.0
        if alpha > 1.0:
            alpha = alpha / 255.0
        return Color(red, green, blue, max(0.0, min(1.0, alpha)))
    if not isinstance(value, str):
        raise TypeError(f"unsupported colour value of type {type(value).__name__}")

    text = value.strip()
    if not text:
        raise ValueError("colour string must not be empty")
    lower = text.lower()
    if lower.startswith("#"):
        return Color.from_hex(text)
    if lower.startswith("rgb(") or lower.startswith("rgba("):
        return _parse_rgb_function(lower)
    if lower.startswith("color(") and lower.endswith(")"):
        return Color.from_256(_parse_palette_index(lower[6:-1]))
    if lower.startswith("color256(") and lower.endswith(")"):
        return Color.from_256(_parse_palette_index(lower[9:-1]))
    if lower.startswith("ansi256(") and lower.endswith(")"):
        return Color.from_256(_parse_palette_index(lower[8:-1]))
    if lower.startswith("ansi(") and lower.endswith(")"):
        inner = lower[5:-1].strip()
        if inner.isdigit():
            number = int(inner)
            if 0 <= number <= 255:
                return Color.from_256(number)
        return Color.from_ansi(inner)
    if lower.startswith("256:"):
        return Color.from_256(_parse_palette_index(lower[4:]))
    if lower.startswith("ansi:"):
        return _parse_ansi_token(lower[5:])
    if lower.startswith("sgr:"):
        return Color.from_ansi(lower[4:])
    if lower.startswith("\x1b[") or (lower.startswith("[") and lower.endswith("m")):
        return Color.from_ansi(lower)
    if lower.isdigit():
        number = int(lower)
        if 0 <= number <= 255:
            return Color.from_256(number)
        if 30 <= number <= 37 or 90 <= number <= 97:
            return Color.from_ansi(number)
        raise ValueError(f"colour index out of range: {value!r}")
    try:
        return Color.from_name(lower)
    except ValueError:
        pass
    if _HEX_RE.match(text) and len(text) in (6, 8):
        return Color.from_hex(text)
    raise ValueError(f"unrecognised colour value {value!r}")


def is_color_like(value: object) -> bool:
    """Return ``True`` when ``parse_color`` accepts ``value``."""

    try:
        parse_color(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return True


def _parse_palette_index(text: str) -> int:
    try:
        index = int(text.strip())
    except ValueError as exc:
        raise ValueError(f"invalid palette index {text!r}") from exc
    if index < 0 or index > 255:
        raise ValueError(f"palette index out of range: {index}")
    return index


def _parse_ansi_token(text: str) -> "Color":
    item = text.strip()
    if item.isdigit():
        number = int(item)
        if 0 <= number <= 255:
            return Color.from_256(number)
        return Color.from_ansi(number)
    return Color.from_name(item)


def mix_colors(start: ColorLike, end: ColorLike, t: float) -> Color:
    """Mix two colours in sRGB space; ``t`` is clamped to ``[0, 1]``."""

    first = parse_color(start)
    second = parse_color(end)
    factor = float(t)
    if math.isnan(factor):
        factor = 0.0
    factor = max(0.0, min(1.0, factor))
    red = int(round(first.r + (second.r - first.r) * factor))
    green = int(round(first.g + (second.g - first.g) * factor))
    blue = int(round(first.b + (second.b - first.b) * factor))
    alpha = first.a + (second.a - first.a) * factor
    return Color(
        max(0, min(255, red)),
        max(0, min(255, green)),
        max(0, min(255, blue)),
        max(0.0, min(1.0, alpha)),
    )


def interpolate_color(start: ColorLike, end: ColorLike, t: float) -> Color:
    """Alias for :func:`mix_colors`."""

    return mix_colors(start, end, t)


def blend_hex(start: str, end: str, t: float) -> str:
    """Mix two hex colours and return a hex string."""

    return mix_colors(start, end, t).to_hex()


_OUTPUT_ALIASES: Final[dict[str, str]] = {
    "colour": "color",
    "colour256": "color256",
    "#": "hex",
    "ansi_color": "ansi",
    "ansi_name": "ansi",
    "name": "ansi",
    "sgr": "ansi_code",
    "sgr_escape": "sgr_escape",
}


def format_color(
    color: ColorLike,
    style: str = "hex",
    *,
    include_alpha: bool | None = None,
) -> Color | str | int:
    """Format a colour for a renderer.

    Supported styles: ``color`` (returns :class:`Color`), ``hex``, ``hex6``,
    ``hex8``, ``256`` (int), ``color256`` (``color(n)``), ``ansi`` (nearest
    ANSI name), ``ansi_code`` (int SGR code), ``sgr_escape`` and ``rgb`` /
    ``rgba`` strings.
    """

    parsed = parse_color(color)
    key = style.strip().lower().replace("-", "_")
    key = _OUTPUT_ALIASES.get(key, key)
    if key == "color":
        return parsed
    if key == "hex":
        return parsed.to_hex(include_alpha=include_alpha)
    if key == "hex6":
        return parsed.to_hex(include_alpha=False)
    if key == "hex8":
        return parsed.to_hex(include_alpha=True)
    if key == "256":
        return parsed.to_256()
    if key == "color256":
        return f"color({parsed.to_256()})"
    if key == "ansi":
        return parsed.to_ansi_name()
    if key == "ansi_code":
        return parsed.to_ansi_code()
    if key == "sgr_escape":
        return f"\x1b[{parsed.to_ansi_code()}m"
    if key == "rgb":
        return f"rgb({parsed.r}, {parsed.g}, {parsed.b})"
    if key == "rgba":
        return f"rgba({parsed.r}, {parsed.g}, {parsed.b}, {round(parsed.a, 3)})"
    allowed = "color, hex, hex6, hex8, 256, color256, ansi, ansi_code, sgr_escape, rgb, rgba"
    raise ValueError(f"unknown colour style {style!r}; choose from: {allowed}")
