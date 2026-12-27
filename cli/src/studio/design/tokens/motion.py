"""Motion timings, easing curves and reduced-motion policy for Studio.

Durations mirror ``studio/src/design/tokens.css`` and ``docs/spec/cli-theme.md``
§6.  Easing curves are cubic-bezier definitions with a small evaluator for
terminal animators; ``spring`` exists for the browser Studio only and terminal
renderers should prefer ``standard``/``out``/``in``/``linear``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping as TypingMapping, Optional, Union

__all__ = [
    "COMPONENT_MOTION",
    "ComponentMotion",
    "DURATION_MS",
    "EASINGS",
    "EasingName",
    "EasingToken",
    "MOTION",
    "MotionTokens",
    "TERMINAL_COMPONENT_MS",
    "TOAST_DWELL_MS",
    "TRANSITIONS",
    "TransitionPrimitive",
    "component_motion",
    "cubic_bezier_ease",
    "duration_css",
    "duration_ms",
    "duration_seconds",
    "ease",
    "easing",
    "motion_css_variables",
    "reduced_motion_from_env",
    "transition_css",
    "transition_primitive",
    "transition_primitive_css",
]


# ---------------------------------------------------------------------------
# Durations
# ---------------------------------------------------------------------------

DURATION_MS: Mapping[str, int] = MappingProxyType(
    {
        "instant": 60,
        "fast": 120,
        "base": 180,
        "slow": 280,
        "slower": 450,
        "none": 0,
    }
)


# ---------------------------------------------------------------------------
# Easings
# ---------------------------------------------------------------------------


class EasingName(str, Enum):
    STANDARD = "standard"
    OUT = "out"
    IN = "in"
    SPRING = "spring"
    LINEAR = "linear"
    NONE = "none"

    @classmethod
    def parse(cls, value: Any) -> "EasingName":
        if isinstance(value, cls):
            return value
        text = str(value or "standard").strip().lower().replace("_", "-")
        aliases = {
            "standard": cls.STANDARD,
            "ease": cls.STANDARD,
            "default": cls.STANDARD,
            "cubic": cls.STANDARD,
            "out": cls.OUT,
            "ease-out": cls.OUT,
            "enter": cls.OUT,
            "decelerate": cls.OUT,
            "in": cls.IN,
            "ease-in": cls.IN,
            "exit": cls.IN,
            "accelerate": cls.IN,
            "spring": cls.SPRING,
            "bounce": cls.SPRING,
            "overshoot": cls.SPRING,
            "linear": cls.LINEAR,
            "none": cls.NONE,
            "instant": cls.NONE,
            "step": cls.NONE,
        }
        if text in aliases:
            return aliases[text]
        raise KeyError(f"Unknown easing {value!r}; expected one of {', '.join(e.value for e in cls)}")


@dataclass(frozen=True, slots=True)
class EasingToken:
    """Named cubic-bezier easing with evaluator."""

    name: EasingName
    css: str
    points: tuple[float, float, float, float]
    description: str = ""
    terminal_recommended: bool = True

    def evaluate(self, t: float) -> float:
        if self.name is EasingName.NONE:
            return 1.0 if t > 0.0 else 0.0
        return cubic_bezier_ease(self.points, t)

    def __call__(self, t: float) -> float:
        return self.evaluate(t)


EASINGS: Mapping[EasingName, EasingToken] = MappingProxyType(
    {
        EasingName.STANDARD: EasingToken(
            EasingName.STANDARD,
            "cubic-bezier(0.2, 0.7, 0.2, 1)",
            (0.2, 0.7, 0.2, 1.0),
            "General-purpose UI transition.",
        ),
        EasingName.OUT: EasingToken(
            EasingName.OUT,
            "cubic-bezier(0.16, 1, 0.3, 1)",
            (0.16, 1.0, 0.3, 1.0),
            "Decelerate into place (enter, expand, toast slide-in).",
        ),
        EasingName.IN: EasingToken(
            EasingName.IN,
            "cubic-bezier(0.5, 0, 0.75, 0)",
            (0.5, 0.0, 0.75, 0.0),
            "Accelerate away (exit, collapse).",
        ),
        EasingName.SPRING: EasingToken(
            EasingName.SPRING,
            "cubic-bezier(0.34, 1.56, 0.64, 1)",
            (0.34, 1.56, 0.64, 1.0),
            "Playful overshoot; browser Studio only, never terminal.",
            terminal_recommended=False,
        ),
        EasingName.LINEAR: EasingToken(
            EasingName.LINEAR,
            "linear",
            (0.0, 0.0, 1.0, 1.0),
            "Constant-rate progress and spinners.",
        ),
        EasingName.NONE: EasingToken(
            EasingName.NONE,
            "steps(1, end)",
            (0.0, 0.0, 1.0, 1.0),
            "Instant state swap (focus ring, reduced motion).",
            terminal_recommended=False,
        ),
    }
)


def _bezier_axis(u: float, p1: float, p2: float) -> float:
    inv = 1.0 - u
    return 3.0 * inv * inv * u * p1 + 3.0 * inv * u * u * p2 + u * u * u


def cubic_bezier_ease(points: tuple[float, float, float, float], t: float) -> float:
    """Evaluate a CSS cubic-bezier curve at progress ``t`` in ``[0, 1]``."""
    value = 0.0 if t < 0.0 else 1.0 if t > 1.0 else float(t)
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    x1, y1, x2, y2 = points
    lo, hi = 0.0, 1.0
    for _ in range(28):
        mid = (lo + hi) / 2.0
        if _bezier_axis(mid, x1, x2) < value:
            lo = mid
        else:
            hi = mid
    u = (lo + hi) / 2.0
    return _bezier_axis(u, y1, y2)


def easing(name: Union[EasingName, str] = EasingName.STANDARD) -> EasingToken:
    """Return an easing token (accepts enum, kebab/snake names)."""
    return EASINGS[EasingName.parse(name)]


def ease(name: Union[EasingName, str], t: float) -> float:
    """Evaluate a named easing at progress ``t``."""
    return easing(name).evaluate(t)


def duration_ms(
    name: Union[str, int] = "base",
    *,
    reduced_motion: bool = False,
) -> int:
    """Duration in milliseconds; collapses to 0 when ``reduced_motion``."""
    if isinstance(name, bool):
        raise TypeError("duration_ms expects a duration name or int, not bool")
    if isinstance(name, int):
        value = max(0, name)
    else:
        key = str(name or "base").strip().lower()
        if key not in DURATION_MS:
            raise KeyError(f"Unknown duration {name!r}; expected one of {', '.join(DURATION_MS)}")
        value = DURATION_MS[key]
    return 0 if reduced_motion else value


def duration_seconds(
    name: Union[str, int] = "base",
    *,
    reduced_motion: bool = False,
) -> float:
    return duration_ms(name, reduced_motion=reduced_motion) / 1000.0


def duration_css(
    name: Union[str, int] = "base",
    *,
    reduced_motion: bool = False,
) -> str:
    return f"{duration_ms(name, reduced_motion=reduced_motion)}ms"


def transition_css(
    property_name: str = "all",
    duration: Union[str, int] = "base",
    easing_name: Union[EasingName, str] = EasingName.STANDARD,
    *,
    delay_ms: int = 0,
    reduced_motion: bool = False,
) -> str:
    """Build a CSS transition value, collapsing to ``0ms linear`` when reduced."""
    ms = duration_ms(duration, reduced_motion=reduced_motion)
    if reduced_motion or ms == 0:
        return f"{property_name} 0ms linear"
    curve = easing(easing_name).css
    delay = max(0, int(delay_ms))
    if delay:
        return f"{property_name} {ms}ms {curve} {delay}ms"
    return f"{property_name} {ms}ms {curve}"


# ---------------------------------------------------------------------------
# Component motion recipes
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ComponentMotion:
    """Named interaction motion recipe."""

    name: str
    duration: Union[str, int]
    easing: EasingName
    description: str
    terminal_note: str = ""

    def duration_ms(self, *, reduced_motion: bool = False) -> int:
        return duration_ms(self.duration, reduced_motion=reduced_motion)

    def transition_css(
        self,
        property_name: str = "all",
        *,
        delay_ms: int = 0,
        reduced_motion: bool = False,
    ) -> str:
        return transition_css(
            property_name,
            self.duration,
            self.easing,
            delay_ms=delay_ms,
            reduced_motion=reduced_motion,
        )


COMPONENT_MOTION: Mapping[str, ComponentMotion] = MappingProxyType(
    {
        "focus": ComponentMotion("focus", "instant", EasingName.NONE, "Focus ring/marker change.", "No animated focus trail."),
        "hover": ComponentMotion("hover", "fast", EasingName.OUT, "Hover background/underline.", "Optional; instant on 16-colour."),
        "panel": ComponentMotion("panel", "base", EasingName.STANDARD, "Sidebar/context panel resize.", "Clip content; never reflow-thrash."),
        "modal_open": ComponentMotion("modal_open", "base", EasingName.OUT, "Modal enter (fade scrim, 2-cell settle).", "160 ms capped in terminal."),
        "modal_close": ComponentMotion("modal_close", "fast", EasingName.IN, "Modal exit.", "Esc closes instantly from current frame."),
        "palette_open": ComponentMotion("palette_open", "fast", EasingName.OUT, "Command palette enter.", "Opacity/one-row settle only."),
        "palette_close": ComponentMotion("palette_close", "instant", EasingName.IN, "Command palette exit.", "60 ms."),
        "toast_enter": ComponentMotion("toast_enter", "base", EasingName.OUT, "Toast slide in from right + fade.", "Slide 4 cells; reduced motion instant."),
        "toast_exit": ComponentMotion("toast_exit", "base", EasingName.IN, "Toast fade/slide out.", "Reduced motion instant."),
        "tree_toggle": ComponentMotion("tree_toggle", "fast", EasingName.OUT, "Tree row expand/collapse.", "Instant in ASCII/reduced motion."),
    }
)

@dataclass(frozen=True, slots=True)
class TransitionPrimitive:
    """Composable enter/exit primitive (fade, slide, pop, expand).

    Primitives are optional building blocks for browser surfaces and widget
    transitions.  ``browser_only`` primitives (``pop``) collapse to their
    reduced fallback in terminal contexts; every primitive collapses to its
    reduced value when reduced motion is requested.
    """

    name: str
    css_property: str
    from_value: str
    to_value: str
    duration: Union[str, int]
    easing: EasingName
    reduced_value: str
    browser_only: bool = False
    description: str = ""

    def duration_ms(self, *, reduced_motion: bool = False) -> int:
        if reduced_motion:
            return 0
        return duration_ms(self.duration)

    def transition(self, *, reduced_motion: bool = False) -> str:
        if reduced_motion:
            return "0ms linear"
        return f"{duration_ms(self.duration)}ms {easing(self.easing).css}"

    def css(
        self,
        *,
        reduced_motion: bool = False,
        terminal: bool = False,
    ) -> str:
        """CSS declaration applying this primitive at rest or reduced motion."""
        if reduced_motion or (terminal and self.browser_only):
            return f"{self.css_property}: {self.reduced_value};"
        return f"{self.css_property}: {self.to_value}; transition: {self.transition()};"

    def keyframes(self) -> dict[str, str]:
        """From/to values for a CSS ``@keyframes`` block."""
        return {"from": self.from_value, "to": self.to_value}

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "css_property": self.css_property,
            "from": self.from_value,
            "to": self.to_value,
            "duration_ms": duration_ms(self.duration),
            "easing": self.easing.value,
            "reduced_value": self.reduced_value,
            "browser_only": self.browser_only,
            "description": self.description,
        }


TRANSITIONS: Mapping[str, TransitionPrimitive] = MappingProxyType(
    {
        "fade": TransitionPrimitive(
            "fade", "opacity", "0", "1", "base", EasingName.OUT, "1",
            description="Opacity enter/exit for overlays, toasts and panels.",
        ),
        "slide": TransitionPrimitive(
            "slide", "transform", "translateY(4px)", "translateY(0)", "base", EasingName.OUT, "none",
            description="Short directional settle (max 4 terminal cells).",
        ),
        "pop": TransitionPrimitive(
            "pop", "transform", "scale(0.96)", "scale(1)", "fast", EasingName.SPRING, "none",
            browser_only=True,
            description="Playful scale-in for browser popovers; never terminal.",
        ),
        "expand": TransitionPrimitive(
            "expand", "grid-template-rows", "0fr", "1fr", "base", EasingName.STANDARD, "1fr",
            description="Disclosure/tree/accordion expand and collapse.",
        ),
    }
)


def transition_primitive(name: str = "fade") -> TransitionPrimitive:
    """Return a named :class:`TransitionPrimitive`."""
    key = str(name or "fade").strip().lower().replace("-", "_")
    if key not in TRANSITIONS:
        raise KeyError(f"Unknown transition primitive {name!r}; expected one of {', '.join(TRANSITIONS)}")
    return TRANSITIONS[key]


def transition_primitive_css(
    name: str = "fade",
    *,
    reduced_motion: bool = False,
    terminal: bool = False,
) -> str:
    """CSS declaration for one primitive with motion/reduced/terminal fallback."""
    return transition_primitive(name).css(reduced_motion=reduced_motion, terminal=terminal)


#: Terminal-capped equivalents from docs/spec/cli-theme.md §6.
TERMINAL_COMPONENT_MS: Mapping[str, int] = MappingProxyType(
    {
        "focus": 60,
        "hover": 120,
        "panel": 180,
        "modal_open": 160,
        "modal_close": 100,
        "palette_open": 120,
        "palette_close": 60,
        "toast_enter": 160,
        "toast_exit": 160,
        "tree_toggle": 120,
        "spinner_frame": 100,
        "progress_refresh": 100,
        "streaming_coalesce": 33,
        "signal_loop": 1200,
    }
)

TOAST_DWELL_MS: Mapping[str, Optional[int]] = MappingProxyType(
    {
        "info": 4000,
        "success": 4000,
        "warning": 6000,
        "error": None,  # never auto-dismiss
    }
)


def component_motion(name: str, *, terminal: bool = True) -> ComponentMotion:
    """Return the motion recipe for a component.

    With ``terminal=True`` (default) durations are capped to the terminal table
    in :data:`TERMINAL_COMPONENT_MS`; browser Studio uses the CSS values.
    """
    key = str(name or "hover").strip().lower().replace("-", "_")
    if key not in COMPONENT_MOTION:
        raise KeyError(f"Unknown motion recipe {name!r}; expected one of {', '.join(COMPONENT_MOTION)}")
    recipe = COMPONENT_MOTION[key]
    if not terminal:
        return recipe
    ms = TERMINAL_COMPONENT_MS.get(key, duration_ms(recipe.duration))
    return ComponentMotion(recipe.name, int(ms), recipe.easing, recipe.description, recipe.terminal_note)


@dataclass(frozen=True, slots=True)
class MotionTokens:
    """Convenience namespace for motion constants."""

    durations_ms: TypingMapping[str, int]
    easings: TypingMapping[EasingName, EasingToken]
    terminal_component_ms: TypingMapping[str, int]
    toast_dwell_ms: TypingMapping[str, Optional[int]]
    stagger_ms: int = 40
    signal_loop_ms: int = 1200
    spinner_interval_ms: int = 100
    cursor_blink_ms: int = 530


MOTION = MotionTokens(
    durations_ms=DURATION_MS,
    easings=EASINGS,
    terminal_component_ms=TERMINAL_COMPONENT_MS,
    toast_dwell_ms=TOAST_DWELL_MS,
)


def reduced_motion_from_env(env: Optional[Mapping[str, str]] = None) -> bool:
    """Detect reduced-motion preference from environment variables."""
    source = os.environ if env is None else env
    no_motion = source.get("QWAN_NO_MOTION")
    if no_motion not in (None, "", "0", "false", "False"):
        return True
    motion = source.get("QWAN_MOTION") or source.get("QWAN_UI_MOTION")
    if motion is not None and motion.strip().lower() in {"0", "false", "off", "no", "none"}:
        return True
    if source.get("CI") not in (None, ""):
        return True
    if (source.get("TERM") or "").strip().lower() == "dumb":
        return True
    return False


def motion_css_variables(
    *,
    reduced_motion: bool = False,
    prefix: str = "qw",
) -> dict[str, str]:
    """CSS custom properties for durations/easings (without leading ``--``)."""
    p = prefix.strip("-").lower()
    variables: dict[str, str] = {}
    for name, value in DURATION_MS.items():
        if name == "none":
            continue
        variables[f"{p}-dur-{name}"] = f"{0 if reduced_motion else value}ms"
    for easing_name in ("standard", "out", "in", "spring"):
        variables[f"{p}-ease-{easing_name}"] = easing(easing_name).css
    return variables
