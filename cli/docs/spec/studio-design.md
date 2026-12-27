# QWAN Studio Design Specification

**Owner:** A04 (consolidated design architect/spec; supersedes the A07 draft header)  
**Status:** normative  
**Path:** `cli/docs/spec/studio-design.md`  
**Version:** 2.0  
**Scope:** Every Studio surface — browser, Textual TUI, and plain/16-colour
terminal fallback — lives inside `cli/src/studio/` and consumes the tokens in
`cli/src/studio/design/tokens/`. This document is the executable checklist for
the Studio visual bar.

## 1. Design Principles (the three fuses)

- **Anthropic — warmth and clarity:** clean, warm, minimal; generous spacing;
  thoughtful typography; plain language; calm hierarchy before decoration.
- **NVIDIA — technical density and speed:** technical, dense, data-rich, sharp,
  confident language; data-first layouts; live values over static prose;
  unmistakable signal for model/retrieval runtime state.
- **Google — material structure and access:** material, card-based, clean,
  accessible, structured layout; predictable focus, motion, and elevation;
  every interactive control works with pointer, keyboard, and screen reader
  semantics.

> The goal is to fuse the three into a product that feels simultaneously warm,
> data-rich, and material-polished: the **QWAN Studio** — a retrieval-first
> neural retrieval workbench, not a generic dashboard.

### 1.1 Non-negotiable behaviour

1. **Retrieval is the hero.** The default view shows the neural retrieval
   network and its live state; retrieval categories (neural, trace, graph,
   index) use the shared category tokens everywhere.
2. **Density with air.** Data tables, sparklines, and metrics are dense, but
   panels breathe on the 4/8/16/24/32 grid and never touch the viewport edge.
3. **Every screen has a shape.** Header (title + context), body (primary work
   surface + optional context pane), footer (status bar + key hints). No blank
   slates; an empty state always offers a next action.
4. **Honest state.** Loading, empty, degraded, and error states are distinct
   and always explain *what is happening* and *what the user can do next*.
   Unavailable data is never rendered as a plausible zero.
5. **Local-first and self-contained.** No remote assets, fonts, telemetry, or
   hosted model calls. All visuals resolve from local tokens and glyphs.
6. **Accessible by construction.** Contrast, focus rings, keyboard parity,
   reduced motion, colour-blind-safe meaning, and ASCII fallbacks are token
   defaults, not per-screen fixes.
7. **One vocabulary.** Views and widgets never hard-code hex colours, pixel
   spacing, durations, or glyphs; they resolve semantic tokens through
   `studio.design.tokens`.

### 1.2 Voice and language

- Sentence case for titles, labels, buttons, and hints. Uppercase is reserved
  for short eyebrow labels and table headers (tracked out by the type token).
- Verbs first: “Run retrieval”, “Inspect index”, “Fix config”; avoid “Submit”.
- Errors name the problem, the cause when known, and the fix. Never ship
  “error: failed” or “Something went wrong”.
- Numbers carry units and alignment: metrics are tabular/monospaced, right
  aligned in tables, with units rendered in the secondary tone.
- Commands and identifiers use `code`/`code_inline` roles; keyboard chords use
  `keycap` chips.

### 1.3 Design-token authority

`cli/src/studio/design/tokens/` is the single source of truth for visual
constants. This spec may name token roles; implementation values live in the
package and are exported as CSS custom properties (`--qw-*`), Textual
variables (`$qwan-*`), Rich styles, and JSON snapshots.

## 2. Token taxonomy

Tokens are layered: **raw values → semantic roles → component states →
exports**. Source code consumes semantic roles (or exported variables), never
raw values or literals.

### 2.1 Categories

| Token category | Description | Canonical examples |
|----------------|-------------|--------------------|
| **semantic colours** | Named for meaning, not raw hex; every theme defines the complete `SEMANTIC_TOKENS` set. | `color.accent`, `color.error`, `color.success`, `color.warning`, `color.info`, `color.text_muted` |
| **raw colour ramps** | Internal 50–1000 hex ramps kept inside the token package; never referenced directly by views. | `ink`, `paper`, `mint`, `sky`, `violet`, `amber`, `rose`, `coral`, `orange`, `emerald`, `slate` |
| **state colours** | Foreground/background pairs plus label and glyph for runtime and interaction states. | `state.idle`, `state.queued`, `state.running`, `state.success`, `state.warning`, `state.error`, `state.cancelled`, `state.disabled`, `state.selected`, `state.focused` |
| **type scale** | Browser type roles with rem/px size, weight, line height, tracking, tone; terminal roles carry tone + attributes only. | `text.display`, `text.title`, `text.heading`, `text.body`, `text.label`, `text.code`, `text.metric`, `text.keycap` |
| **spacing scale** | 4 px grid plus t-shirt aliases, with terminal-cell equivalents. | `space.xs` = 4, `space.sm` = 8, `space.md` = 16, `space.lg` = 24, `space.xl` = 32; numeric `space.4` = 16 |
| **radius** | Consistent border radius from square to pill. | `radius.none` 0, `radius.xs` 4, `radius.sm` 6, `radius.md` 8, `radius.lg` 12, `radius.xl` 16, `radius.2xl` 22, `radius.full` 999 |
| **elevation** | Shadow specs for browser plus terminal border/scrim hints; high-contrast and mono emit no blur shadows. | `shadow.xs`, `shadow.sm`, `shadow.md`, `shadow.lg`, `shadow.glow` |
| **motion** | Duration buckets, easing curves, component recipes, transition primitives, reduced-motion policy. | `duration.instant` 60ms, `duration.fast` 120ms, `duration.base` 180ms, `duration.slow` 280ms, `duration.slower` 450ms |
| **density** | Compact and comfortable spacing/control metrics. | `density.compact`, `density.comfortable` |
| **glyphs** | Unicode glyph and ASCII fallback for every state, component, border, spinner, progress bar. | `glyph.focused`, `glyph.success`, `glyph.tree_toggle` |
| **gradients** | Exactly three sanctioned uses: brand signal rule, progress fill, retrieval pipeline legend. | `gradient.signal`, `gradient.progress`, `gradient.retrieval` |
| **themes** | Complete palette + metadata variants; custom themes extend the same roles. | `theme.dark`, `theme.light`, `theme.high-contrast`, `theme.mono` |

