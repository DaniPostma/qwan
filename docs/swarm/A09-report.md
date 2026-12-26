# A09 Report — Run 4 Studio Layout Engine

Status: **authored / statically delivered** (no build, run, test, check, or
lint was performed per swarm rules).  This report supersedes the Run 3
training-spec report at this path.

Owned paths: `cli/src/studio/design/layout/` and `docs/swarm/A09-report.md`.
The older read-only `cli/src/design/layout/` package and all other agents'
paths were not modified.

## 1. Delivered Files

| Path | Contents |
|---|---|
| `cli/src/studio/design/layout/geometry.py` | `LayoutError`, `Axis`/`Direction`, `Alignment`, `Justify`, `round_half_up`, `clamp`, `clamp_float`, `distribute`/`apportion`, `Insets`, `as_insets`, `Size`, `Rect`, `aligned_rect` |
| `cli/src/studio/design/layout/constraints.py` | `ConstraintMode`, `Constraint` (`fixed`/`flex`/`fit` + min/max), `AxisSolution`, `solve_constraints`, `justify_spacing` |
| `cli/src/studio/design/layout/style.py` | `LayoutStyle`, `GridStyle` with border-first/padding-second box model |
| `cli/src/studio/design/layout/box.py` | `LayoutBox` shared solver output |
| `cli/src/studio/design/layout/density.py` | `Density`, `scale_cells`, `DensityMetrics`, `DENSITY_METRICS`, `density_metrics`, `adaptive_density`, `layout_style`, `grid_style`, `TerminalMetrics`, `terminal_metrics` |
| `cli/src/studio/design/layout/responsive.py` | `Breakpoint`, default width/height + Studio width tables, `select_breakpoint`, `SizeClass`, `classify_size`, `ResponsiveRule`, `ResponsiveRules` |
| `cli/src/studio/design/layout/flex.py` | `FlexItem`, `FlexResult`, `solve_flex` |
| `cli/src/studio/design/layout/grid.py` | `GridTrack`, `GridItem`, `GridPlacement`, `GridResult`, `solve_grid` |
| `cli/src/studio/design/layout/split.py` | `SplitSide`, `SplitGeometry`, `SplitConfig`, `MultiSplitGeometry`, `MultiSplitConfig`, `split_rects`, `multi_split` |
| `cli/src/studio/design/layout/viewport.py` | `Reveal`, `ViewportAnchor`, `ScrollbarThumb`, `ScrollbarGeometry`, `scroll_thumb`, `offset_for_thumb`, `thumb_start_for_offset`, `offset_after_thumb_drag`, `scrollbar_geometry`, `ScrollViewport`, `ScrollRegion` |
| `cli/src/studio/design/layout/resize.py` | `ResizeKind`, `LayoutDensity`, `ResizeAnchor`, `ResizePolicy`, `ResizeEvent`, `ResizeSemantics`, `classify_resize` |
| `cli/src/studio/design/layout/adapters.py` | `rich_available`, `textual_available`, `to_rich_padding`/`rich_padding`, `textual_padding`, `textual_box_styles`, `textual_offset`, `textual_size`, `apply_textual_box`, `textual_region_styles`, `apply_textual_region`, `textual_split_styles`, `render_rich_panel` |
| `cli/src/studio/design/layout/engine.py` | `LayoutContext`, `LayoutEngine`, `pack_flex`, `pack_grid` |
| `cli/src/studio/design/layout/__init__.py` | Re-exports all public classes/functions/constants |
| `cli/src/studio/design/layout/README.md` | Module map, algorithms, usage sketch, limitations, integration notes |

All code is Python 3.10+ compatible (`from __future__ import annotations`,
`class X(str, Enum)`) and uses only the standard library.  No external AI,
hosted API, model inference, or third-party import exists.  Rich/Textual are
optional and loaded or duck-typed only inside adapter helpers.

## 2. Algorithms and Guarantees

