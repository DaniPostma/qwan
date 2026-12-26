"""Density-driven spacing metrics and style helpers.

Three density variants scale cell metrics deterministically: compact,
comfortable (default), and spacious.  Terminal-aware helpers select an
effective density and derive paint-safe chrome suggestions (gutter, bars,
pane bounds, overlay limits) without importing any UI toolkit.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping

from .geometry import (
    Alignment,
    Axis,
    Insets,
    Justify,
    _require_int,
    round_half_up,
)
from .style import GridStyle, LayoutStyle


class Density(str, Enum):
    """UI spacing density tier."""

    COMPACT = "compact"
    COMFORTABLE = "comfortable"
    SPACIOUS = "spacious"

    @classmethod
    def parse(cls, value: "Density | str") -> "Density":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Density must be a Density or string")
        key = value.strip().lower()
        aliases = {
            "dense": cls.COMPACT,
            "compact": cls.COMPACT,
            "default": cls.COMFORTABLE,
            "cozy": cls.COMFORTABLE,
            "comfortable": cls.COMFORTABLE,
            "spacious": cls.SPACIOUS,
            "relaxed": cls.SPACIOUS,
        }
        if key not in aliases:
            raise ValueError(f"Unknown density {value!r}")
        return aliases[key]

    @property
    def rank(self) -> int:
        return _DENSITY_RANK[self]


_DENSITY_RANK: Mapping[Density, int] = MappingProxyType(
    {
        Density.COMPACT: 0,
        Density.COMFORTABLE: 1,
        Density.SPACIOUS: 2,
    }
)


def scale_cells(base_cells: int, density: Density | str = "comfortable") -> int:
    """Scale a non-negative cell count for the density tier.

    Compact uses 3/4, comfortable 1x and spacious 5/4, rounded deterministically
    half-up.  Any positive base remains at least one cell.
    """
    _require_int(base_cells, "base_cells", minimum=0)
    tier = Density.parse(density)
    if base_cells == 0:
        return 0
    factor = {
        Density.COMPACT: 0.75,
        Density.COMFORTABLE: 1.0,
        Density.SPACIOUS: 1.25,
    }[tier]
    return max(1, round_half_up(base_cells * factor))


@dataclass(frozen=True)
class DensityMetrics:
    """Cell measurements for one density variant."""

    density: Density
    padding_x: int
    padding_y: int
    gap: int
    section_gap: int
    card_padding: int
    panel_padding: int
    control_height: int
    input_height: int
    button_height: int
    row_height: int
    table_header_height: int
    header_padding_x: int
    header_padding_y: int
    footer_padding_x: int
    footer_padding_y: int
    toast_padding_x: int
    toast_padding_y: int
    modal_padding: int
    scrollbar_width: int = 1
    min_thumb: int = 1

    def scaled(self, base_cells: int) -> int:
        """Scale an arbitrary cell count in this variant."""
        return scale_cells(base_cells, self.density)

    def padding_insets(self) -> Insets:
        return Insets.symmetric(self.padding_x, self.padding_y)

    def panel_insets(self) -> Insets:
        return Insets.symmetric(self.panel_padding, 1 if self.padding_y else 0)

    def as_dict(self) -> dict[str, int]:
        return {
            "padding_x": self.padding_x,
            "padding_y": self.padding_y,
            "gap": self.gap,
            "section_gap": self.section_gap,
            "card_padding": self.card_padding,
            "panel_padding": self.panel_padding,
            "control_height": self.control_height,
            "input_height": self.input_height,
            "button_height": self.button_height,
            "row_height": self.row_height,
            "table_header_height": self.table_header_height,
            "header_padding_x": self.header_padding_x,
            "header_padding_y": self.header_padding_y,
            "footer_padding_x": self.footer_padding_x,
            "footer_padding_y": self.footer_padding_y,
            "toast_padding_x": self.toast_padding_x,
            "toast_padding_y": self.toast_padding_y,
            "modal_padding": self.modal_padding,
            "scrollbar_width": self.scrollbar_width,
            "min_thumb": self.min_thumb,
        }


DENSITY_METRICS: Mapping[Density, DensityMetrics] = MappingProxyType(
    {
        Density.COMPACT: DensityMetrics(
            density=Density.COMPACT,
            padding_x=1,
            padding_y=0,
            gap=1,
            section_gap=1,
            card_padding=1,
            panel_padding=1,
            control_height=1,
            input_height=1,
            button_height=1,
            row_height=1,
            table_header_height=1,
            header_padding_x=1,
            header_padding_y=0,
            footer_padding_x=1,
            footer_padding_y=0,
            toast_padding_x=1,
            toast_padding_y=0,
            modal_padding=1,
        ),
        Density.COMFORTABLE: DensityMetrics(
            density=Density.COMFORTABLE,
            padding_x=2,
            padding_y=1,
            gap=1,
            section_gap=2,
            card_padding=2,
            panel_padding=2,
            control_height=3,
            input_height=3,
            button_height=3,
            row_height=1,
            table_header_height=1,
            header_padding_x=2,
            header_padding_y=1,
            footer_padding_x=2,
            footer_padding_y=1,
            toast_padding_x=2,
            toast_padding_y=1,
            modal_padding=2,
        ),
        Density.SPACIOUS: DensityMetrics(
            density=Density.SPACIOUS,
            padding_x=3,
            padding_y=2,
            gap=2,
            section_gap=3,
            card_padding=3,
            panel_padding=3,
            control_height=3,
            input_height=3,
            button_height=3,
            row_height=2,
            table_header_height=1,
            header_padding_x=3,
            header_padding_y=1,
            footer_padding_x=3,
            footer_padding_y=2,
            toast_padding_x=3,
            toast_padding_y=2,
            modal_padding=3,
        ),
    }
)


def density_metrics(density: Density | str = Density.COMFORTABLE) -> DensityMetrics:
    """Return the immutable :class:`DensityMetrics` for a density tier."""
    return DENSITY_METRICS[Density.parse(density)]


def adaptive_density(
    preferred: Density | str, width: int, height: int
) -> Density:
    """Clamp a preferred density to a terminal-safe effective tier.

    Narrow/short terminals force compact spacing; mid-size terminals cap at
    comfortable; spacious requires at least 120x30.
    """
    tier = Density.parse(preferred)
    _require_int(width, "width", minimum=0)
    _require_int(height, "height", minimum=0)
    if width < 60 or height < 16:
        return Density.COMPACT
    if width < 80 or height < 20:
        max_rank = 0
    elif width < 120 or height < 30:
        max_rank = 1
    else:
        max_rank = 2
    tiers = (Density.COMPACT, Density.COMFORTABLE, Density.SPACIOUS)
    return tiers[min(tier.rank, max_rank)]


def layout_style(
    density: Density | str = Density.COMFORTABLE,
    *,
    direction: Axis = Axis.VERTICAL,
    gap: int | None = None,
    padding: Insets | int | tuple[int, ...] | None = None,
    border: Insets | int | tuple[int, ...] = 0,
    align: Alignment = Alignment.STRETCH,
    justify: Justify = Justify.START,
) -> LayoutStyle:
    """Build a flex :class:`LayoutStyle` from density metrics."""
    metrics = density_metrics(density)
    return LayoutStyle(
        direction=direction,
        gap=metrics.gap if gap is None else gap,
        padding=metrics.padding_insets() if padding is None else padding,
        border=border,
        align=align,
        justify=justify,
    )


def grid_style(
    density: Density | str = Density.COMFORTABLE,
    *,
    gap: int | None = None,
    column_gap: int | None = None,
    row_gap: int | None = None,
    padding: Insets | int | tuple[int, ...] | None = None,
    border: Insets | int | tuple[int, ...] = 0,
    justify_items: Alignment = Alignment.STRETCH,
    align_items: Alignment = Alignment.STRETCH,
) -> GridStyle:
    """Build a :class:`GridStyle` whose gaps/padding come from density."""
    metrics = density_metrics(density)
    base_gap = metrics.gap if gap is None else gap
    return GridStyle(
        column_gap=base_gap if column_gap is None else column_gap,
        row_gap=base_gap if row_gap is None else row_gap,
        padding=metrics.padding_insets() if padding is None else padding,
        border=border,
        justify_items=justify_items,
        align_items=align_items,
    )


@dataclass(frozen=True)
class TerminalMetrics:
    """Paint-safe suggested chrome geometry for a terminal size."""

    width: int
    height: int
    density: Density
    too_small: bool
    gutter: int
    topbar_height: int
    breadcrumbs_height: int
    status_height: int
    hints_height: int
    sidebar_width: int
    sidebar_min_width: int
    sidebar_max_width: int
    sidebar_rail_width: int
    context_width: int
    context_min_width: int
    context_max_width: int
    palette_width: int
    palette_max_height: int
    modal_width: int
    modal_max_height: int
    toast_width: int
    toast_height: int

    def as_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "density": self.density.value,
            "too_small": self.too_small,
            "gutter": self.gutter,
            "topbar_height": self.topbar_height,
            "breadcrumbs_height": self.breadcrumbs_height,
            "status_height": self.status_height,
            "hints_height": self.hints_height,
            "sidebar_width": self.sidebar_width,
            "sidebar_min_width": self.sidebar_min_width,
            "sidebar_max_width": self.sidebar_max_width,
            "sidebar_rail_width": self.sidebar_rail_width,
            "context_width": self.context_width,
            "context_min_width": self.context_min_width,
            "context_max_width": self.context_max_width,
            "palette_width": self.palette_width,
            "palette_max_height": self.palette_max_height,
            "modal_width": self.modal_width,
            "modal_max_height": self.modal_max_height,
            "toast_width": self.toast_width,
            "toast_height": self.toast_height,
        }


def terminal_metrics(
    width: int,
    height: int,
    density: Density | str | None = None,
) -> TerminalMetrics:
    """Compute suggested responsive chrome metrics for a terminal size.

    All extents are non-negative and never exceed the terminal dimensions.
    Density is adaptive when ``density`` is omitted.
    """
    _require_int(width, "width", minimum=0)
    _require_int(height, "height", minimum=0)
    tier = adaptive_density(
        Density.COMFORTABLE if density is None else density, width, height
    )
    metrics = density_metrics(tier)
    too_small = width < 48 or height < 16
    gutter = 0 if width < 60 else 2 if width >= 100 else 1

    remaining = height
    topbar = min(2 if width >= 72 else 1, remaining) if remaining > 0 else 0
    remaining -= topbar
    breadcrumbs = (
        min(1, remaining) if width >= 72 and remaining > 0 and height >= 16 else 0
    )
    remaining -= breadcrumbs
    status = min(1, remaining) if remaining > 0 else 0
    remaining -= status
    hints = 1 if width >= 60 and height >= 16 and remaining > 0 else 0

    def _clamp(value: int, limit: int) -> int:
        return max(0, min(limit, value))

    sidebar_min = _clamp(20, width)
    sidebar_max = _clamp(32, width)
    if sidebar_max < sidebar_min:
        sidebar_max = sidebar_min
    sidebar_width = _clamp(min(26, sidebar_max), width)
    if sidebar_width < sidebar_min:
        sidebar_width = sidebar_min
    context_min = _clamp(28, width)
    context_max = _clamp(40, width)
    if context_max < context_min:
        context_max = context_min
    context_width = _clamp(min(34, context_max), width)
    if context_width < context_min:
        context_width = context_min
    palette_width = _clamp(max(24, min(84, width - 4)), width)
    palette_height_raw = round_half_up(height * 0.6) if height else 0
    palette_max_height = _clamp(max(8, palette_height_raw), height)
    modal_width = _clamp(max(20, min(72, width - 4)), width)
    modal_max_height = _clamp(max(6, height - 4), height)
    toast_width = _clamp(max(16, min(38, width - 12)), width)
    toast_height = _clamp(4 + 2 * metrics.padding_y, height)

    return TerminalMetrics(
        width=width,
        height=height,
        density=tier,
        too_small=too_small,
        gutter=gutter,
        topbar_height=topbar,
        breadcrumbs_height=breadcrumbs,
        status_height=status,
        hints_height=hints,
        sidebar_width=sidebar_width,
        sidebar_min_width=sidebar_min,
        sidebar_max_width=sidebar_max,
        sidebar_rail_width=_clamp(4, width),
        context_width=context_width,
        context_min_width=context_min,
        context_max_width=context_max,
        palette_width=palette_width,
        palette_max_height=palette_max_height,
        modal_width=modal_width,
        modal_max_height=modal_max_height,
        toast_width=toast_width,
        toast_height=toast_height,
    )
