"""Motion policy, easing helpers, spinner and progress-bar glyphs.

Reduced-motion and static mode are first-class: the renderer resolves a
:class:`MotionSettings` once and uses it for banner reveal, spinner frames,
progress animation and frame pacing.  Standalone Rich output on a non-TTY is
always non-animated.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any, Mapping

from .config import MotionMode, SplashConfig, parse_bool, parse_motion

UNICODE_SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
ASCII_SPINNER = ("|", "/", "-", "\\")
UNICODE_BLOCKS = " ▏▎▍▌▋▊▉█"
ASCII_BLOCKS = " .:-=+*#%@"


@dataclass(frozen=True)
class MotionSettings:
    """Resolved motion policy for one splash run."""

    mode: MotionMode
    animated: bool
    frame_interval: float
    spinner_frames: tuple[str, ...]
    bar_fill: str
    bar_empty: str
    partial_blocks: str
    reveal_animation: bool
    reason: str
    ascii_only: bool = False

    @property
    def static(self) -> bool:
        return self.mode == MotionMode.STATIC

    @property
    def reduced(self) -> bool:
        return self.mode == MotionMode.REDUCED

    @property
    def paused(self) -> bool:
        return not self.animated


def resolve_motion(
    config: SplashConfig | None = None,
    *,
    env: Mapping[str, str] | None = None,
    is_tty: bool = True,
    force: str | MotionMode | None = None,
) -> MotionSettings:
    """Resolve effective motion behaviour from config/env/tty.

    Precedence: explicit ``force`` > config > env reduced-motion overrides >
    TTY check.  ``TERM=dumb`` or a non-TTY always forces static mode.
    """
    env = os.environ if env is None else env
    config = config or SplashConfig()
    configured = config.motion
    ascii_only = bool(config.ascii_only or parse_bool(env.get("QWAN_ASCII", ""), False))
    interval = 0.045
    reason = "configured"

    if force is not None:
        configured = parse_motion(force)
        reason = "forced"
    elif env.get("QWAN_SPLASH_MOTION") or env.get("QWAN_MOTION"):
        configured = parse_motion(env.get("QWAN_SPLASH_MOTION") or env.get("QWAN_MOTION"))
        reason = "env"
    else:
        for key in (
            "QWAN_REDUCED_MOTION",
            "QWAN_SPLASH_REDUCED_MOTION",
            "NO_MOTION",
            "PREFERS_REDUCED_MOTION",
        ):
            if parse_bool(env.get(key, ""), False):
                configured = MotionMode.REDUCED
                reason = key.lower()
                break
        if configured == MotionMode.AUTO and parse_bool(env.get("QWAN_SPLASH_STATIC", ""), False):
            configured = MotionMode.STATIC
            reason = "static-env"
        if configured == MotionMode.AUTO and parse_bool(env.get("CI", ""), False) and not parse_bool(
            env.get("QWAN_SPLASH_FORCE_ANIMATION", ""), False
        ):
            # CI logs should not contain spinner escape noise.
            configured = MotionMode.STATIC
            reason = "ci"

    if env.get("TERM", "").strip().lower() == "dumb":
        configured = MotionMode.STATIC
        reason = "term-dumb"
    if not is_tty:
        configured = MotionMode.STATIC
        reason = "non-tty"
    if configured == MotionMode.AUTO:
        configured = MotionMode.ANIMATED
        reason = "auto-tty" if reason == "configured" else reason

    if configured == MotionMode.STATIC:
        mode = MotionMode.STATIC
        animated = False
    elif configured == MotionMode.REDUCED:
        mode = MotionMode.REDUCED
        animated = False
    else:
        mode = MotionMode.ANIMATED
        animated = True

    if ascii_only:
        spinner = ASCII_SPINNER
        bar_fill, bar_empty = "#", "-"
        partial_blocks = ASCII_BLOCKS
    else:
        spinner = UNICODE_SPINNER
        bar_fill, bar_empty = "█", "░"
        partial_blocks = UNICODE_BLOCKS

    if not animated:
        interval = 0.12
    return MotionSettings(
        mode=mode,
        animated=animated,
        frame_interval=interval,
        spinner_frames=spinner,
        bar_fill=bar_fill,
        bar_empty=bar_empty,
        partial_blocks=partial_blocks,
        reveal_animation=animated,
        reason=reason,
        ascii_only=ascii_only,
    )


# ------------------------------------------------------------------ easing
def clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


def ease_out_cubic(t: float) -> float:
    t = clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_cubic(t: float) -> float:
    t = clamp01(t)
    return t * t * t


def ease_in_out_cubic(t: float) -> float:
    t = clamp01(t)
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0


def ease_out_quad(t: float) -> float:
    t = clamp01(t)
    return 1.0 - (1.0 - t) * (1.0 - t)


def pulse(elapsed: float, period: float = 1.6) -> float:
    """Smooth 0..1..0 breathing curve, useful for subtle accents."""
    if period <= 0:
        return 1.0
    import math

    phase = (elapsed % period) / period
    return 0.5 - 0.5 * math.cos(phase * 2.0 * math.pi)


def spinner_glyph(frame: int, motion: MotionSettings) -> str:
    frames = motion.spinner_frames or ("*",)
    return frames[frame % len(frames)]


def progress_bar(
    fraction: float,
    width: int,
    *,
    motion: MotionSettings | None = None,
    include_edges: bool = False,
) -> str:
    """Render a text progress bar of exactly ``width`` visible cells.

    ``include_edges`` adds ``[`` and ``]`` around the bar (not counted in
    ``width``).  Uses fractional block glyphs in Unicode mode for smooth
    progress and falls back to ``#``/``-`` in ASCII mode.
    """
    motion = motion or resolve_motion(is_tty=False)
    fraction = clamp01(fraction)
    width = max(1, int(width))
    units = width * 8
    filled_units = int(round(fraction * units))
    if motion.ascii_only:
        filled = int(round(fraction * width))
        body = "#" * filled + "-" * (width - filled)
    else:
        full, remainder = divmod(filled_units, 8)
        body_parts: list[str] = []
        if full > 0:
            body_parts.append(motion.bar_fill * min(full, width))
        if full < width and remainder > 0:
            partial = motion.partial_blocks[remainder] if remainder < len(motion.partial_blocks) else ""
            # partial_blocks[0] is space; choose the matching eighth-block.
            body_parts.append(partial)
            full += 1
        remaining = width - len(body_parts)
        if remaining > 0:
            body_parts.append(motion.bar_empty * remaining)
        body = "".join(body_parts)[:width]
        body = body + motion.bar_empty * (width - len(body))
    return f"[{body}]" if include_edges else body


def frame_budget_ok(motion: MotionSettings, elapsed: float) -> bool:
    """Whether the splash should continue animating at ``elapsed`` seconds."""
    return motion.animated and elapsed >= 0.0
