"""Spinner frame definitions and frame selection helpers.

Each spinner exposes frames for ``unicode``, ``ascii`` and ``nerd`` modes.
Nerd mode falls back to Unicode frames unless ``nerd_frames`` is provided.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class SpinnerSpec:
    name: str
    frames: Tuple[str, ...]
    ascii_frames: Tuple[str, ...]
    interval_ms: int = 90
    nerd_frames: Tuple[str, ...] = ()
    description: str = ""

    def frames_for(self, mode: str = "unicode") -> Tuple[str, ...]:
        if mode == "ascii":
            return self.ascii_frames
        if mode == "nerd" and self.nerd_frames:
            return self.nerd_frames
        return self.frames

    def frame_at(self, tick: int, mode: str = "unicode") -> str:
        frames = self.frames_for(mode)
        if not frames:
            return ""
        return frames[int(tick) % len(frames)]

    @property
    def frame_count(self) -> int:
        return len(self.frames)


SPINNERS: Dict[str, SpinnerSpec] = {
    "braille": SpinnerSpec(
        "braille",
        ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"),
        ("|", "/", "-", "\\"),
        interval_ms=80,
        description="Braille dots (default)",
    ),
    "dots": SpinnerSpec(
        "dots",
        ("⠋", "⠙", "⠚", "⠞", "⠖", "⠦", "⠴", "⠲", "⠳", "⠓"),
        (".", "o", "O", "o"),
        interval_ms=80,
        description="Braille dot cycle",
    ),
    "line": SpinnerSpec(
        "line",
        ("|", "/", "-", "\\"),
        ("|", "/", "-", "\\"),
        interval_ms=100,
        description="Classic ASCII line spinner",
    ),
    "arc": SpinnerSpec(
        "arc",
        ("◜", "◠", "◝", "◞", "◡", "◟"),
        ("(", "(", "-", ")", ")", "-"),
        interval_ms=100,
        description="Arc spinner",
    ),
    "circle": SpinnerSpec(
        "circle",
        ("◐", "◓", "◑", "◒"),
        ("o", "O", "o", "O"),
        interval_ms=120,
        description="Half-filled circle",
    ),
    "toggle": SpinnerSpec(
        "toggle",
        ("▐", "▌"),
        ("|", "!"),
        interval_ms=140,
        description="Toggle bar",
    ),
    "box": SpinnerSpec(
        "box",
        ("▖", "▘", "▝", "▗"),
        ("+", "+", "+", "+"),
        interval_ms=120,
        description="Corner box bounce",
    ),
    "bounce": SpinnerSpec(
        "bounce",
        ("⠁", "⠂", "⠄", "⠂"),
        (".", "o", "O", "o"),
        interval_ms=120,
        description="Bouncing dot",
    ),
    "grow": SpinnerSpec(
        "grow",
        ("▏", "▎", "▍", "▌", "▋", "▊", "▉", "█", "▉", "▊", "▋", "▌", "▍", "▎"),
        ("-", "=", "#", "="),
        interval_ms=80,
        description="Growing/shrinking bar",
    ),
    "pulse": SpinnerSpec(
        "pulse",
        ("·", "•", "●", "•"),
        (".", "o", "*", "o"),
        interval_ms=160,
        description="Pulsing dot",
    ),
    "arrow": SpinnerSpec(
        "arrow",
        ("←", "↖", "↑", "↗", "→", "↘", "↓", "↙"),
        ("<", "^", "^", ">", ">", "v", "v", "<"),
        interval_ms=100,
        description="Rotating arrow",
    ),
    "clock": SpinnerSpec(
        "clock",
        ("🕐", "🕑", "🕒", "🕓", "🕔", "🕕", "🕖", "🕗", "🕘", "🕙", "🕚", "🕛"),
        ("12", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11"),
        interval_ms=140,
        description="Clock face (wide emoji)",
    ),
    "moon": SpinnerSpec(
        "moon",
        ("🌑", "🌒", "🌓", "🌔", "🌕", "🌖", "🌗", "🌘"),
        (".", "o", "O", "O", "*", "O", "O", "o"),
        interval_ms=140,
        description="Moon phases",
    ),
    "weather": SpinnerSpec(
        "weather",
        ("☀", "☼", "☁", "☂", "☃", "☁"),
        ("*", "*", "~", "!", "+", "~"),
        interval_ms=160,
        description="Weather symbols",
    ),
    "grow_ascii": SpinnerSpec(
        "grow_ascii",
        ("▁", "▂", "▃", "▄", "▅", "▆", "▇", "█"),
        (".", ":", "-", "=", "+", "*", "#", "#"),
        interval_ms=100,
        description="Rising blocks",
    ),
    "pipe": SpinnerSpec(
        "pipe",
        ("┤", "┘", "┴", "└", "├", "┌", "┬", "┐"),
        ("|", "/", "-", "\\"),
        interval_ms=100,
        description="Rotating box-drawing corner",
    ),
}

SPINNER_NAMES: Tuple[str, ...] = tuple(SPINNERS.keys())
DEFAULT_SPINNER = "braille"


def get_spinner(name: str = DEFAULT_SPINNER) -> SpinnerSpec:
    """Return a spinner spec by name (aliases: dots_braille, ascii, bars)."""
    key = name.strip().lower()
    aliases = {
        "default": "braille",
        "dots_braille": "braille",
        "braille_dots": "braille",
        "ascii": "line",
        "bars": "grow",
        "clock_face": "clock",
        "moon_phase": "moon",
    }
    key = aliases.get(key, key)
    if key not in SPINNERS:
        raise KeyError(f"unknown spinner: {name!r} (available: {', '.join(SPINNER_NAMES)})")
    return SPINNERS[key]


def spinner_frames(name: str = DEFAULT_SPINNER, mode: str = "unicode") -> Tuple[str, ...]:
    """Return the frames of spinner ``name`` for the given glyph mode."""
    return get_spinner(name).frames_for(mode)


def spinner_frame(name: str = DEFAULT_SPINNER, tick: int = 0, mode: str = "unicode") -> str:
    """Return the frame for ``tick`` (wraps automatically)."""
    return get_spinner(name).frame_at(tick, mode)


def spinner_interval(name: str = DEFAULT_SPINNER) -> int:
    return get_spinner(name).interval_ms


def spinner_sequence(name: str = DEFAULT_SPINNER, mode: str = "unicode") -> str:
    return " ".join(spinner_frames(name, mode))


def spinner_names() -> Tuple[str, ...]:
    return SPINNER_NAMES


__all__ = [
    "DEFAULT_SPINNER",
    "SPINNER_NAMES",
    "SPINNERS",
    "SpinnerSpec",
    "get_spinner",
    "spinner_frame",
    "spinner_frames",
    "spinner_interval",
    "spinner_names",
    "spinner_sequence",
]
