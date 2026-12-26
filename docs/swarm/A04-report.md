# A04 Report — Run 2 Design Layout Engine

## Scope and files

Owned path: `cli/src/design/layout/` (plus this report). Python 3.10+,
standard library only; Rich/Textual are optional and imported lazily. No
compile, build, run, test, check, lint, or git command was executed per swarm
rules; verification was by inspection.

| File | Contents |
|---|---|
| `geometry.py` | `Axis`/`Direction`, `Alignment`, `Justify`, `LayoutError`, `Insets`, `Size`, `Rect`, `as_insets`, `aligned_rect`, deterministic `round_half_up`, `clamp`, `clamp_float`, largest-remainder `distribute`. |
| `constraints.py` | `ConstraintMode`, frozen `Constraint` (`fixed`/`flex`/`fit` factories + `min_size`/`max_size`), `solve_constraints` single-axis solver, `AxisSolution`, `justify_spacing`. |
| `style.py` | `LayoutStyle` (flex direction, gap, padding, border, align, justify) and `GridStyle` (row/column gaps, padding, border, item alignment), with border→padding→content box-model helpers. |
| `box.py` | Shared frozen `LayoutBox(index, rect, constraint)` output. |
| `flex.py` | `FlexItem`, `FlexResult`, `solve_flex` for horizontal/vertical single-line flex with gaps, insets, alignment, justification, aspect ratio, overflow reporting, clipping. |
| `grid.py` | `GridTrack`, `GridItem`, `GridPlacement`, `GridResult`, `solve_grid`: fixed/flex/fit tracks, spans, row-major auto-placement around reserved cells, independent gaps, in-cell sizing/alignment, aspect ratio, overflow reporting. |
| `responsive.py` | `Breakpoint`, `ResponsiveRule[T]`, `ResponsiveRules[T]`, `select_breakpoint`, `DEFAULT_WIDTH_BREAKPOINTS` (xs/sm/md/lg/xl), `DEFAULT_HEIGHT_BREAKPOINTS` (short/normal/tall), deterministic priority selection with fallback. |
| `split.py` | `SplitConfig`, `SplitGeometry`, `hit_divider`, `drag`, `resize_first`, `with_ratio`, minimum scaling, snapping, and multi-pane `split_rects`. |
| `viewport.py` | `ScrollViewport`, `Reveal`, `ScrollbarThumb`, `scroll_thumb`, `offset_for_thumb`: normalized offsets, scroll/page operations, `ensure_visible`, coordinate mapping, inverse scrollbar drag mapping. |
| `resize.py` | `ResizePolicy`, `ResizeEvent`, `ResizeKind`, `LayoutDensity`, `ResizeAnchor`, `ResizeSemantics`: density tiers, resize classification, anchored viewport resize, split ratio preservation/reset. |
| `adapters.py` | `to_rich_padding`, lazy `render_rich_panel`, duck-typed `textual_box_styles`, `apply_textual_box`, `textual_padding`. |
| `__init__.py` | Public exports (`__all__`). |
| `README.md` | Tests-free design/usage documentation, formulas, examples, fallback guarantees. |

## Public contracts

### Geometry, rounding, apportionment

- Coordinates are integer terminal cells; `Rect.x`/`y` may be negative in
  content space, widths/heights are always `>= 0`. `Rect.inset` never escapes
  its source rectangle; `intersect`, `contains`, `contains_rect`, `overlaps`,
  `translate`, `clamp_to` are supported.
