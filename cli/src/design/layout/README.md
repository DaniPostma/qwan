# QWAN CLI Layout System (`design.layout`)

Pure-Python, stdlib-only layout engine for Textual/Rich screens and shell
components. All geometry is integer terminal cells and all operations are
immutable and deterministic. No colors, glyphs, or external services are
defined here.

## Modules

| Module | Responsibility |
|---|---|
| `geometry.py` | `Axis`/`Direction`, `Alignment`, `Justify`, `Size`, `Insets`, `Rect`, rounding, integer apportionment, alignment helper. |
| `constraints.py` | `Constraint` (`FIXED`, `FLEX`, `FIT` plus min/max), single-axis solver, justification spacing. |
| `style.py` | `LayoutStyle` (flex) and `GridStyle` (grid): direction, gaps, padding, border, alignment, box-model content rect. |
| `box.py` | Shared `LayoutBox(index, rect, constraint)` output. |
| `flex.py` | `FlexItem`, `solve_flex` for horizontal/vertical single-line flex. |
| `grid.py` | `GridTrack`, `GridItem`, `GridPlacement`, `solve_grid` with spans, auto-placement, gaps, alignment, aspect ratio. |
| `responsive.py` | `Breakpoint`, `ResponsiveRule`, `ResponsiveRules`, default width/height breakpoints, deterministic selection. |
| `split.py` | `SplitConfig`, `SplitGeometry`, drag-to-resize math, snapping, minimum scaling, multi-pane `split_rects`. |
| `viewport.py` | `ScrollViewport`, reveal/auto-scroll, coordinate mapping, scrollbar thumb math and inverse drag mapping. |
| `resize.py` | `ResizePolicy`, `ResizeEvent`, `ResizeSemantics`: density tiers, growth/shrink classification, anchored viewport resize, split ratio preservation. |
| `adapters.py` | Lazy Rich panel helper and duck-typed Textual style helpers. |
| `__init__.py` | Public exports. |

## Box model

`LayoutStyle` and `GridStyle` describe a border-box container. Borders are
removed first, then padding; the remaining rectangle is the content area.
Insets are non-negative `Insets(top, right, bottom, left)` and may be supplied
as an int, `(vertical, horizontal)`, or `(top, right, bottom, left)`. When
insets or gaps exceed the container they are compressed from the leading side
first and never produce negative sizes.

## Constraints

- `Constraint.fixed(n)` is rigid; a fixed value must already satisfy its bounds.
- `Constraint.flex(weight, min_size=..., max_size=...)` starts at
  `min_size` and grows by weight from leftover main-axis space. Capped items
  freeze and leftover cells are re-apportioned. Flex items never grow on a
  cross axis; a cross-axis `FLEX` fills available cross extent.
- `Constraint.fit(min_size=..., max_size=...)` uses measured content size
  (`FlexItem.fit_size`, `GridItem.fit_width`/`fit_height`, `GridTrack.fit_size`)
  clamped to bounds. When space is short, `FIT`/`FLEX` shrink toward
  `min_size` in proportion to excess; `FIXED` never shrinks.
- If lower bounds still exceed the container, `overflow` reports the excess
  and output boxes are clipped to the content rectangle.

### Deterministic rounding

`round_half_up(value)` rounds exact halves away from zero (no banker's
rounding). `distribute(total, weights)` uses floor shares plus largest
remainders, awarding ties to the lower index; results always sum exactly to
`total`. Midpoint centering uses floor division (`slack // 2`).

## Flex layout

```python
from design.layout import (
    Axis, Constraint, FlexItem, LayoutStyle, Rect, solve_flex,
)

container = Rect(0, 0, 80, 12)
style = LayoutStyle(
    direction=Axis.HORIZONTAL,
    gap=1,
    padding=(1, 2),          # vertical, horizontal
    border=1,
    align="center",
    justify="space-between",
)
items = [
    FlexItem(Constraint.fixed(12)),
    FlexItem(Constraint.flex(2, min_size=20, max_size=40)),
    FlexItem(Constraint.fit(), fit_size=10, aspect_ratio=2.0),
]
result = solve_flex(container, items, style)
for box in result.boxes:
    print(box.index, box.rect)
```