### 2.2 Semantic colour groups

Every built-in theme and custom theme must define all roles in these groups:

| Group | Roles |
|-------|-------|
| **surface** | `background`, `background_alt`, `surface`, `surface_raised`, `elevated`, `inset`, `hover`, `active`, `overlay`, `scrim`, `glass`, `topbar_bg` |
| **border** | `border_subtle`, `border`, `border_strong`, `border_accent` |
| **ink** | `text`, `text_muted`, `text_subtle`, `text_inverse`, `text_on_accent`, `link` |
| **accent** | `accent`, `accent_hover`, `accent_pressed`, `accent_contrast`, `accent_soft`, `accent_border`, `accent_glow` |
| **signal** | `neutral`, `neutral_soft`, `info`, `info_soft`, `success`, `success_soft`, `warning`, `warning_soft`, `error`, `error_soft` |
| **status bar** | `status_bg`, `status_fg`, `status_muted`, `status_ok`, `status_warn`, `status_error`, `status_info`, `status_idle` |
| **focus/selection** | `focus`, `focus_ring`, `focus_soft`, `selection`, `selection_bg`, `scrollbar_track`, `scrollbar_thumb`, `scrollbar_thumb_hover` |
| **code** | `code_bg`, `code_bg_header`, `code_border`, `code_text`, `code_muted`, `code_keyword`, `code_string`, `code_number`, `code_comment` |
| **graph/viz** | `graph_canvas`, `graph_grid`, `graph_edge`, `graph_edge_active`, `graph_selection`, `node_input`, `node_op`, `node_weights`, `node_attention`, `node_activation`, `node_output`, `node_control`, `node_const`, `viz_series2`, `viz_axis` |
| **retrieval** | `retrieval_neural`, `retrieval_neural_soft`, `retrieval_trace`, `retrieval_trace_soft`, `retrieval_graph`, `retrieval_graph_soft`, `retrieval_index`, `retrieval_index_soft` |
| **elevation** | `shadow` |

Aliases are accepted at ingestion (`warn` → `warning`, `danger` → `error`,
`primary` → `accent`, `text_primary` → `text`, `bg` → `background`,
kebab-case, and snake/camel variants) but emitted names are canonical
snake_case.

### 2.3 Type scale

| Role | Size (CSS) | Weight | Use |
|------|------------|--------|-----|
| `display` | 4xl clamp(36px, 4vw, 52px) | bold | Hero / empty-state headline |
| `title` | 24px (`2xl`) | bold | Screen or page title |
| `heading` | 20px (`xl`) | semibold | Section heading |
| `subheading` | 17px (`lg`) | semibold | Card or panel subheading |
| `body` | 14px (`base`) | regular | Default body and control text |
| `body_sm` | 13px (`sm`) | regular | Compact body text |
| `label` | 13px (`sm`) | medium | Field, button, tab labels |
| `eyebrow` | 12px (`xs`) | semibold, wide, uppercase | Group eyebrow |
| `caption` | 12px (`xs`) | regular | Non-essential captions and counts |
| `code` / `code_inline` | 13px / 14px, mono | regular | Code, hashes, paths, identifiers |
| `table_header` | 12px (`xs`) | semibold, wide, uppercase | Table column headers |
| `metric` | 24px (`2xl`), mono | semibold | Large tabular metric |
| `keycap` | 12px (`xs`), mono | semibold | Keyboard key chips |
| `brand` | 17px (`lg`) | bold | Brand / signal mark |

Terminal hierarchy is carried by **tone + attributes**, never pixel sizes:
`brand`, `screen_title`, `section_heading`, `eyebrow`, `body`, `secondary`,
`caption`, `code`, `code_muted`, `table_header`, `numeric`, `keycap`, `link`,
`error_lead`, `success_lead`, `warning_lead`.

### 2.4 Spacing, radius, elevation, motion, density

| Category | Required values |
|----------|-----------------|
| **spacing grid** | `0`, `1`=4, `2`=8, `3`=12, `4`=16, `5`=20, `6`=24, `7`=28, `8`=32, `10`=40, `12`=48, `16`=64, `20`=80 px |
| **spacing aliases** | `none`=0, `xxs`=2, `xs`=4, `sm`=8, `md`=16, `lg`=24, `xl`=32, `2xl`=48, `3xl`=64 px |
| **terminal cells** | 0–4 cells, compact density reduces >1-cell steps by one (minimum 1) |
| **radius** | `none`=0, `xs`=4, `sm`=6, `md`=8, `lg`=12, `xl`=16, `2xl`=22, `full`/`pill`=999 px |
| **elevation** | `xs` level 1 (`border_subtle`), `sm` level 2 (`border`), `md` level 3 (`border_strong`), `lg` level 4 (`border_strong` + scrim), `glow` accent halo |
| **motion durations** | `none`=0, `instant`=60, `fast`=120, `base`=180, `slow`=280, `slower`=450 ms; reduced motion collapses to 0 ms |
| **easing** | `standard` cubic-bezier(0.2,0.7,0.2,1), `out` cubic-bezier(0.16,1,0.3,1), `in` cubic-bezier(0.5,0,0.75,0), `spring` cubic-bezier(0.34,1.56,0.64,1) browser only, `linear`, `none` |
| **density** | `compact`: padding-x 8px / padding-y 4px, gap 8px, row 28px, controls 26/32/38px, font scale 0.9375, 1 cell padding; `comfortable`: padding-x 12px / padding-y 8px, gap 12px, row 36px, controls 30/36/42px, font scale 1.0, 2 cell padding |

