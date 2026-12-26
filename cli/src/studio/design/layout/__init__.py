"""Pure-Python terminal layout engine for the QWAN Studio CLI.

The package is self-contained and requires only the Python 3.10+ standard
library.  Rich and Textual are optional, lazily imported only by adapter
helpers that need them.

Modules:
    geometry    Integer cell primitives, exact rounding/apportionment.
    constraints Min/max sizing and constraint solver.
    style       Flex and grid container styles.
    box         Shared placed-box output model.
    density     Density tiers, scaled metrics, terminal chrome suggestions.
    responsive  Breakpoints, size classes, and responsive rule tables.
    flex        Single-line flex layout solver.
    grid        Grid layout with spans, tracks, and auto-placement.
    split       Two-pane and N-pane split geometry, drag, collapse.
    viewport    Scroll viewports, reveal, scrollbars, anchoring.
    resize      Resize classification and reflow semantics.
    adapters    Lazy Rich/Textual adapter helpers.
    engine      Convenience context/engine facade tying everything together.
"""
from __future__ import annotations

from .adapters import (
    apply_textual_box,
    apply_textual_region,
    render_rich_panel,
    rich_available,
    rich_padding,
    textual_available,
    textual_box_styles,
    textual_offset,
    textual_padding,
    textual_region_styles,
    textual_size,
    textual_split_styles,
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
from .density import (
    DENSITY_METRICS,
    Density,
    DensityMetrics,
    TerminalMetrics,
    adaptive_density,
    density_metrics,
    grid_style,
    layout_style,
    scale_cells,
    terminal_metrics,
)
from .engine import LayoutContext, LayoutEngine, pack_flex, pack_grid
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
    apportion,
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
    TrackLike,
    solve_grid,
)
from .resize import (
    LayoutDensity,
    ResizeAnchor,
    ResizeEvent,
    ResizeKind,
    ResizePolicy,
    ResizeSemantics,
    classify_resize,
)
from .responsive import (
    DEFAULT_HEIGHT_BREAKPOINTS,
    DEFAULT_WIDTH_BREAKPOINTS,
    STUDIO_WIDTH_BREAKPOINTS,
    Breakpoint,
    ResponsiveRule,
    ResponsiveRules,
    SizeClass,
    classify_size,
    select_breakpoint,
)
from .split import (
    MultiSplitConfig,
    MultiSplitGeometry,
    SplitConfig,
    SplitGeometry,
    SplitSide,
    multi_split,
    split_rects,
)
from .style import GridStyle, LayoutStyle
from .viewport import (
    Reveal,
    ScrollRegion,
    ScrollViewport,
    ScrollbarGeometry,
    ScrollbarThumb,
    ViewportAnchor,
    offset_after_thumb_drag,
    offset_for_thumb,
    scroll_thumb,
    scrollbar_geometry,
    thumb_start_for_offset,
)

__all__ = [
    # geometry
    "LayoutError",
    "Axis",
    "Direction",
    "Alignment",
    "Justify",
    "round_half_up",
    "clamp",
    "clamp_float",
    "distribute",
    "apportion",
    "Insets",
    "as_insets",
    "Size",
    "Rect",
    "aligned_rect",
    # constraints
    "ConstraintMode",
    "Constraint",
    "AxisSolution",
    "solve_constraints",
    "justify_spacing",
    # styles and boxes
    "LayoutStyle",
    "GridStyle",
    "LayoutBox",
    # density
    "Density",
    "scale_cells",
    "DensityMetrics",
    "DENSITY_METRICS",
    "density_metrics",
    "adaptive_density",
    "layout_style",
    "grid_style",
    "TerminalMetrics",
    "terminal_metrics",
    # responsive
    "Breakpoint",
    "DEFAULT_WIDTH_BREAKPOINTS",
    "STUDIO_WIDTH_BREAKPOINTS",
    "DEFAULT_HEIGHT_BREAKPOINTS",
    "select_breakpoint",
    "SizeClass",
    "classify_size",
    "ResponsiveRule",
    "ResponsiveRules",
    # flex
    "FlexItem",
    "FlexResult",
    "solve_flex",
    # grid
    "GridTrack",
    "TrackLike",
    "GridItem",
    "GridPlacement",
    "GridResult",
    "solve_grid",
    # split
    "SplitSide",
    "SplitGeometry",
    "SplitConfig",
    "MultiSplitGeometry",
    "MultiSplitConfig",
    "split_rects",
    "multi_split",
    # viewport
    "Reveal",
    "ViewportAnchor",
    "ScrollbarThumb",
    "scroll_thumb",
    "offset_for_thumb",
    "thumb_start_for_offset",
    "offset_after_thumb_drag",
    "ScrollbarGeometry",
    "scrollbar_geometry",
    "ScrollViewport",
    "ScrollRegion",
    # resize
    "ResizeKind",
    "LayoutDensity",
    "ResizeAnchor",
    "ResizePolicy",
    "ResizeEvent",
    "ResizeSemantics",
    "classify_resize",
    # adapters
    "rich_available",
    "textual_available",
    "to_rich_padding",
    "rich_padding",
    "textual_padding",
    "textual_box_styles",
    "textual_offset",
    "textual_size",
    "apply_textual_box",
    "textual_region_styles",
    "apply_textual_region",
    "textual_split_styles",
    "render_rich_panel",
    # engine
    "LayoutContext",
    "LayoutEngine",
    "pack_flex",
    "pack_grid",
]