Semantics:

- Effective main gap is `min(gap, content_main // (n - 1))` for `n > 1`.
- Positive free space goes to `FLEX` items only. Remaining free space is
  distributed by `START`, `CENTER`, `END`, `SPACE_BETWEEN`, `SPACE_AROUND`,
  or `SPACE_EVENLY`; leftover remainder cells go to the earliest gaps.
- Cross-axis size: aspect ratio (`width / height`) derives cross size from
  the resolved main size; explicit cross constraint uses fixed/fit/fill;
  otherwise `STRETCH` fills cross extent or a non-stretch alignment uses
  `fit_cross`.
- `aspect_ratio` is width/height: horizontal main derives
  `round_half_up(width / ratio)`; vertical main derives
  `round_half_up(height * ratio)`. Aspect-locked items do not stretch.

## Grid layout

```python
from design.layout import (
    GridItem, GridStyle, GridTrack, Rect, solve_grid,
)

result = solve_grid(
    Rect(0, 0, 100, 30),
    columns=[GridTrack.fixed(12), GridTrack.flex(1), GridTrack.fit(8)],
    rows=[GridTrack.fit(3), GridTrack.flex(1, min_size=5)],
    items=[
        GridItem(row=0, column=0),
        GridItem(row=0, column=1, column_span=2, justify="center"),
        GridItem(column=0, row_span=2),   # auto row
        GridItem(),                       # row-major auto placement
    ],
    style=GridStyle.uniform(gap=1, padding=(1, 1), border=1),
)
```

- Tracks accept `GridTrack`, a bare `Constraint`, or an int (fixed).
- Column/row gaps are independent and compressed only if gaps alone exceed
  the content extent.
- Items with both row and column are reserved first; missing coordinates use
  deterministic first-fit row-major placement around reserved cells.
- Starts are clamped into the template and spans clamp to available tracks,
  which keeps responsive templates stable on small terminals. Explicit
  overlapping placements raise `LayoutError`; no-free-slot auto placement
  also raises.
- Each item is sized inside its cell. `None` constraint stretches when the
  effective alignment is `STRETCH`, otherwise uses fit size. `FLEX` on an item
  fills its cell up to its bounds. Aspect ratio resolves width first, then
  derives height with the height constraint applied as a clamp.
- Cells and boxes are clipped to the content rectangle.

## Responsive rules and breakpoints

`DEFAULT_WIDTH_BREAKPOINTS` defines `xs` (0-39), `sm` (40-79), `md`
(80-119), `lg` (120-159), `xl` (160+). `DEFAULT_HEIGHT_BREAKPOINTS` defines
`short` (0-11), `normal` (12-29), `tall` (30+). Bounds are inclusive; negative
queries clamp to zero.

```python
from design.layout import (
    Breakpoint, ResponsiveRule, ResponsiveRules, select_breakpoint,
)

rules = ResponsiveRules(
    rules=(
        ResponsiveRule(Breakpoint("narrow", max_width=59), value="stack"),
        ResponsiveRule(
            Breakpoint("wide", min_width=60, min_height=20, max_height=29),
            value="two-column",
        ),
    ),
    fallback="compact",
)
layout_kind = rules.resolve(width, height)   # fallback handles tiny sizes
```

Matching picks the highest rule priority, then breakpoint priority, then
greatest min width, greatest min height, then latest declaration. No match
returns `fallback`; if `fallback is None`, `LayoutError` is raised.

## Split panes and drag math

`SplitConfig(orientation, ratio, divider_size, first_min, second_min,
snap_points, snap_threshold)` persists user intent; `geometry(container)`
resolves rectangles. `HORIZONTAL` means left/right panes, `VERTICAL` means
top/bottom panes.