Spacing tokens must always resolve from the scale; arbitrary pixel values in
widgets are a visual-bar failure.

### 2.5 Resolution and theming contract

- `get_theme(name, density, tier)` returns a resolved theme object spanning
  palette, density metrics, layout metrics, and colour tier. Views pass that
  one object down; they do not re-read environment variables per widget.
- Translucent roles are composited over the theme surface before terminal or
  Rich use; `scrollbar_track` stays transparent.
- Colour tiers degrade in order: `truecolor` → `ansi256` → `ansi16` →
  `monochrome`. Monochrome uses bold/dim/underline/reverse plus glyph+word.
- Token names resolve via dotted access (`color.accent`, `space.md`,
  `radius.lg`, `shadow.md`, `duration.fast`, `easing.out`, `text.body`,
  `retrieval.graph`, `state.error`) and via generated `--qw-*` / `$qwan-*`
  variables.

All token definitions and JSON mirrors live under
`cli/src/studio/design/tokens/`.

## 3. Widget inventory (every widget must have states)

All widgets live in `cli/src/studio/design/widgets/` (shared design system) and
must resolve semantic colours, spacing, radius, elevation, motion, and glyphs
from `studio.design.tokens`. Every interactive widget exposes keyboard and
mouse affordances, a tooltip/inline hint, and an accessible label/role.

### 3.1 State contract

| State | Visual treatment | Required behaviour |
|-------|------------------|--------------------|
| `default` | `surface` / `text`, `border`, standard spacing | Idle, ready, not hovered/focused |
| `hover` | `hover` or `surface_raised` background, `border_strong` | Pointer hover; never the only selection cue |
| `focus` | 2 px `focus_ring` outline with offset; `glyph.focused` marker in terminals | Visible for mouse and keyboard; never removed without replacement |
| `active` | `active`/`accent_soft` fill, `accent_border` | Pressed/selected/expanded/current item |
| `disabled` | `text_subtle`, `border_subtle`, reduced contrast allowed only here | Non-interactive; label or help explains why; never focusable |
| `loading` | `glyph.loading`/spinner + meaning text (`Loading index…`) | Skeleton/placeholder rows, not a bare spinner; layout size stable |
| `error` | `error` + `error_soft`, `glyph.error` + word | Inline message names the cause and offers a recovery action |
| `empty` | `text_muted` copy + icon/glyph + primary call to action | Never blank; explains what will appear and how to populate it |

State is conveyed by **glyph and word** as well as colour; colour is never the
only cue. Focus rings use `focus_ring` (2 px, `outline-offset: 2px` in CSS);
terminals draw a `▷`/`>` marker and reverse/bold border.

### 3.2 Widget inventory

| Widget | Required states |
|--------|-----------------|
| `box` | default, hover, focus, active, disabled, loading, error, empty |
| `panel` | default, hover, focus, active, collapsed, loading, error, empty |
| `card` | default, hover, focus, active, selected, loading, error, empty |
| `table` | default, hover, focus, selected, sorted, loading, error, empty |
| `tree` | default, hover, focus, expanded, collapsed, selected, loading, error, empty |
| `list` | default, hover, focus, selected, loading, error, empty |
| `input` | default, hover, focus, active, disabled, invalid, loading, error, empty |
| `select` | default, hover, focus, open, active, disabled, loading, error, empty |
| `multiselect` | default, hover, focus, open, active, disabled, loading, error, empty |
| `progress` | default, hover, focus, active, indeterminate, complete, error |
| `spinner` | default, active, error; reduced-motion static ellipsis |
| `sparkline` | default, loading, error, no-data |
| `bar-chart` | default, hover, loading, error, empty |
| `gauge` | default, hover, focus, active, threshold-warning, error |
| `key-value` | default, hover, focus, active, empty |
| `code-block` | default, hover, focus, active, copied, loading, error |
| `diff` | default, hover, focus, active, added, removed, collapsed |
| `toast` | default, info, success, warning, error, action, dismissed |
| `modal` | default, confirm, prompt, danger-confirm, sheet, loading, error, focus-trap |
| `tabs` | default, selected, inactive, hover, focus, disabled, overflow |
| `split-pane` | default, hover, dragging, collapsed, min/max-clamped |
| `empty-state` | default, with-call-to-action, compact, docs-linked |
| `loading-state` | spinner/skeleton + meaningful hint text |
| `error-state` | message + hint + “did you mean?” suggestion + fix/docs link |

### 3.3 Component expectations

- **Table/tree/list:** zebra or hover separation via `hover`, selection via
  `selected`/`selection_bg`; sticky headers; sort indicator using glyph+word;
  overflow scrollbars (`scrollbar_thumb`) with scrollback; vim and arrow
  navigation; `?` help.
- **Charts:** axes use `viz_axis`, secondary series `viz_series2`; empty and
  unavailable data render explicit `no-data`/`empty` states, never a fake zero.
  Sparklines/gauges include a text value or unit so meaning survives
  monochrome.
