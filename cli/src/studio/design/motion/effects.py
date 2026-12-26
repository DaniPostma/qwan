"""Loading effects: skeleton shimmer bands and multi-line skeleton blocks.

The shimmer is computed as per-cell intensity in ``[0, 1]`` so renderers can
map it onto glyph ramps, background colours, or dim/bold attributes.  Reduced
motion freezes the band into a uniform static intensity, which keeps loading
placeholders visible without animated movement.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from .reduced_motion import ReducedMotionConfig, resolve_reduced_motion

__all__ = [
    "SkeletonShimmer",
    "SkeletonBlock",
]

_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def _coerce_direction(direction: str) -> str:
    if not isinstance(direction, str):
        raise TypeError("direction must be a string")
    key = direction.strip().lower().replace("-", "_").replace(" ", "_")
    if key in ("ltr", "left_to_right", "right", "forward", "fwd"):
        return "ltr"
    if key in ("rtl", "right_to_left", "left", "reverse", "rev"):
        return "rtl"
    raise ValueError("direction must be 'ltr'/'rtl' (or 'right'/'left')")


class SkeletonShimmer:
    """A sweeping highlight band over a placeholder of ``width`` cells."""

    def __init__(
        self,
        width: int,
        *,
        height: int = 1,
        period: float = 1.2,
        band_width: float | None = None,
        direction: str = "ltr",
        minimum: float = 0.12,
        maximum: float = 0.9,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
        phase: float = 0.0,
        still_intensity: float | None = None,
    ) -> None:
        if isinstance(width, bool) or not isinstance(width, int):
            raise TypeError("width must be an int")
        if width < 1:
            raise ValueError("width must be at least 1")
        if isinstance(height, bool) or not isinstance(height, int):
            raise TypeError("height must be an int")
        if height < 1:
            raise ValueError("height must be at least 1")
        period_value = _finite(period, "period")
        if period_value <= 0.0:
            raise ValueError("period must be greater than 0")
        if band_width is None:
            band = max(1.0, width * 0.3)
        else:
            band = _finite(band_width, "band_width")
            if band <= 0.0:
                raise ValueError("band_width must be greater than 0")
        low = _finite(minimum, "minimum")
        high = _finite(maximum, "maximum")
        if not 0.0 <= low <= 1.0:
            raise ValueError("minimum must be in [0, 1]")
        if not 0.0 <= high <= 1.0:
            raise ValueError("maximum must be in [0, 1]")
        if low > high:
            raise ValueError("minimum must be less than or equal to maximum")
        if still_intensity is None:
            still = low + (high - low) * 0.35
        else:
            still = _finite(still_intensity, "still_intensity")
            if not 0.0 <= still <= 1.0:
                raise ValueError("still_intensity must be in [0, 1]")

        initial_phase = _finite(phase, "phase")
        self._width = width
        self._height = height
        self._period = period_value
        self._band = band
        self._direction = _coerce_direction(direction)
        self._minimum = low
        self._maximum = high
        self._still = still
        self._reduced = resolve_reduced_motion(reduced_motion, env=env)
        self._phase = (initial_phase % 1.0) if not self._reduced else 0.0

    # -- properties -------------------------------------------------------

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    @property
    def period(self) -> float:
        return self._period

    @property
    def band_width(self) -> float:
        return self._band

    @property
    def direction(self) -> str:
        return self._direction

    @property
    def minimum(self) -> float:
        return self._minimum

    @property
    def maximum(self) -> float:
        return self._maximum

    @property
    def reduced(self) -> bool:
        return self._reduced

    @property
    def phase(self) -> float:
        return self._phase

    @property
    def position(self) -> float:
        """Current band centre in column coordinates."""

        span = self._width + 2.0 * self._band
        if self._direction == "ltr":
            return -self._band + self._phase * span
        return self._width + self._band - self._phase * span

    # -- transport --------------------------------------------------------

    def reset(self) -> tuple[float, ...]:
        self._phase = 0.0
        return self.intensities()

    def seek(self, phase: float) -> tuple[float, ...]:
        value = _finite(phase, "phase")
        self._phase = 0.0 if self._reduced else (value % 1.0)
        return self.intensities()

    def advance(self, dt: float) -> tuple[float, ...]:
        delta = _finite(dt, "dt")
        if delta < 0.0:
            raise ValueError("dt must be greater than or equal to 0")
        if not self._reduced:
            self._phase = (self._phase + delta / self._period) % 1.0
        return self.intensities()

    def update(self, dt: float) -> tuple[float, ...]:
        return self.advance(dt)

    def __call__(self, dt: float) -> tuple[float, ...]:
        return self.advance(dt)

    # -- sampling ---------------------------------------------------------

    def intensity_at(self, column: int | float) -> float:
        position = _finite(column, "column")
        if self._reduced:
            return self._still
        distance = abs(position - self.position)
        if distance >= self._band:
            return self._minimum
        weight = 0.5 * (1.0 + math.cos(math.pi * distance / self._band))
        return self._minimum + (self._maximum - self._minimum) * weight

    def intensities(self) -> tuple[float, ...]:
        if self._reduced:
            return tuple(self._still for _ in range(self._width))
        return tuple(self.intensity_at(index) for index in range(self._width))

    def cells(self) -> tuple[float, ...]:
        return self.intensities()

    def rows(self) -> tuple[tuple[float, ...], ...]:
        row = self.intensities()
        return tuple(row for _ in range(self._height))

    def render(self, ramp: str = " ░▒▓█") -> tuple[str, ...]:
        """Map intensities to glyphs from ``ramp`` (one string per row)."""

        if not isinstance(ramp, str) or not ramp:
            raise ValueError("ramp must be a non-empty string")
        intensities = self.intensities()
        last = len(ramp) - 1
        line = "".join(
            ramp[max(0, min(last, int(round(value * last))))] for value in intensities
        )
        return tuple(line for _ in range(self._height))


class SkeletonBlock:
    """Multiple synchronized skeleton rows (one shimmer per line width)."""

    def __init__(
        self,
        rows: Sequence[int],
        *,
        period: float = 1.2,
        band_width: float | None = None,
        direction: str = "ltr",
        minimum: float = 0.12,
        maximum: float = 0.9,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
        phase: float = 0.0,
        still_intensity: float | None = None,
    ) -> None:
        if isinstance(rows, (str, bytes)):
            raise TypeError("rows must be a sequence of widths")
        widths = list(rows)
        if not widths:
            raise ValueError("rows must contain at least one width")
        self._shimmers: list[SkeletonShimmer] = [
            SkeletonShimmer(
                width,
                height=1,
                period=period,
                band_width=band_width,
                direction=direction,
                minimum=minimum,
                maximum=maximum,
                reduced_motion=reduced_motion,
                env=env,
                phase=phase,
                still_intensity=still_intensity,
            )
            for width in widths
        ]

    @property
    def rows(self) -> tuple[SkeletonShimmer, ...]:
        return tuple(self._shimmers)

    @property
    def line_count(self) -> int:
        return len(self._shimmers)

    @property
    def reduced(self) -> bool:
        return self._shimmers[0].reduced

    @property
    def phase(self) -> float:
        return self._shimmers[0].phase

    def advance(self, dt: float) -> tuple[tuple[float, ...], ...]:
        delta = _finite(dt, "dt")
        if delta < 0.0:
            raise ValueError("dt must be greater than or equal to 0")
        return tuple(shimmer.advance(delta) for shimmer in self._shimmers)

    def update(self, dt: float) -> tuple[tuple[float, ...], ...]:
        return self.advance(dt)

    def __call__(self, dt: float) -> tuple[tuple[float, ...], ...]:
        return self.advance(dt)

    def reset(self) -> tuple[tuple[float, ...], ...]:
        return tuple(shimmer.reset() for shimmer in self._shimmers)

    def seek(self, phase: float) -> tuple[tuple[float, ...], ...]:
        value = _finite(phase, "phase")
        return tuple(shimmer.seek(value) for shimmer in self._shimmers)

    def intensities(self) -> tuple[tuple[float, ...], ...]:
        return tuple(shimmer.intensities() for shimmer in self._shimmers)

    def render(self, ramp: str = " ░▒▓█") -> tuple[str, ...]:
        return tuple(shimmer.render(ramp)[0] for shimmer in self._shimmers)
