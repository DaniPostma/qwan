"""QWAN CLI motion and animation engine.

Public surface for the design system:

- easing curves and lookup (:mod:`design.motion.easing`)
- spring physics (:mod:`design.motion.spring`)
- generic interpolation and tweens (:mod:`design.motion.tween`)
- colour parsing/mixing for hex, 256-colour, and ANSI (:mod:`design.motion.colors`)
- reduced-motion resolution and policy (:mod:`design.motion.reduced_motion`)
- transition primitives (:mod:`design.motion.transitions`)
- frame scheduler and timing diagnostics (:mod:`design.motion.scheduler`,
  :mod:`design.motion.diagnostics`)
- Textual timer adapter without a hard Textual dependency
  (:mod:`design.motion.textual_integration`)

The core modules are pure standard-library Python and do not require an event
loop, Textual, or Rich.
"""

from __future__ import annotations

from .colors import (
    ANSI_COLOR_NAMES,
    XTERM_PALETTE,
    Color,
    ColorLike,
    blend_hex,
    format_color,
    interpolate_color,
    mix_colors,
    parse_color,
)
from .diagnostics import (
    DEFAULT_BUDGET_MS,
    FrameDiagnostics,
    FrameSample,
    TimingSnapshot,
)
from .easing import (
    DEFAULT_SPRING_DAMPING,
    DEFAULT_SPRING_MASS,
    DEFAULT_SPRING_STIFFNESS,
    EASING_NAMES,
    EASING_REGISTRY,
    Easing,
    EasingSpec,
    clamp_unit,
    ease_in_back,
    ease_in_bounce,
    ease_in_cubic,
    ease_in_expo,
    ease_in_out_back,
    ease_in_out_bounce,
    ease_in_out_cubic,
    ease_in_out_expo,
    ease_in_out_quad,
    ease_in_out_sine,
    ease_in_quad,
    ease_in_sine,
    ease_out_back,
    ease_out_bounce,
    ease_out_cubic,
    ease_out_expo,
    ease_out_quad,
    ease_out_sine,
    get_easing,
    linear,
    normalize_easing_name,
    spring,
    spring_easing,
)
from .reduced_motion import (
    DEFAULT_REDUCED_MOTION_ENV_VAR,
    REDUCED_MOTION_ENV_VARS,
    MotionPolicy,
    ReducedMotionConfig,
    ReducedMotionMode,
    get_motion_policy,
    is_reduced_motion,
    motion_duration,
    motion_easing,
    parse_reduced_motion,
    resolve_reduced_motion,
)
from .scheduler import (
    DEFAULT_FPS,
    DEFAULT_FRAME_BUDGET_MS,
    DEFAULT_FRAME_INTERVAL,
    DEFAULT_MAX_DELTA,
    FrameCallback,
    FrameHook,
    FrameScheduler,
    FrameTick,
)
from .spring import SpringConfig, SpringSolver, SpringState, spring_step
from .textual_integration import (
    TextualTimerAdapter,
    TimerFactory,
    attach_textual_timer,
)
from .transitions import (
    ColorTransition,
    FadeTransition,
    ProgressSmoother,
    SizeTransition,
    SlideTransition,
    Transition,
)
from .tween import (
    Interpolator,
    Tween,
    clamp_progress,
    interpolate,
    lerp,
    make_interpolator,
    tween,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    # easing
    "Easing",
    "EasingSpec",
    "EASING_REGISTRY",
    "EASING_NAMES",
    "DEFAULT_SPRING_STIFFNESS",
    "DEFAULT_SPRING_DAMPING",
    "DEFAULT_SPRING_MASS",
    "clamp_unit",
    "linear",
    "ease_in_quad",
    "ease_out_quad",
    "ease_in_out_quad",
    "ease_in_cubic",
    "ease_out_cubic",
    "ease_in_out_cubic",
    "ease_in_sine",
    "ease_out_sine",
    "ease_in_out_sine",
    "ease_in_expo",
    "ease_out_expo",
    "ease_in_out_expo",
    "ease_in_back",
    "ease_out_back",
    "ease_in_out_back",
    "ease_in_bounce",
    "ease_out_bounce",
    "ease_in_out_bounce",
    "spring",
    "spring_easing",
    "normalize_easing_name",
    "get_easing",
    # spring physics
    "SpringConfig",
    "SpringSolver",
    "SpringState",
    "spring_step",
    # interpolation / tweens
    "Tween",
    "Interpolator",
    "lerp",
    "interpolate",
    "tween",
    "make_interpolator",
    "clamp_progress",
    # colours
    "Color",
    "ColorLike",
    "ANSI_COLOR_NAMES",
    "XTERM_PALETTE",
    "parse_color",
    "mix_colors",
    "interpolate_color",
    "blend_hex",
    "format_color",
    # reduced motion
    "ReducedMotionMode",
    "ReducedMotionConfig",
    "MotionPolicy",
    "DEFAULT_REDUCED_MOTION_ENV_VAR",
    "REDUCED_MOTION_ENV_VARS",
    "parse_reduced_motion",
    "resolve_reduced_motion",
    "is_reduced_motion",
    "get_motion_policy",
    "motion_duration",
    "motion_easing",
    # transitions
    "Transition",
    "FadeTransition",
    "SlideTransition",
    "ColorTransition",
    "SizeTransition",
    "ProgressSmoother",
    # scheduler and diagnostics
    "DEFAULT_FPS",
    "DEFAULT_FRAME_INTERVAL",
    "DEFAULT_FRAME_BUDGET_MS",
    "DEFAULT_MAX_DELTA",
    "DEFAULT_BUDGET_MS",
    "FrameCallback",
    "FrameHook",
    "FrameTick",
    "FrameScheduler",
    "FrameSample",
    "TimingSnapshot",
    "FrameDiagnostics",
    # Textual timer integration
    "TimerFactory",
    "TextualTimerAdapter",
    "attach_textual_timer",
]
