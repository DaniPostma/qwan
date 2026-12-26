"""High-level layout facade tying the pure solvers together.

``LayoutContext`` bundles a terminal size with density, responsive
classification, and terminal chrome metrics.  ``LayoutEngine`` adds
stateful convenience helpers for resize transitions while every underlying
solver remains a pure function over immutable values.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Sequence

from .box import LayoutBox
from .constraints import Constraint
from .density import (
    Density,
    TerminalMetrics,
    adaptive_density,
    grid_style,
    layout_style,
    terminal_metrics,
)
from .flex import FlexItem, FlexResult, solve_flex
from .geometry import Rect, Size, _require_int
from .grid import GridItem, GridResult, GridTrack, TrackLike, solve_grid
from .resize import ResizeEvent, ResizePolicy
from .responsive import SizeClass, classify_size
from .split import (
    MultiSplitConfig,
    MultiSplitGeometry,
    SplitConfig,
    SplitGeometry,
)
from .style import GridStyle, LayoutStyle
from .viewport import ScrollRegion, ScrollViewport


@dataclass(frozen=True)
class LayoutContext:
    """Terminal geometry plus design-density and responsive classification."""

    width: int
    height: int
    preferred_density: Density | str = Density.COMFORTABLE
    resize_policy: ResizePolicy = field(default_factory=ResizePolicy)

    def __post_init__(self) -> None:
        _require_int(self.width, "width", minimum=0)
        _require_int(self.height, "height", minimum=0)
        object.__setattr__(
            self, "preferred_density", Density.parse(self.preferred_density)
        )
        if not isinstance(self.resize_policy, ResizePolicy):
            raise TypeError("resize_policy must be a ResizePolicy")

    @property
    def container(self) -> Rect:
        """Screen rectangle ``(0, 0, width, height)``."""
        return Rect(0, 0, self.width, self.height)

    @property
    def size(self) -> Size:
        return Size(self.width, self.height)

    @property
    def effective_density(self) -> Density:
        """Preferred density clamped to a terminal-safe tier."""
        return adaptive_density(self.preferred_density, self.width, self.height)

    @property
    def size_class(self) -> SizeClass:
        return classify_size(self.width, self.height)

    @property
    def metrics(self) -> TerminalMetrics:
        return terminal_metrics(
            self.width, self.height, self.preferred_density
        )

    def with_size(self, width: int, height: int) -> "LayoutContext":
        """Return a context for a new terminal size, keeping preferences."""
        return replace(self, width=width, height=height)

    def flex_style(
        self,
        *,
        gap: int | None = None,
        padding: object | None = None,
        border: object = 0,
        justify: object = "start",
        align: object = "stretch",
        direction: object = "vertical",
    ) -> LayoutStyle:
        """Build a flex style from this context's effective density."""
        kwargs: dict[str, object] = {
            "density": self.effective_density,
            "gap": gap,
            "border": border,
            "align": align,
            "justify": justify,
            "direction": direction,
        }
        if padding is not None:
            kwargs["padding"] = padding
        return layout_style(**kwargs)  # type: ignore[arg-type]

    def grid_style(
        self,
        *,
        gap: int | None = None,
        column_gap: int | None = None,
        row_gap: int | None = None,
        padding: object | None = None,
        border: object = 0,
        justify_items: object = "stretch",
        align_items: object = "stretch",
    ) -> GridStyle:
        """Build a grid style from this context's effective density."""
        kwargs: dict[str, object] = {
            "density": self.effective_density,
            "gap": gap,
            "column_gap": column_gap,
            "row_gap": row_gap,
            "border": border,
            "justify_items": justify_items,
            "align_items": align_items,
        }
        if padding is not None:
            kwargs["padding"] = padding
        return grid_style(**kwargs)  # type: ignore[arg-type]

    def flex(
        self,
        items: Sequence[FlexItem | Constraint],
        *,
        style: LayoutStyle | None = None,
        container: Rect | None = None,
        fit_sizes: Sequence[int] | None = None,
        cross_fit_sizes: Sequence[int] | None = None,
    ) -> FlexResult:
        """Solve flex layout in ``container`` (defaults to the full screen)."""
        target = self.container if container is None else container
        chosen = self.flex_style() if style is None else style
        return solve_flex(
            target,
            items,
            chosen,
            fit_sizes=fit_sizes,
            cross_fit_sizes=cross_fit_sizes,
        )

    def grid(
        self,
        columns: Sequence[TrackLike],
        rows: Sequence[TrackLike],
        items: Sequence[GridItem],
        *,
        style: GridStyle | None = None,
        container: Rect | None = None,
    ) -> GridResult:
        """Solve grid layout in ``container`` (defaults to the full screen)."""
        target = self.container if container is None else container
        chosen = self.grid_style() if style is None else style
        return solve_grid(target, columns, rows, items, chosen)

    def split(
        self,
        config: SplitConfig,
        *,
        container: Rect | None = None,
    ) -> SplitGeometry:
        target = self.container if container is None else container
        return config.geometry(target)

    def multi_split(
        self,
        config: MultiSplitConfig,
        *,
        container: Rect | None = None,
    ) -> MultiSplitGeometry:
        target = self.container if container is None else container
        return config.geometry(target)

    def viewport(
        self,
        content_width: int,
        content_height: int,
        *,
        offset_x: int = 0,
        offset_y: int = 0,
        container: Rect | None = None,
    ) -> ScrollViewport:
        """Create a content-sized scroll frame for this terminal or a rect."""
        width = self.width if container is None else container.width
        height = self.height if container is None else container.height
        return ScrollViewport(
            viewport_width=width,
            viewport_height=height,
            content_width=content_width,
            content_height=content_height,
            offset_x=offset_x,
            offset_y=offset_y,
        )

    def scroll_region(
        self,
        frame: Rect,
        content_width: int,
        content_height: int,
        *,
        offset_x: int = 0,
        offset_y: int = 0,
    ) -> ScrollRegion:
        """Create a screen-space scroll region anchored at ``frame``."""
        return ScrollRegion(
            frame=frame,
            content_width=content_width,
            content_height=content_height,
            offset_x=offset_x,
            offset_y=offset_y,
        )

    def resize_event(self, previous: Size, current: Size) -> ResizeEvent:
        return ResizeEvent.between(previous, current, self.resize_policy)

    def classify_resize(
        self, previous_width: int, previous_height: int,
        width: int, height: int,
    ) -> ResizeEvent:
        """Classify a terminal resize using this context's policy."""
        return ResizeEvent.between(
            Size(previous_width, previous_height),
            Size(width, height),
            self.resize_policy,
        )


