"""Motion constants mirrored from the QWAN Studio design tokens.

``studio/src/design/tokens.ts`` and ``studio/src/design/tokens.css`` are the
source of truth for durations and easing curves.  This module mirrors those
values for the Python TUI motion engine without importing the web studio.

All durations are available in both milliseconds (token spelling) and seconds
(animation-engine spelling).  Easing curves are expressed as CSS-compatible
cubic-bezier control points ``(x1, y1, x2, y2)``.
"""

from __future__ import annotations

import math
from typing import Final

__all__ = [
    "MOTION_DURATION_MS",
    "MOTION_DURATION_S",
    "MOTION_EASING_CSS",
    "MOTION_BEZIER",
    "DEFAULT_DURATION",
    "DEFAULT_EASING",
    "FRAME_RATE",
    "FRAME_INTERVAL",
    "FRAME_BUDGET_MS",
    "DEFAULT_MAX_DELTA",
    "duration_ms",
    "duration_seconds",
    "bezier_controls",
]

#: Studio duration tokens in milliseconds, matching ``motion.duration``.
MOTION_DURATION_MS: Final[dict[str, float]] = {
    "instant": 60.0,
    "fast": 120.0,
    "base": 180.0,
    "slow": 280.0,
    "slower": 450.0,
}

#: Same scale in seconds, ready for animation APIs.
MOTION_DURATION_S: Final[dict[str, float]] = {
    name: value / 1000.0 for name, value in MOTION_DURATION_MS.items()
}

#: CSS forms of the four studio easing tokens (kept for CSS parity/debugging).
MOTION_EASING_CSS: Final[dict[str, str]] = {
    "standard": "cubic-bezier(0.2, 0.7, 0.2, 1)",
    "out": "cubic-bezier(0.16, 1, 0.3, 1)",
    "in": "cubic-bezier(0.5, 0, 0.75, 0)",
    "spring": "cubic-bezier(0.34, 1.56, 0.64, 1)",
}

#: Control points for the four studio easing tokens.
MOTION_BEZIER: Final[dict[str, tuple[float, float, float, float]]] = {
    "standard": (0.2, 0.7, 0.2, 1.0),
    "out": (0.16, 1.0, 0.3, 1.0),
    "in": (0.5, 0.0, 0.75, 0.0),
    "spring": (0.34, 1.56, 0.64, 1.0),
}

DEFAULT_DURATION: Final[str] = "base"
DEFAULT_EASING: Final[str] = "standard"

#: 60 fps target used by the frame scheduler.
FRAME_RATE: Final[float] = 60.0
FRAME_INTERVAL: Final[float] = 1.0 / FRAME_RATE
FRAME_BUDGET_MS: Final[float] = 1000.0 / FRAME_RATE
#: Long stalls are clamped so physics/transitions do not jump.
DEFAULT_MAX_DELTA: Final[float] = 0.1

def _coerce_duration_token(name: str) -> float:
    key = name.strip().lower().replace("-", "_").replace(" ", "_")
    if key in MOTION_DURATION_S:
        return MOTION_DURATION_S[key]
    if key.endswith("_ms") and key[:-3] in MOTION_DURATION_MS:
        return MOTION_DURATION_S[key[:-3]]
    if key.endswith("_s") and key[:-2] in MOTION_DURATION_S:
        return MOTION_DURATION_S[key[:-2]]
    raise ValueError(
        f"unknown duration token {name!r}; available: "
        + ", ".join(sorted(MOTION_DURATION_S))
    )


def duration_seconds(
    value: float | int | str | None,
    default: str | float = DEFAULT_DURATION,
) -> float:
    """Resolve a duration token name or numeric value to seconds.

    Strings are looked up in :data:`MOTION_DURATION_S` (``"fast"``,
    ``"fast_ms"``, ``"fast_s"``).  Numeric values are treated as seconds and
    validated as finite and non-negative.  ``None`` resolves to ``default``.
    """

    resolved = default if value is None else value
    if isinstance(resolved, str):
        seconds = _coerce_duration_token(resolved)
    else:
        if isinstance(resolved, bool):
            raise TypeError("duration must be a token name or number of seconds")
        try:
            seconds = float(resolved)
        except (TypeError, ValueError) as exc:
            raise TypeError("duration must be a token name or number of seconds") from exc
        if not math.isfinite(seconds) or seconds < 0.0:
            raise ValueError("duration must be a finite number greater than or equal to 0")
    return seconds


def duration_ms(
    value: float | int | str | None,
    default: str | float = DEFAULT_DURATION,
) -> float:
    """Resolve a duration token name or numeric value to milliseconds."""

    return duration_seconds(value, default=default) * 1000.0


def bezier_controls(
    value: str | tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Resolve a named studio easing token to cubic-bezier control points."""

    if isinstance(value, str):
        key = value.strip().lower().replace("-", "_").replace(" ", "_")
        if key in MOTION_BEZIER:
            return MOTION_BEZIER[key]
        raise ValueError(
            f"unknown easing token {value!r}; available: "
            + ", ".join(sorted(MOTION_BEZIER))
        )
    if isinstance(value, (tuple, list)) and len(value) == 4:
        numbers: list[float] = []
        for item in value:
            if isinstance(item, bool):
                raise TypeError("bezier control points must be numbers")
            number = float(item)
            if not math.isfinite(number):
                raise ValueError("bezier control points must be finite")
            numbers.append(number)
        x1, y1, x2, y2 = numbers
        if not (0.0 <= x1 <= 1.0 and 0.0 <= x2 <= 1.0):
            raise ValueError("bezier x control points must be in [0, 1]")
        return (x1, y1, x2, y2)
    raise TypeError("bezier controls must be a token name or 4-number sequence")
