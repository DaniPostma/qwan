# Studio Layout Engine (`studio.design.layout`)

Pure-Python 3.10+ stdlib layout engine for terminal UIs.  Every solver is a
pure function over immutable dataclasses using integer terminal-cell geometry.
No third-party package is imported at module load time; Rich and Textual
adapter helpers are optional and lazily imported/duck-typed.

## Modules

| Module | Contents |
|---|---|
| `geometry.py` | `Rect`, `Size`, `Insets`, `Axis`, `Alignment`, `Justify`, `round_half_up`, `distribute`/`apportion`, `aligned_rect` |
| `constraints.py` | `Constraint` (`fixed`/`flex`/`fit` with min/max), `ConstraintMode`, `solve_constraints`, `justify_spacing`, `AxisSolution` |
| `style.py` | `LayoutStyle` (flex, border+padding box model), `GridStyle` |
| `box.py` | `LayoutBox` (index, clipped rect, source constraint) |
| `density.py` | `Density` compact/comfortable/spacious, `DensityMetrics`, `scale_cells`, `adaptive_density`, `layout_style`, `grid_style`, `TerminalMetrics`, `terminal_metrics` |
| `responsive.py` | `Breakpoint`, width/height tables, `select_breakpoint`, `SizeClass`/`classify_size`, `ResponsiveRule`, `ResponsiveRules` |
| `flex.py` | `FlexItem`, `FlexResult`, `solve_flex` |
| `grid.py` | `GridTrack`, `GridItem`, `GridPlacement`, `GridResult`, `solve_grid` |
| `split.py` | `SplitConfig`/`SplitGeometry` (2 panes), `MultiSplitConfig`/`MultiSplitGeometry` (N panes), `split_rects`, `multi_split` |
| `viewport.py` | `ScrollViewport`, `ScrollRegion`, `Reveal`, `ViewportAnchor`, `ScrollbarThumb`, `ScrollbarGeometry`, scrollbar math helpers |
| `resize.py` | `ResizeKind`, `LayoutDensity`, `ResizeAnchor`, `ResizePolicy`, `ResizeEvent`, `ResizeSemantics`, `classify_resize` |
| `adapters.py` | Lazy optional Rich (`render_rich_panel`, `rich_available`) and duck-typed Textual style helpers |
| `engine.py` | `LayoutContext`, `LayoutEngine`, `pack_flex`, `pack_grid` convenience facade |

All public names are re-exported from `studio.design.layout`.

## Algorithms and Guarantees

- **Exact rounding and apportionment.** `distribute(total, weights)` uses
  `fractions.Fraction` floors plus largest remainders; remainder ties go to
  the lower index, all-zero weights divide equally, and shares sum exactly to
  `total`. `round_half_up` rounds exact halves away from zero, avoiding
  bank-derived parity differences between odd splits.
- **Constraint solver.** `FIXED` stays rigid, `FLEX` starts at `min_size` and
  grows by `weight` up to `max_size` with capped items frozen and leftovers
  re-apportioned, `FIT` starts at its measured size clamped to bounds. When
  space is negative, `FIT`/`FLEX` shrink toward `min_size` proportionally to
  excess while `FIXED` never shrinks. Any residual excess is reported as
  `overflow`; minimums are never violated.
- **Flex.** Single-line layout along `Axis.HORIZONTAL` or `VERTICAL`. Border
  and padding are removed first, gaps compress on tiny containers, main sizes
  come from `solve_constraints`, free space is justified (`start`, `center`,
  `end`, `space-between`, `space-around`, `space-evenly`), and cross sizes
  honor explicit constraints, fit sizes, `STRETCH`, or `aspect_ratio`.
  Returned boxes are clipped to the content rectangle.
- **Grid.** Columns and rows are solved independently via the same constraint
  solver with explicit fit sizes. Items support row/column start, spans,
  explicit overlap rejection, and deterministic row-major auto-placement.
  Spans and out-of-range starts clamp into the template. Item width/height can
  be fixed, filled (`FLEX`), fit or stretch, with optional aspect ratio.
- **Split panes.** `SplitConfig` stores persistent user intent: orientation,
  ratio, divider size, minimums, snap points/threshold, collapse side/size.
  `geometry(container)` recomputes pure geometry, preserving ratio across
  container resize and collapse/expand. `drag`/`resize_first` clamp to
  minimums, snap to the nearest feasible snap point within threshold, and
  dragging away from a collapsed side expands it. `MultiSplitConfig`
  generalizes to N panes with N-1 dividers, per-pane collapse extents,
  boundary dragging, and proportional minimum scaling when minimums cannot fit.