- `round_half_up` rounds exact halves away from zero (no banker's rounding).
  Center alignment uses `slack // 2`; `distribute(total, weights)` uses floor
  shares plus largest remainders with ties to the lower index and always sums
  exactly to `total`.
- `Insets` accepts int, `(vertical, horizontal)`, or `(top, right, bottom,
  left)` through `as_insets`; `LayoutStyle`/`GridStyle` normalize padding and
  border into `Insets`.

### Constraint model and solver

- `Constraint.fixed(n, min_size=0, max_size=...)`: rigid; `n` must lie within
  bounds. `Constraint.flex(weight, min_size=..., max_size=...)`: starts at
  `min_size`, grows by weight, freezes at `max_size`, re-apportions leftover.
  `Constraint.fit(min_size=..., max_size=...)`: natural size is measured fit
  size clamped to bounds; shrinks toward `min_size` when over-subscribed.
- `solve_constraints(available, constraints, fit_sizes=None)` is shared by
  flex and grid. Positive space grows only `FLEX`; deficit shrinks
  `FIT`/`FLEX` in proportion to excess over min; `FIXED` never shrinks.
  Stubborn overflow is returned in `AxisSolution.overflow` and callers clip
  boxes to the content rect.

### Flex

- `solve_flex(container, items, style=None, *, fit_sizes=None,
  cross_fit_sizes=None)` accepts `FlexItem` or bare main-axis `Constraint`.
- Content is border-box minus border then padding. Effective main gap is
  `min(gap, content_main // (n - 1))` for `n > 1`.
- Main sizes come from `solve_constraints`; free space is distributed with
  `START`, `CENTER`, `END`, `SPACE_BETWEEN`, `SPACE_AROUND`, `SPACE_EVENLY`
  (`justify_spacing`).
- Cross sizing: explicit `cross` constraint (fixed = fixed, fit = fit size,
  flex = fill cross extent); otherwise `align=STRETCH` fills, non-stretch uses
  `fit_cross`. `aspect_ratio` is width/height and overrides cross sizing
  (clamped by cross bounds, never stretched): horizontal main derives
  `round_half_up(width / ratio)`, vertical main derives
  `round_half_up(height * ratio)`.
- `FlexResult` exposes container, content rect, axis, boxes, pre-clip main
  sizes, effective gap, free space, and main overflow.

### Grid

- `solve_grid(container, columns, rows, items, style=None)` accepts
  `GridTrack`, bare `Constraint`, or int (fixed) tracks. `GridTrack.fixed`,
  `.flex`, `.fit(size=...)` are provided.
- Column and row gaps are independent and compressed only when the gaps alone
  exceed the content extent. Tracks are solved via `solve_constraints`.
- Explicit `(row, column)` placements are reserved first; missing coordinates
  are auto-placed deterministically first-fit row-major around reserved cells.
  Out-of-range starts/spans clamp to the template (responsive fallback);
  explicit overlaps and no-slot auto placement raise `LayoutError`.
- `GridItem` supports spans, width/height constraints, fit sizes, per-item
  `justify`/`align` overrides, and `aspect_ratio` (width resolved first, height
  derived then clamped by height bounds; `FLEX` item constraint fills its
  cell).
- `GridResult` exposes column/row sizes, `GridPlacement` cells, boxes, both
  effective gaps, and per-axis overflow; cells/boxes are clipped to content.

### Responsive rules

- `Breakpoint(name, min_width=0, min_height=0, max_width=None,
  max_height=None, priority=0)` matches inclusive width/height ranges;
  negative query dimensions clamp to zero.
- Default width classes: xs 0–39, sm 40–79, md 80–119, lg 120–159, xl 160+.
  Default height classes: short 0–11, normal 12–29, tall 30+.
- `select_breakpoint` and `ResponsiveRules.resolve_with_rule` pick by
  (rule priority, breakpoint priority, min width, min height, declaration
  order). `ResponsiveRules` uses `fallback` when nothing matches (or raises
  `LayoutError` when fallback is unset). Rules are generic over payload T.

### Split panes and drag math

- `SplitConfig(orientation, ratio, divider_size=1, first_min=0, second_min=0,
  snap_points=(), snap_threshold=0.02)` validates ratio/snap points in
  `[0, 1]`. `HORIZONTAL` = left/right, `VERTICAL` = top/bottom.
- Available extent = container extent − effective divider extent. Minimums
  scale proportionally via `distribute` when they cannot both fit. First
  extent = `clamp(round_half_up(ratio * available), first_min, available -
  second_min)`; divider and second pane fill the rest.
- `resize_first(container, first_extent)` clamps, applies nearest-feasible
  snapping within `max(1, round_half_up(threshold * available))` cells (ties
  lower ratio), and stores the resulting ratio; no space returns config
  unchanged. `drag(container, delta)` adds delta to current first extent.
  Positive delta grows the first pane. Resizing the container preserves the
  config ratio via `geometry(new_container)`.
- `split_rects` supports N panes/N−1 dividers, normalizes ratios, honors
  scaled minimums, and keeps every pane/divider inside the container.

### Scroll regions and viewports

- `ScrollViewport` validates non-negative dimensions and clamps offsets to
  `[0, max(0, content - viewport)]` in `__post_init__`.
- Exposes `viewport_rect`, `content_rect`, `visible_content_rect`,
  `max_offset_x/y`, `can_scroll_x/y`, `at_home`, `at_end`.
- `scroll_by`, `scroll_to`, `scroll_home`, `scroll_end`, and
  `page_by(x_pages=..., y_pages=...)` return new frames.
- `ensure_visible(rect, margin=0, reveal_x=AUTO, reveal_y=AUTO)` supports
  AUTO/START/CENTER/END with capped effective margin; oversized targets align
  their leading edge in AUTO.
- `to_screen_rect`/`to_content_rect` translate and clip between spaces.
- `scrollbar_x/y()` and `scroll_thumb` compute thumb start/size with min thumb
  size; `offset_for_thumb` and `scroll_to_thumb_x/y` invert thumb dragging.

### Resize semantics

- `ResizePolicy` normalizes sizes to at least min dimensions, classifies
  NORMAL/COMPACT/MINIMAL by width or height thresholds, and classifies
  old→new transitions as `SAME`, `GROW`, `SHRINK`, or `MIXED`.
- `ResizeEvent.between(previous, current, policy=None)` creates normalized
  events.
- `ResizeSemantics` holds policy, `scroll_anchor`
  (TOP/BOTTOM × LEFT/RIGHT), `preserve_split_ratio`, `reset_split_ratio`.
  `resize_viewport(viewport, new_size, content=None)` preserves content size
  by default, clamps offsets, and keeps right/bottom distances from scroll
  limits for right/bottom anchors. `resize_split(split, container)` returns
  the same config when preserving ratios, otherwise resets the ratio.
  Reflow is caller-driven by re-running solvers/geometry on the new rect.

### Optional adapters

- `to_rich_padding` accepts insets/style and returns Rich order
  `(top, right, bottom, left)`.
- `render_rich_panel` lazily imports `rich.panel.Panel`; absent Rich raises
  `RuntimeError`. It forwards width/height from a box when positive and
  passes optional title/border_style/box_style only when supplied (no
  hardcoded colors/glyphs).
- `textual_box_styles` returns width/height/offset (optionally relative to a
  parent rect); `apply_textual_box` assigns them to a duck-typed
  `widget.styles`; `textual_padding` returns a four-tuple. No Textual import
  is needed.

## Tiny-terminal fallback guarantees

- No negative width/height in Rect, Size, content rects, split geometry, or
  layout boxes.
- Insets larger than the container are absorbed leading-side first and stay
  inside the source rect; gaps compress when gaps alone exceed the extent.
- Flex/grid boxes are clipped to the content rectangle with overflow counts;
  grid spans/starts clamp to the template.
- Split minimums scale proportionally; divider extent is capped; all panes
  and dividers stay inside the container (including `split_rects`).
- Viewport offsets always clamp; reveal margin caps itself; scrollbar thumb
  clamps to track travel.
- Responsive rules have explicit fallback; resize density exposes
  COMPACT/MINIMAL so shell/widget callers can swap templates.

## Integration notes

- **A02 tokens / A07 themes / A08 glyphs:** layout never encodes color or
  glyph choices. Shell widgets pass token-derived styles to Rich/Textual
  adapters or theme widgets separately.
- **A03 widgets / A09–A14 shell:** use `solve_flex`/`solve_grid` to obtain
  `LayoutBox.rect` inside the terminal content rect; use `LayoutStyle`/
  `GridStyle` for border/padding/gap; call `ScrollViewport.ensure_visible` for
  selection/keyboard reveal and `scrollbar_y`/`scroll_to_thumb_y` for
  draggable scrollbars.
- **A18 train TUI / A30–A34 studio views:** use `SplitConfig` for resizable
  panes (`drag` on pointer motion, `geometry` on resize), and
  `ResizeSemantics` + `ResponsiveRules` on `Resize` events to choose
  COMPACT/MINIMAL templates. Split ratios persist because configs are
  immutable values.
- **A15/A18 progress and logs:** `ResizeSemantics(scroll_anchor=BOTTOM_LEFT)`
  keeps a log tail pinned when height shrinks; grid/stretch layouts reflow
  automatically on the new rect.

## Open items / assumptions

- `docs/spec/cli-stack.md` and `cli-stack`-specific API conventions were not
  present in the workspace at authoring time; module layout follows the Run 2
  claim (`cli/src/design/layout/`) and stdlib-only pure Python, with optional
  adapters isolated in `adapters.py`.
- Flex wrapping and CSS-style `flex-basis`/`order` are intentionally out of
  scope for this single-line solver; nested flex containers cover wrapping
  needs by composing rows.
- No test files were authored/run per swarm rules; integration/CI is the
  first execution pass.