- **Code/diff:** monospace type role, syntax tokens, line numbers in
  `code_muted`; additions `success`/`success_soft`, deletions
  `error`/`error_soft`, each prefixed with `+`/`-` glyph and label.
- **Toast:** info/success auto-dismiss at 4 s, warning at 6 s, **error never
  auto-dismisses**; stacking max 4 visible with overflow count; action buttons
  focusable; reduced motion disables slide/fade.
- **Modal:** focus trap on open, Escape closes non-destructive modals
  immediately, focus restores to trigger; destructive confirm requires explicit
  confirm label; sheets/drawers respect resize and scroll.
- **Tabs/split-pane:** keyboard navigable with arrow keys; active tab has
  underline + text weight cue; split-pane divider has min/max constraints and
  persists width within the session.
- **Empty/loading/error states:** always include the requested context
  (e.g., “No embeddings indexed for corpus X — Build index”), a next action,
  and a help/docs link.

### 3.4 Shared widget chrome

- Card/panel padding: `space.md` comfortable, `space.sm`/12 px compact.
- Borders: 1 px `border`; focused `focus_ring`; elevated panels use rounded
  corners (`radius.md`/`radius.lg`) and `shadow.sm`/`shadow.md`.
- Controls: height from density metrics (`control_height_md`: 36 px
  comfortable, 32 px compact); radius `radius.md`; focus ring 2 px.
- Widget motion uses the component recipes in §5; nothing exceeds the 16 ms
  frame budget.

All widgets must obey the **semantic colour**, **spacing**, **radius**,
**elevation**, and **motion** token sets. Raw hex values in widget source are a
visual-bar failure.

## 4. Layout rules

### 4.1 Grid and rhythm

- **Base unit:** 4 px. Every margin, padding, gap, control height, and icon
  box lands on the 4 px grid; layout rhythm uses the 4/8/16/24/32 t-shirt
  scale (`space.xs` … `space.xl`). Section gaps use `space.lg` (24 px) in
  comfortable density and `space.md` (16 px) in compact.
- **Columns:** 12-column fluid browser grid with 24 px gutters
  (`space.lg`), max content width 1440 px; cards span 3/4/6/12 columns. Inside
  dense inspection screens, sub-grids use 1 px hairline dividers instead of
  heavy borders.
- **Terminal cells:** terminal layouts snap to whole cells (0–4); never assume
  sub-cell positioning. Box borders use rounded Unicode by default and ASCII
  fallbacks in `--ascii`, 16-colour, or non-UTF-8 locales.

### 4.2 Responsive breakpoints

| Context | Token | Width | Behaviour |
|---------|-------|-------|-----------|
| Browser content | design tier | ≤ 480 px | Single column; stack cards; hide secondary columns; compact controls |
| Browser content | design tier | 481–768 px | Two-column work grids; collapsible sidebar becomes drawer |
| Browser content | design tier | 769–1024 px | Three-column grids; context pane overlays |
| Browser shell | `BREAKPOINTS.mobile` | 820 px | Sidebar collapses to rail; context pane hidden |
| Browser shell | `BREAKPOINTS.tablet` | 900 px | Context pane becomes overlay |
| Browser shell | `BREAKPOINTS.panel_overlay` | 1100 px | Context pane docks inline |
| Browser shell | `BREAKPOINTS.wide` | 1400 px | Full 3-pane workspace, wider gutters |
| Terminal | `narrow` | < 60 cols | Sidebar hidden; single pane; breadcrumb only; key hints condensed |
| Terminal | `compact` | 60–79 cols | 4-col sidebar rail; context hidden |
| Terminal | `standard` | 80–99 cols | Full 26-col sidebar; context hidden |
| Terminal | `comfortable` | 100–139 cols | 26-col sidebar + 34-col context pane |
| Terminal | `wide` | ≥ 140 cols | 32-col sidebar + 40-col context pane |

Terminal minimum viewport is 48 × 16 cells; below either dimension, render a
single resize/help message rather than a broken layout. Terminal heights are
`short` (< 16 rows), `normal` (16–29), `tall` (≥ 30). Layout must survive
resize without losing focus, scroll position, or selection.

### 4.3 Shell chrome (every screen)

Every Studio screen is composed of three regions, never omitted:

1. **Header:** brand/signal mark, screen title, breadcrumbs, tabs or view
   switcher, and primary actions. Web top bar 56 px tall; terminal top bar 2
   rows (title + breadcrumb/tabs).
2. **Body:** primary workspace with optional left navigation rail/sidebar and
   right context pane. Web sidebar 244 px (68 px collapsed), context pane
   332 px; terminal sidebar 26 cols (minimum 24, maximum 32; 4-col rail below
   100 cols), context pane 34 cols (min 32, max 40, only ≥ 110 cols), main
   region minimum 40 cols.
3. **Footer:** one-row status bar (28 px web / 1 terminal row) with mode,
   selection summary, job state, theme/density indicator, plus one-row key
   hints (and scrollback indicator when overflow exists).

Overlay chrome: command palette 84 cols (min 24, viewport − 4), confirm modal
72 cols, help modal 88 cols, toast 38 cols (min 16, viewport − 12); modals
never exceed `viewport − 4` columns.

### 4.4 Flex + grid constraint solver

- Use a hybrid solver: flex rows/columns for linear distributions and CSS
  grid / column tracks for tabular alignment. Fixed tracks keep min/max
  constraints; flexible tracks share remaining space proportionally.