- Available extent = container extent - effective divider extent.
- Minimums scale proportionally (via `distribute`) when they cannot both fit.
- First pane target is `round_half_up(ratio * available)`, clamped to
  `[first_min, available - second_min]`; effective ratio is returned in
  `SplitGeometry.ratio`.
- `config.drag(container, delta)` adds the pointer delta to the current first
  pane extent and returns a new config. `resize_first(container, extent)`
  targets an absolute first-pane extent. Positive delta grows the first pane.
- Snap points are feasible ratios within `snap_threshold * available`
  (minimum one cell); nearest wins and ties go to the lower ratio.
- On container resize, call `geometry(new_container)` with the same config to
  preserve ratio and re-apply minimums.
- `split_rects(container, ratios, ...)` handles N panes and N-1 dividers; it
  clamps divider width so every pane/divider stays inside the container.

## Scroll regions and viewports

`ScrollViewport(viewport_width, viewport_height, content_width,
content_height, offset_x, offset_y)` normalizes offsets to
`[0, max(0, content - viewport)]` on construction.

- `visible_content_rect` is the content-space area visible in the viewport.
- `scroll_by`, `scroll_to`, `scroll_home`, `scroll_end`, and
  `page_by(x_pages=..., y_pages=...)` return new frames.
- `ensure_visible(rect, margin=..., reveal_x=..., reveal_y=...)` supports
  `AUTO` (only scroll when needed), `START`, `CENTER`, and `END`. Margin is
  capped so the target always has a feasible aligned position.
- `to_screen_rect` / `to_content_rect` convert and clip between spaces.
- `scrollbar_x()`/`scrollbar_y()` return `ScrollbarThumb` with start/size;
  `offset_for_thumb(...)` and `scroll_to_thumb_x/y(...)` invert thumb drags.

## Resize semantics

`ResizePolicy` normalizes minimum dimensions and classifies sizes into
`NORMAL`, `COMPACT`, or `MINIMAL` (width or height below compact/minimal
thresholds). `ResizeEvent.between(old, new)` reports `SAME`, `GROW`, `SHRINK`,
or `MIXED`.

`ResizeSemantics.resize_viewport` preserves content size by default, keeps
offsets clamped, and supports top/bottom and left/right anchors (for example
`BOTTOM_LEFT` keeps a log tail pinned when height shrinks).
`ResizeSemantics.resize_split` returns the same config when
`preserve_split_ratio` is true, otherwise resets to `reset_split_ratio`.
Callers then re-run `solve_flex`, `solve_grid`, or `SplitConfig.geometry` for
the new rectangle. When `ResizePolicy.density` reports `COMPACT`/`MINIMAL`,
select the responsive fallback/compact template; all solvers already clamp
or clip geometry so even a 0x0 or 1x1 rectangle yields valid, non-negative,
paint-safe boxes.

## Optional Rich/Textual adapters

- `to_rich_padding(insets_or_style)` returns `(top, right, bottom, left)`.
- `render_rich_panel(renderable, box=..., padding=..., title=...,
  border_style=..., box_style=...)` lazily imports `rich.panel.Panel` and
  raises `RuntimeError` when Rich is absent; it does not pick colors/glyphs.
- `textual_box_styles(box, relative_to=...)` returns `width`, `height`, and
  `offset` values; `apply_textual_box(widget, box, relative_to=...)` assigns
  them to a duck-typed `widget.styles`.
- `textual_padding(style)` returns the four-tuple accepted by Textual.

No third-party import occurs at package import time.

## Tiny-terminal fallback guarantees

- Widths/heights, container content rects, and layout boxes are never negative.
- Oversized gaps compress; oversized insets stay inside the source rect.
- Flex and grid boxes are clipped to the content rect and expose overflow.
- Grid spans/starts clamp to the template; empty templates with items raise
  only `LayoutError`.
- Split minimums scale down; dividers never escape the container.
- Scroll offsets clamp on construction and resize; reveal margin caps itself.
- Responsive rules and resize density always have explicit fallback paths.