- **Scrolling.** `ScrollViewport` normalizes offsets into
  `[0, max_offset]` on construction. `ensure_visible`/`reveal` reveals content
  rectangles with capped margins and `auto`/`start`/`center`/`end` modes.
  Content/viewport coordinate mapping clips to both frames. Scrollbar thumbs
  use `track^2 / content` sizing with a minimum thumb, thumb-to-offset and
  offset-to-thumb mappings, and thumb-drag helpers. Resize anchoring
  (`TOP_LEFT`, `TOP_RIGHT`, `BOTTOM_LEFT`, `BOTTOM_RIGHT`) preserves distance
  from the anchored scroll limit so log tails and prompts stay pinned.
  `ScrollRegion` attaches the same behavior to a screen-space frame.
- **Density.** Compact scales base cells by 0.75, comfortable by 1.0, and
  spacious by 1.25 with half-up rounding (positive cells stay at least 1).
  `adaptive_density` clamps preferences to terminal-safe tiers:
  narrow/short (<60x16) forces compact, <80x20 caps compact, <120x30 caps
  comfortable, and spacious needs at least 120x30. `terminal_metrics` returns
  paint-safe chrome extents that never exceed the terminal.
- **Responsive rules.** Breakpoints use inclusive bounds and match on both
  width and height. Rule selection is deterministic by rule priority,
  breakpoint priority, greatest minimum width, greatest minimum height, then
  declaration order; optional fallback handles tiny terminals. `SizeClass`
  exposes width classes `narrow`/`compact`/`standard`/`comfortable`/`wide` and
  height classes `short`/`normal`/`tall`.
- **Resize semantics.** `ResizePolicy` normalizes minimum viewport dimensions
  and classifies size transitions as `same`, `grow`, `shrink`, or `mixed`.
  `ResizeEvent` adds size class, density, and compact/short/wide/too-small
  flags. `ResizeSemantics` resizes scroll viewports/regions with anchor
  semantics and optionally preserves or resets split ratios.
- **Tiny terminals.** Geometry uses non-negative widths/heights, clamps insets,
  gaps, minimums, spans, and final boxes so results are paint-safe.

## Optional Rich/Textual Adapters

- `rich_available()` / `textual_available()` use
  `importlib.util.find_spec` and never import either package.
- `render_rich_panel` lazily imports `rich.panel.Panel` and converts insets to
  Rich's `(top, right, bottom, left)` padding order.
- `textual_box_styles`, `textual_offset`, `textual_size`,
  `apply_textual_box`, `textual_region_styles`, `apply_textual_region`, and
  `textual_split_styles` produce plain dicts or set `.styles.width`,
  `.styles.height`, and `.styles.offset` on duck-typed widgets. No theme,
  color, or glyph choices are made by the adapters.

## Usage Sketch

```python
from studio.design.layout import (
    Constraint, FlexItem, LayoutContext, SplitConfig, SplitSide,
)

ctx = LayoutContext(width=100, height=30)
result = ctx.flex(
    [
        FlexItem(Constraint.fixed(24)),
        FlexItem(Constraint.flex(1, min_size=20)),
    ],
    style=ctx.flex_style(direction="horizontal"),
)
for box in result.boxes:
    print(box.rect)

split = SplitConfig(first_min=20, second_min=20, snap_points=(0.5,))
dragged = split.drag(ctx.container, 8)
collapsed = dragged.collapse(SplitSide.SECOND, size=0)
geometry = collapsed.geometry(ctx.container)
```

## Limitations / Integration Notes

- Flex layout is intentionally single-line; there is no wrapping or multi-line
  flex yet.
- The package lives at `cli/src/studio/design/layout/`. It does not modify the
  older read-only `cli/src/design/layout/` package; existing Studio views must
  update imports to `studio.design.layout` when integrating.
- `cli/src/studio/` and `cli/src/studio/design/` have no `__init__.py` in this
  repository snapshot; imports rely on namespace-package resolution (or a
  later package-top-level integration outside this owned path).
- Geometry is cell-integer only; sub-cell fractional coordinates are not
  represented.
- No build, lint, or test execution accompanied authoring; behavior is
  specified and implemented statically.