### Geometry and rounding
- Coordinates are integer terminal cells; `x`/`y` may be negative in content
  space, widths/heights are validated non-negative.
- `round_half_up` rounds exact halves away from zero for parity-independent
  odd splits.
- `distribute(total, weights)` uses exact `fractions.Fraction` floors plus
  largest remainders; ties go to lower index, all-zero weights divide equally,
  outputs sum exactly to `total`.
- `Rect.inset` compresses oversized insets left/top-first then right/bottom;
  results never have negative extents or escape the source rectangle.

### Constraint solver and min/max sizing
- `Constraint.fixed` requires value inside bounds; `flex` requires positive
  weight and starts at `min_size`; `fit` starts at measured content clamped.
- Positive free space grows only `FLEX` items by weight, freezing items that
  hit `max_size` and re-apportioning leftovers.
- Negative free space shrinks `FIT`/`FLEX` toward `min_size` proportionally to
  excess; `FIXED` never shrinks.  Minimums are never violated; residual excess
  is reported as `overflow`.
- `justify_spacing` returns leading + per-gap cells for all `Justify` modes
  with deterministic remainder placement.

### Flex and grid
- **Flex** is single-line: border then padding removed, gap compressed on
  tiny containers, main sizes solved by constraints, free space justified,
  cross sizing via explicit constraints/fit/`STRETCH`/`aspect_ratio`, and all
  boxes clipped to the content rectangle.
- **Grid** solves column and row tracks independently through the same
  constraint solver, supports explicit placement and deterministic row-major
  auto-placement, rejects overlapping explicit placements, clamps spans and
  out-of-range starts into the template, and sizes/aligns items in cells.

### Split panes
- Two-pane `SplitConfig` stores persistent intent: orientation, ratio,
  divider size, per-side minimums, snap points/threshold, collapse side/size
  and collapsibility flags.
- Geometry is pure over config + container; container resizes preserve the
  stored ratio and re-apply minimums. Collapse reduces one side to its
  `collapsed_size` (0 or rail) while the other fills available space; expand
  restores the stored ratio.
- Drag/resize clamps to minimums, snaps to the nearest feasible snap point
  within `snap_threshold` of the axis extent, and dragging away from a
  collapsed side expands it. Dragging toward a collapsed side is a no-op.
- `MultiSplitConfig` generalizes to N panes with N-1 dividers, per-pane
  minimums, collapse extents, boundary dragging, and proportional scaling of
  minimums when their sum exceeds available space.

### Scroll regions, reveal, scrollbars, anchoring
- `ScrollViewport` normalizes offsets into `[0, max_offset]` on construction,
  including zero-sized viewports and content smaller than viewport.
- `ensure_visible`/`reveal` supports `AUTO`, `START`, `CENTER`, `END` per axis
  with margins capped so targets remain feasible; oversized targets align
  their leading edge.
- Content↔viewport mapping clips to both source and destination frames.
- Scrollbar thumb size is `track^2 / content` with minimum thumb, thumb start
  maps offset over remaining travel, and inverse/drag helpers return clamped
  offsets.
- `ScrollViewport.resize`/`ScrollRegion.resize` support top-left, top-right,
  bottom-left, bottom-right anchors preserving distance from the anchored
  scroll limit, keeping a log tail or prompt pinned across terminal resizes.

### Density, responsive rules, resize semantics
- Density variants scale base cells 0.75x (compact), 1.0x (comfortable),
  1.25x (spacious) with half-up rounding and minimum 1 for positive cells.
  Metrics cover padding, gaps, control/input/button/row heights, table
  header, modal, toast, and scrollbar widths.
- `adaptive_density` clamps preferences: `<60x16` compact, `<80x20` cap
  compact, `<120x30` cap comfortable, spacious requires `>=120x30`.
- `terminal_metrics` derives paint-safe chrome suggestions (gutter, header,
  breadcrumbs, status, hints, sidebar/context/palette/modal/toast extents)
  that never exceed terminal dimensions.