- Auto-sized columns fill remaining space; numeric columns are right-aligned
  and tabular; long text truncates with ellipsis while full text remains
  available via tooltip/context pane.
- Split panes enforce min/max sizes, clamp on resize, support drag-resize,
  double-click reset, and persist per-session (not global). Panes remember
  collapsed state per session.
- Scroll regions own their scroll position; nested scrolling is forbidden.
  Header/footer stay pinned; primary tables scroll with sticky headers and a
  scrollbar thumb; overflow indicators (`overflow_up`/`overflow_down`) appear
  when content extends off-screen.
- No overlapping content: z-order is strictly tokenized — `base` 0, `sticky`
  100, `sidebar` 200, `panel` 250, `topbar` 300, `popover` 600, `palette` 800,
  `modal` 900, `toast` 1000, `tooltip` 1100.

### 4.5 Density

Layout metrics switch with the density token (`compact` / `comfortable`)
without changing information hierarchy. Compact is for dense tables, small
terminals, and power users; comfortable is the default for first-run and
marketing-visible Studio screens. A density toggle must not lose focus or
selection.

## 5. Motion spec

Motion communicates hierarchy and state change; it never delays work or
decorates idle chrome. All values come from `studio.design.tokens.motion`.

### 5.1 Duration buckets and easing

| Token | Value | Use |
|-------|-------|-----|
| `duration.none` | 0 ms | Instant swap / disabled motion |
| `duration.instant` | 60 ms | Focus ring/marker, palette close, cursor blink step |
| `duration.fast` | 120 ms | Hover, tooltip, tab change, tree toggle, palette open |
| `duration.base` | 180 ms | Panel resize, toast slide/fade, modal enter, default transition |
| `duration.slow` | 280 ms | Larger surface transitions, sheet settle |
| `duration.slower` | 450 ms | Rare cross-view fade; never blocks input |

| Easing token | Curve | Use |
|--------------|-------|-----|
| `easing.standard` | `cubic-bezier(0.2, 0.7, 0.2, 1)` | Default UI property changes |
| `easing.out` | `cubic-bezier(0.16, 1, 0.3, 1)` | Enter, expand, reveal, toast slide-in |
| `easing.in` | `cubic-bezier(0.5, 0, 0.75, 0)` | Exit, collapse, dismiss |
| `easing.spring` | `cubic-bezier(0.34, 1.56, 0.64, 1)` | Browser-only playful overshoot; never terminal |
| `easing.linear` | `linear` | Progress fill, spinners, streaming indicator |
| `easing.none` | `steps(1, end)` | Focus change, reduced motion |

### 5.2 Component recipes and terminal caps

| Component | Recipe | Browser duration/easing | Terminal cap |
|-----------|--------|-------------------------|--------------|
| `focus` | state swap | 60 ms / none | 60 ms |
| `hover` | background/underline | 120 ms / out | 120 ms (instant in 16-colour) |
| `panel` | resize | 180 ms / standard | 180 ms |
| `modal_open` | scrim fade + 2-cell settle | 180 ms / out | 160 ms |
| `modal_close` | fade/slide | 120 ms / in | 100 ms (Esc instantaneous) |
| `palette_open` | opacity / 1-row settle | 120 ms / out | 120 ms |
| `palette_close` | fade | 60 ms / in | 60 ms |
| `toast_enter` | slide 4 cells + fade | 180 ms / out | 160 ms |
| `toast_exit` | slide + fade | 180 ms / in | 160 ms |
| `tree_toggle` | disclosure rotate | 120 ms / out | 120 ms (instant in ASCII) |

Operational cadence tokens: spinner frame 100 ms; progress refresh 100 ms;
streaming text coalesce 33 ms; list stagger 40 ms per row; signal loop
1200 ms; cursor blink 530 ms. Toast dwell: info/success 4000 ms, warning
6000 ms, error `None` (never auto-dismiss).

### 5.3 Transition primitives

`fade` (opacity 0→1), `slide` (translate one axis, max 4 cells in terminal),
`pop` (scale 0.96→1.0, browser only), and `expand` (height/rows 0→auto) are
optional, composable, and always respect the density/metrics clamp. Each
primitive has a reduced-motion fallback of instant show/hide.

### 5.4 Frame budget and degradation

- **Budget:** 16 ms per frame at 60 fps. A widget must not run layout-thrashing
  or unbounded animation; animate composited properties where available,
  coalesce streaming updates, and skip offscreen work.
- **Automatic downgrade:** when frame time exceeds budget, when output is not
  a TTY, in CI (`CI` set), `TERM=dumb`, or monochrome tier, heavy animations
  downgrade or disable; spinners freeze to `…`; progress updates become
  discrete; gradients collapse to solid accent.
- **Reduced motion:** honoured from `prefers-reduced-motion: reduce` in CSS
  and from `QWAN_NO_MOTION` (truthy), `QWAN_MOTION`/`QWAN_UI_MOTION`
  (`0`/`false`/`off`/`none`), `CI`, and `TERM=dumb` in the terminal. All
  durations collapse to `0 ms`; transitions become instant; no motion is
  required to understand state.

## 6. Theme system

### 6.1 Built-in theme variants

Each variant defines the complete semantic colour set in §2.2 and exposes
`color_scheme` plus metadata for exports and accessibility.