def pack_flex(
    context: LayoutContext,
    items: Sequence[FlexItem | Constraint],
    *,
    style: LayoutStyle | None = None,
    container: Rect | None = None,
) -> tuple[LayoutBox, ...]:
    """Return only the placed boxes for a flex pass."""
    return context.flex(items, style=style, container=container).boxes


def pack_grid(
    context: LayoutContext,
    columns: Sequence[TrackLike],
    rows: Sequence[TrackLike],
    items: Sequence[GridItem],
    *,
    style: GridStyle | None = None,
    container: Rect | None = None,
) -> tuple[LayoutBox, ...]:
    """Return only the placed boxes for a grid pass."""
    return context.grid(
        columns, rows, items, style=style, container=container
    ).boxes


@dataclass(frozen=True)
class LayoutEngine:
    """Convenience engine wrapping a :class:`LayoutContext`."""

    context: LayoutContext = field(
        default_factory=lambda: LayoutContext(width=80, height=24)
    )

    @classmethod
    def from_terminal(
        cls,
        width: int,
        height: int,
        *,
        preferred_density: Density | str = Density.COMFORTABLE,
        policy: ResizePolicy | None = None,
    ) -> "LayoutEngine":
        """Build an engine for a terminal size and optional preferences."""
        return cls(
            context=LayoutContext(
                width=width,
                height=height,
                preferred_density=preferred_density,
                resize_policy=policy if policy is not None else ResizePolicy(),
            )
        )

    @property
    def width(self) -> int:
        return self.context.width

    @property
    def height(self) -> int:
        return self.context.height

    @property
    def container(self) -> Rect:
        return self.context.container

    @property
    def density(self) -> Density:
        return self.context.effective_density

    @property
    def size_class(self) -> SizeClass:
        return self.context.size_class

    @property
    def metrics(self) -> TerminalMetrics:
        return self.context.metrics

    def resize(
        self, previous_width: int, previous_height: int,
        width: int, height: int,
    ) -> tuple[ResizeEvent, "LayoutEngine"]:
        """Classify a resize and return an engine for the new size.

        Density, chrome metrics, and size classes update automatically from
        the new dimensions; the event carries the normalized transition.
        """
        event = self.context.classify_resize(
            previous_width, previous_height, width, height
        )
        normalized = event.current
        return event, LayoutEngine(self.context.with_size(
            normalized.width, normalized.height
        ))

    def flex(
        self,
        items: Sequence[FlexItem | Constraint],
        *,
        style: LayoutStyle | None = None,
        container: Rect | None = None,
        fit_sizes: Sequence[int] | None = None,
        cross_fit_sizes: Sequence[int] | None = None,
    ) -> FlexResult:
        return self.context.flex(
            items,
            style=style,
            container=container,
            fit_sizes=fit_sizes,
            cross_fit_sizes=cross_fit_sizes,
        )

    def grid(
        self,
        columns: Sequence[TrackLike],
        rows: Sequence[TrackLike],
        items: Sequence[GridItem],
        *,
        style: GridStyle | None = None,
        container: Rect | None = None,
    ) -> GridResult:
        return self.context.grid(
            columns, rows, items, style=style, container=container
        )

    def split(
        self, config: SplitConfig, *, container: Rect | None = None
    ) -> SplitGeometry:
        return self.context.split(config, container=container)

    def multi_split(
        self, config: MultiSplitConfig, *, container: Rect | None = None
    ) -> MultiSplitGeometry:
        return self.context.multi_split(config, container=container)

    def viewport(
        self,
        content_width: int,
        content_height: int,
        *,
        offset_x: int = 0,
        offset_y: int = 0,
    ) -> ScrollViewport:
        return self.context.viewport(
            content_width,
            content_height,
            offset_x=offset_x,
            offset_y=offset_y,
        )

    def scroll_region(
        self,
        frame: Rect,
        content_width: int,
        content_height: int,
        *,
        offset_x: int = 0,
        offset_y: int = 0,
    ) -> ScrollRegion:
        return self.context.scroll_region(
            frame,
            content_width,
            content_height,
            offset_x=offset_x,
            offset_y=offset_y,
        )
