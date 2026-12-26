"""QWAN CLI design layout system.

The package is pure Python (stdlib only).  Rich and Textual adapters in
:mod:`design.layout.adapters` import optional dependencies lazily.

Primary entry points:

* :func:`solve_flex` / :func:`solve_grid` -- constraint-based layout solvers.
* :class:`SplitConfig` / :func:`split_rects` -- split panes and drag math.
* :class:`ScrollViewport` -- scroll regions, reveal, and scrollbar geometry.
* :class:`ResponsiveRules` / :func:`select_breakpoint` -- breakpoints.
* :class:`ResizePolicy` / :class:`ResizeSemantics` -- resize behavior.
"""
from __future__ import annotations

from .adapters import (
    apply_textual_box,
    render_rich_panel,
    textual_box_styles,
    textual_padding,
    to_rich_padding,
)
from .box import LayoutBox
from .constraints import (
    AxisSolution,
    Constraint,
    ConstraintMode,
    justify_spacing,
    solve_constraints,
)
from .flex import FlexItem, FlexResult, solve_flex
from .geometry import (
    Alignment,
    Axis,
    Direction,
    Insets,
    Justify,
    LayoutError,
    Rect,
    Size,
    aligned_rect,
    as_insets,
    clamp,
    clamp_float,
    distribute,
    round_half_up,
)
from .grid import (
    GridItem,
    GridPlacement,
    GridResult,
    GridTrack,
    solve_grid,
)
from .resize import (
    LayoutDensity,
    ResizeAnchor,
    ResizeEvent,
    ResizeKind,
    ResizePolicy,
    ResizeSemantics,
)
from .responsive import (
    DEFAULT_HEIGHT_BREAKPOINTS,
    DEFAULT_WIDTH_BREAKPOINTS,
    Breakpoint,
    ResponsiveRule,
    ResponsiveRules,
    select_breakpoint,
)
from .split import SplitConfig, SplitGeometry, split_rects
from .style import GridStyle, LayoutStyle
from .viewport import (
    Reveal,
    ScrollbarThumb,
    ScrollViewport,
    offset_for_thumb,
    scroll_thumb,
)

__all__ = [
    # geometry
    "Alignment",
    "Axis",
    "Direction",
    "Insets",
    "Justify",
    "LayoutError",
    "Rect",
    "Size",
    "aligned_rect",
    "as_insets",
    "clamp",
    "clamp_float",
    "distribute",
    "round_half_up",
    # constraints
    "AxisSolution",
    "Constraint",
    "ConstraintMode",
    "justify_spacing",
    "solve_constraints",
    # style / box
    "LayoutBox",
    "LayoutStyle",
    "GridStyle",
    # flex
    "FlexItem",
    "FlexResult",
    "solve_flex",
    # grid
    "GridItem",
    "GridPlacement",
    "GridResult",
    "GridTrack",
    "solve_grid",
    # responsive
    "Breakpoint",
    "DEFAULT_HEIGHT_BREAKPOINTS",
    "DEFAULT_WIDTH_BREAKPOINTS",
    "ResponsiveRule",
    "ResponsiveRules",
    "select_breakpoint",
    # split
    "SplitConfig",
    "SplitGeometry",
    "split_rects",
    # viewport
    "Reveal",
    "ScrollViewport",
    "ScrollbarThumb",
    "offset_for_thumb",
    "scroll_thumb",
    # resize
    "LayoutDensity",
    "ResizeAnchor",
    "ResizeEvent",
    "ResizeKind",
    "ResizePolicy",
    "ResizeSemantics",
    # adapters
    "apply_textual_box",
    "render_rich_panel",
    "textual_box_styles",
    "textual_padding",
    "to_rich_padding",
]