| Theme | `color-scheme` | Character | Accent / signal |
|-------|----------------|-----------|-----------------|
| **dark** (default) | `dark` | Deep-ink lab canvas (`#080c12` background, `#0f1620` surface), muted elevations, reduced glare | Mint signal `#57e3c2`; sky info, emerald success, amber warning, coral error |
| **light** | `light` | Paper-toned daylight lab (`#eef2f6` background, `#ffffff` surface), high-contrast ink, warm readable text | Teal signal `#078672`; blue info, green success, amber warning, red error |
| **high-contrast** | `dark` | Pure black canvas, white ink, bright semantic signals, no dim body text; shadows disabled (borders carry elevation) | Bright mint `#5fffe0`; all text ≥ AAA where possible |
| **mono** | `dark` | No colour; hierarchy via bold, dim, reverse, underline, glyphs and words; shadows disabled | Grayscale ramp only; designed for `--color never` / monochrome terminals |

The light and dark palettes share identical semantic role names so switching
never changes layout or component contracts. Theme metadata is available from
`theme_spec(name)` / `list_themes()`.

### 6.2 Colour capability tiers

| Tier | Detection | Rendering |
|------|-----------|-----------|
| `truecolor` | `COLORTERM=truecolor`/`24bit`, `TERM` direct, `FORCE_COLOR≥3`, explicit truecolor | Exact 24-bit values, translucency via compositing |
| `ansi256` | `TERM` contains `256`, `COLORTERM=8bit`, `FORCE_COLOR=2` | Quantised to xterm 6×6×6 cube/greyscale 16–255 |
| `ansi16` | Default TTY fallback (`xterm*`, `screen*`, `tmux*`, `linux`, etc.) | Quantised to the 16 ANSI slots; semantics remain via glyphs/words |
| `monochrome` | `NO_COLOR` set, `--no-color`/`--plain`, `--color never`, `TERM=dumb`, non-TTY | Attributes only (bold/dim/reverse/underline); no ANSI colour |

`detect_color_tier()` resolves the tier at startup; explicit flags override
environment detection. Translucent roles are composited over the theme
surface before quantisation, while `scrollbar_track` stays transparent.
Gradients are truecolor-only and collapse to a solid accent at lower tiers.

### 6.3 Live switching and configuration

- **Resolution order:** explicit CLI `--theme <name>` / `--density` /
  `--color <tier>` → environment (`QWAN_STUDIO_THEME` or `QWAN_THEME`,
  `QWAN_STUDIO_DENSITY` or `QWAN_DENSITY`, `QWAN_STUDIO_TIER` or
  `QWAN_COLOR`) → `studio.toml` custom theme → built-in default (`dark`,
  `comfortable`, auto tier).
- **Live switching:** UI theme/density knobs in Settings and the command
  palette, plus the CLI flag. Switching is immediate and repaints existing
  views through the theme manager/`Theme` object; no restart and no layout
  shift. Focus and selection survive the switch.
- **Terminal behaviour:** switching theme re-emits all cells using the new
  resolved styles; no mixed-theme frames remain after the next full repaint.
- **Unknown names:** invalid theme/density/tier values fall back to the
  default with a visible, actionable warning in Settings and diagnostics, not
  a crash.

### 6.4 Custom themes

Users may define a custom theme in `studio.toml` (or the theme loader's JSON
equivalent) extending a built-in base. Rules:

1. A custom theme declares `extends` (default `dark`) and only the semantic
   roles it overrides; remaining roles inherit from the base.
2. Role names must be canonical semantic tokens or documented aliases;
   unknown keys are reported as validation warnings, not silently dropped.
3. Values must be parseable colours (hex/rgb/rgba/named) or references to
   another role; circular references are errors.
4. Contrast checks run on load; failing roles either block activation or are
   adjusted via `ensure_contrast` with a diagnostic surfaced to the user.
5. Custom themes inherit the base's `color_scheme` unless explicitly set to
   `light` or `dark`.

### 6.5 Theme validation targets

Automated token validation must pass for every built-in variant:

| Pair | Error floor | Studio target |
|------|-------------|---------------|
| `text` on `background` / `surface` | 7.0:1 | 12.0:1 |
| `text_muted` on `surface` | 4.5:1 | 6.0:1 |
| `text_subtle` on `surface` | 3.0:1 | 3.5:1 |
| `text_on_accent` on `accent` | 4.0:1 | 4.5:1 |
| `link` on `surface` | 4.5:1 | 6.0:1 |
| `focus_ring` on `surface` | 3.0:1 | 4.5:1 |
| `error`/`warning`/`success`/`info` on `surface` | 3.0:1 | 4.5:1 |
| `status_fg` on `status_bg` | 4.5:1 | 6.0:1 |
| `status_ok`/`warn`/`error` on `status_bg` | 3.0:1 | 4.5:1 |

High-contrast and mono variants are exempt only from shadow checks (they emit
no shadow, relying on border/scrim elevation hints).

## 7. Accessibility rules

Accessibility is a release gate, not a polish pass. Rules apply to all three
render surfaces (browser, Textual TUI, plain terminal) and to every built-in
theme.

### 7.1 Colour and contrast

- Body and control text meets WCAG 2.1 AA: ≥ 4.5:1 normal text, ≥ 3:1 for
  large text (≥ 18.66 px bold or ≥ 24 px regular) and non-text UI
  boundaries/icons. The theme validation table in §6.5 is the enforced
  minimum; targets above the floor are warnings for tuning.
- Status, error, success, warning, and selection states always pair colour
  with a glyph **and** a word (e.g. `✓ ok`, `✕ fail`, `! warn`), so meaning
  survives monochrome, 16-colour, and colour-vision deficiencies.
- Never use colour alone to indicate focus, selection, required fields,
  diff additions/removals, or chart series; pairs use underline/weight/
  prefix/label or pattern.
- Truecolor, 256, 16-colour, and monochrome paths are all first-class; the
  16-colour palette must preserve status legibility, and monochrome must use
  attributes. Contrast validation (`validate_all`) runs over every theme.