- Breakpoints match inclusive width/height ranges; rule selection key is
  rule priority, breakpoint priority, min width, min height, declaration
  order, with optional fallback for tiny/unusual terminals.
- `SizeClass` maps width to narrow/compact/standard/comfortable/wide and
  height to short/normal/tall, with compact/short/wide/single-pane/three-pane
  and too-small flags.
- `ResizePolicy` normalizes minimums and classifies `SAME`/`GROW`/`SHRINK`/
  `MIXED`; `ResizeEvent` adds size class, density, and flags;
  `ResizeSemantics` resizes scroll viewports/regions with anchor semantics
  and preserves or resets split ratios.

### Optional adapters and engine facade
- `LayoutContext` bundles terminal size, preferred/effective density,
  responsive class, chrome metrics, style builders, solvers, split/scroll
  helpers, and resize classification.
- `LayoutEngine` adds stateful resize transition convenience returning the
  event plus a new engine, while delegating to pure solvers.
- Rich is imported lazily only in `render_rich_panel` with a clear
  `RuntimeError` when missing.  Textual helpers are duck-typed dict/style
  writers and never import Textual.

## 3. Tiny-Terminal Safety

Non-negative extents are maintained end to end: oversized borders/padding,
gaps, minimums, diviser sizes, spans, snap points, and final boxes are
clamped deterministically.  Zero-sized containers and content yield zero-size
boxes/cells rather than negative geometry.  Scroll offsets and thumbs clamp to
valid tracks with a minimum thumb.

## 4. Commits

Run 4 A09 layout commits (15 implementation/docs commits plus this report):

1. `a25847f` — A09: add studio layout geometry primitives
2. `dd9d648` — A09: add constraint solver and min/max sizing
3. `ab11649` — A09: add box-model flex and grid styles
4. `2fc0baf` — A09: add shared layout box result model
5. `8bde79a` — A09: add density metrics and terminal chrome suggestions
6. `311d1b4` — A09: add responsive breakpoints rules and size classes
7. `7ccb758` — A09: implement single-line flex layout solver
8. `053d2ae` — A09: implement grid layout with spans and auto placement
9. `f227d5d` — A09: add split-pane geometry collapse snapping and multi-pane
10. `f72b6c3` — A09: add scroll viewports reveal scrollbars and anchoring
11. `15cb1e4` — A09: add resize classification and reflow semantics
12. `cd7cd64` — A09: add lazy Rich and Textual layout adapters
13. `1f5dcc9` — A09: add layout context and engine facade
14. `42a4b0f` — A09: export public layout engine API
15. `a11695f` — A09: document layout engine APIs algorithms and limits
16. This report — A09: add Run 4 layout engine report

## 5. Integration Notes and Limitations

- **Namespace packaging:** `cli/src/studio/` and `cli/src/studio/design/` have
  no `__init__.py` in this snapshot.  The new package is importable under a
  namespace-package layout as `studio.design.layout`; top-level package
  initialization is outside A09's owned path and may be added by the package
  integrator.
- **Old package untouched:** `cli/src/design/layout/` is the prior Run 2 layout
  package.  Existing Studio views still referencing it must migrate imports to
  `studio.design.layout` in a later integration change outside owned paths.
- **Design spec absent:** `docs/spec/studio-design.md` was not present when
  authoring; implementation was built defensively from
  `docs/spec/cli-stack.md`, `docs/spec/cli-theme.md`,
  `cli/src/design/tokens/`, `studio/src/design/tokens.css`, and existing
  `cli/src/studio/shell/layout.py`.  Breakpoint/density values are explicit
  defaults in `responsive.py`/`density.py` and can be tuned if a Studio design
  spec later fixes different tables.
- **Flex is single-line:** no wrapping or multi-line flex is implemented.
- **Integer cells only:** sub-cell/fractional geometry is not represented.
- **No execution verification:** per rules, no Python interpreter, compile,
  pytest, lint, or build was run; all files were authored and reviewed
  statically.