### 7.2 Focus and keyboard

- **Focus indicator:** 2 px `focus_ring` stroke with 2 px offset in CSS; in
  terminals a 1 px `focus_ring` border/reverse cell plus `▷`/`>` marker.
  Contrast of the ring against adjacent colours is ≥ 3:1. Focus is always
  visible for both pointer and keyboard users; `:focus-visible` is preferred
  in web surfaces, and clicking never hides keyboard focus in the TUI.
- **Keyboard cycle:** `Tab` / `Shift+Tab` moves within the current region and
  then across regions in DOM/reading order; `Arrow` keys navigate within
  lists, tables, trees, tabs, menus, and split panes; `Home`/`End` jump to
  first/last; `PageUp`/`PageDown` page large collections; `Enter`/`Space`
  activate; `Escape` cancels/closes; `?` opens context help; `Ctrl+K` opens
  the command palette; `Ctrl+/` toggles shortcut help.
- **No keyboard traps:** modals trap focus while open but Escape or the
  documented cancel action always exits and restores focus to the trigger.
- **Vim mode + default:** vim navigation (`j/k/h/l`, `gg/G`, `/`, `:`) is
  available in list/table/tree/detail views as an opt-in mode with a visible
  `INSERT`/`NORMAL`-style mode indicator in the status bar, while default
  arrow-key and Tab navigation always works without enabling vim mode.
- **Shortcut discoverability:** footer key hints show the highest-value
  context actions; `?` lists all bindings; the palette mirrors shortcuts.

### 7.3 Pointer parity

Every keyboard action has a clickable pointer affordance (button, row click,
context menu entry, drag handle, or hover-revealed action). Hover-only
actions must also be reachable from the keyboard and command palette. Touch
and mouse targets in browser surfaces are at least 32 × 32 px (44 × 44 px
ideal), with adequate spacing per density token. Drag-resize split panes have
a keyboard alternative (focus divider, arrow keys nudge, Enter resets).
Mouse wheel scrolls the focused scroll region and never traps scroll.

### 7.4 Labels, semantics, and help

- Every interactive widget has an accessible name, role, and state exposed
  through Textual/Rich accessibility annotations or ARIA-style markup for
  downstream wrappers (e.g. `role="button"`, `aria-selected`, `aria-expanded`,
  `aria-label`, `aria-describedby`). Icons used alone carry a text label or
  tooltip.
- Form controls have visible labels, inline help text, validation messages
  tied to the field, and clear required/optional indicators (not colour
  alone). Errors announce via `aria-live`/status region in browser surfaces
  and status-bar changes in terminals.
- Every widget has a concise inline hint/tooltip; `?` opens context help
  scoped to the focused widget or screen, with a docs link. Help content is
  navigable by keyboard and dismissible by Escape.
- Loading and error regions use polite/live announcements; long operations
  expose a labelled progress indicator plus a textual status so assistive
  tech never waits on animation.

### 7.5 Motion, text, and resizing

- Reduced-motion mode (§5.4) is honoured everywhere; no essential meaning is
  carried only by motion.
- Text zoom/scale: browser layouts remain usable at 200% zoom and with
  browser default font-size changes (rem-based tokens); terminal layouts
  must not hardcode absolute cursor positions that break when OS font size
  changes cell dimensions.
- Layouts remain operable down to 48 × 16 terminals; resize never destroys
  focus, selection, or unsaved input. Scrollback and overflow indicators are
  always reachable.
- Screen-reader-friendly textual equivalents exist for charts, sparklines,
  gauges, and diffs (summary sentence or key-value table).

## 8. Visual-bar audit checklist (non-negotiable, executable)

Each screen or widget is audited against every row. A row passes only with
the stated evidence; any failure returns the screen to its owner. Gate
reviewers (A49/A50) record evidence per row in the design review document.
Commands below are the canonical verification probes for a real environment;
they are listed for the gate and are not executed during design-only passes.

| # | Requirement | Pass criterion / executable evidence |
|---|-------------|--------------------------------------|
| 1 | **Header + body + footer on every screen** | Snapshot shows title/breadcrumb header, body workspace, and status/key-hint footer. Probe: render each view at 80×24 and 140×40; assert all three regions present. |
| 2 | **Consistent 4/8/16/24/32 spacing** | No arbitrary spacing literals; layout values come from `spacing_px(...)`/`--qw-space-*`/density metrics. Probe: `grep -rnE "padding.*[0-9]+px\|margin.*[0-9]+px" cli/src/studio --include='*.py'` returns only token definitions/layout constants. |
| 3 | **Semantic colour names only, never raw hex in source** | Views/widgets/shell resolve roles or exported variables. Probe: `grep -rnE "#[0-9a-fA-F]{3,8}\b" cli/src/studio --include='*.py' \| grep -v 'design/tokens/'` returns no production hits (tests/fixtures excluded). |
| 4 | **Rounded box borders, subtle gradients where tasteful** | Rounded Unicode borders (`box_glyphs("rounded")`) with ASCII fallback; gradients limited to `signal`, `progress`, `retrieval` from tokens. Probe: `grep -rn "linear-gradient\|gradient" cli/src/studio --include='*.py'` resolves only through token helpers. |
| 5 | **Truecolor + 256 + 16 (+ mono) fallback** | Rendering at every `ColorTier` succeeds with no missing style; `validate_all()` passes and `check_tiers()` reports no errors. Probe: `python -c "from studio.design.tokens import validate_all; r=validate_all(); print(r.format()); assert r.ok"`. |
| 6 | **Smooth motion: eased progress, custom spinners, subtle transitions** | Motion uses duration/easing/component tokens; reduced motion collapses to 0 ms; spinner uses token frames (static `…` under reduced motion); no animation exceeds 16 ms/frame. Probe: `grep -rn "duration_ms\|transition_css\|spinner_frame\|component_motion" cli/src/studio` covers animated widgets. |
| 7 | **Live data: sparklines, live graphs, updating tables** | Retrieval/train/inspect surfaces update from live state at ≤ 33 ms coalescing, show numeric values with units, and never fake unavailable data as zero. Probe: review each live view renders a deterministic fixture and an unavailable/degraded fixture. |
| 8 | **Mouse + keyboard parity, focus indicators, vim mode + default** | Every pointer action has a keyboard path; 2 px focus ring visible; arrow/Tab navigation works; vim mode opt-in with mode indicator. Probe: keyboard-only walkthrough of each view + pointer click-through; focus ring contrast ≥ 3:1. |
| 9 | **Graceful 16-colour fallback, resize handling, scrollback** | `ColorTier.ANSI16` and `MONOCHROME` snapshots legible; resize 48×16 → 200×60 preserves focus/selection; scroll regions have thumb + overflow indicators. Probe: snapshot matrix includes ANSI16/MONO and 48×16/80×24/140×40. |
| 10 | **Loading states with meaning (never a bare spinner)** | Every loading state renders spinner/skeleton **plus** a specific hint (`Loading index shards…`, `Embedding 128/512 chunks…`) and stable layout. Probe: `grep -rn "loading" cli/src/studio` shows visible text, not spinner-only. |
| 11 | **Error states with the fix (never “error: failed”)** | Every error state names cause + next action/docs link; suggestions use did-you-mean/fix descriptors; errors use `glyph.error` + word. Probe: `grep -rnE "error: failed\|Something went wrong" cli/src/studio` returns no hits. |
| 12 | **Help everywhere: inline hints, `?` key, `--help`, docs links** | Every widget has inline hint/tooltip; `?` opens context help from any screen; CLI `--help` is current; help links resolve to local docs. Probe: keyboard `?` on each screen; `python -m qwan_cli --help`; docs link audit. |
| 13 | **Every screen looks intentional and expensive (no blank slates)** | Every screen has populated default or an informative empty state with call to action, brand signal, hierarchy, and token spacing. Probe: render every view with empty data — none blank; visual review passes all rows above. |

### 8.1 Gate procedure

1. **Token gate:** `validate_all()` returns `ok=True` (no errors) for all
   built-in themes, scales, motion, glyphs, tiers, and exports.
2. **Snapshot matrix:** each view rendered in dark/light/high-contrast/mono at
   truecolor/ansi256/ansi16/monochrome and widths 48, 80, 140 columns.
3. **Interaction pass:** keyboard-only traversal (Tab/Shift-Tab, arrows,
   Enter/Space, Escape, `?`, `Ctrl+K`, vim mode) and pointer traversal reach
   every action with visible focus.
4. **Visual-bar audit:** all 13 rows pass with recorded evidence; failures are
   returned to the owning agent and re-audited. A50 holds final ship gate.

## 9. Token package layout

The runtime source of truth is the pure-Python, stdlib-only package
`cli/src/studio/design/tokens/` (Rich/Textual are consumers, never
dependencies). Its module map:

```
cli/src/studio/design/tokens/
  __init__.py      # public API re-exports, TOKEN_API_VERSION
  color.py         # Color, parsing, alpha compositing, WCAG contrast, quantise, tiers
  palette.py       # raw ramps, semantic tables for every theme, states, status, retrieval, gradients, aliases
  states.py        # interaction-state token map (default/hover/focus/active/disabled/loading/error/empty)
  typography.py    # browser type scale + terminal text roles
  scales.py        # spacing, radius, elevation, density, z-layers, layout metrics, breakpoints
  motion.py        # durations, easings, component recipes, transition primitives, reduced motion
  themes.py        # Theme, ThemeManager, env detection, dotted token access, catalog
  glyphs.py        # Unicode/ASCII state, component, border, spinner and progress glyphs
  export.py        # --qw-* CSS, $qwan-* Textual, Rich styles, ANSI, gradients
  assets.py        # JSON token mirror loader/validator
  validation.py    # palette, contrast, scale, motion, glyph, tier, export checks
  JSON mirrors:    # colors.json, type-scale.json, spacing.json, radius.json,
                   # elevation.json, motion.json, density.json, states.json
```

Consumers import from the package root or the focused submodule:

```python
from studio.design.tokens import (
    ColorTier, Density, ThemeName, get_theme, theme_from_env,
    state_glyph, progress_bar, quantize, contrast_ratio,
    css_variables, render_css, textual_variables, render_textual_css,
    rich_style, rich_styles, gradient_rule, validate_all, assert_valid,
)
```

Token export contract:

- CSS variables use `--qw-*` (canonical semantic names plus the browser
  `tokens.css` aliases such as `--qw-bg-canvas`, `--qw-danger`,
  `--qw-space-4`, `--qw-radius-md`, `--qw-dur-fast`, `--qw-ease-out`).
- Textual variables use `$qwan-*` plus standard Textual aliases (`$primary`,
  `$surface`, `$error`, `$footer-key-*`).
- JSON mirrors are loaded by `assets.py` for tooling/docs/browser parity and
  are checked against the Python tables; mismatches are validation errors.
- Raw hex values exist only inside `palette.py` (and its JSON mirror); all
  other Studio modules resolve semantic tokens.
