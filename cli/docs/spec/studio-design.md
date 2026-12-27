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

| Widget | States required |
|--------|-----------------|
| box, panel, card | default/hover/focus/active/disabled/loading/error/empty |
| table | default/hover/focus/selected/loading/error |
| tree | default/hover/focus/expanded/contracted/loading/error |
| list | default/hover/focus/selected/loading/error |
| input | default/hover/focus/active/disabled/loading/error/empty |
| select, multiselect | default/hover/focus/active/disabled/loading/error |
| progress | default/hover/focus/active/indeterminate/error |
| spinner | default/active/error |
| sparkline | default/loading/error |
| bar-chart | default/loading/error |
| gauge | default/hover/focus/active/error |
| key-value | default/hover/focus/active/error |
| code-block | default/hover/focus/active/error |
| diff | default/hover/focus/active/error |
| toast | default/severity-info/warn/error, auto‑dismiss |
| modal | default/confirm/prompt/sheet, focus‑trap |
| tabs | default/selected/inactive |
| split-pane | default/hover/dragging |
| empty-state | default/with‑call‑to‑action |
| loading-state | spinner + hint text |
| error-state | message + “did you mean?” + fix link |

All widgets must obey the **semantic color** and **spacing** token sets.

## 4. Layout rules

- **4/8/16/24/32** unit grid (same as spacing scale).
- **Responsive**: mobile‑first breakpoints at 480px, 768px, 1024px.
- **Split‑pane**: min/max constraints, drag‑resize, persistence per‑session.
- **Constraint solver**: flex + grid hybrid; auto‑sized columns fill remaining space.

## 5. Motion spec

- **Easing curves**: `ease-out-cubic`, `ease-in-out-quart`, `spring-natural`.
- **Budget**: 16ms per frame (60 fps). Widgets must stay under budget; heavy animations automatically downgrade to reduced‑motion.
- **Reduced‑motion mode**: respects system setting; all motion becomes instant fade/slide or disabled.
- **Transition primitives**: `fade`, `slide`, `pop`, `expand`. All are optional and composable.

## 6. Theme system

- **Default light**: high‑contrast, warm accent, readable text.
- **Default dark**: muted background, bright accent, reduced glare.
- **High‑contrast**: overrides palette for accessibility.
- **Truecolor + 256 + 16 fallback**: detection logic at startup; graceful degradation.
- **Live theme switching**: UI knob + command‑line `--theme <name>`.
- **Custom theme support**: users can write `studio.toml` extending the default palette.

## 7. Accessibility rules

- All color tokens have a contrast ratio ≥ 4.5:1 (AA) or ≥ 3:1 (large text) against the chosen background.
- Focus indicator: 2 px stroke, contrast ≥ 3:1, visible with mouse and keyboard.
- ARIA‑compatible labels on interactive widgets.
- `?` key opens context‑help; every widget has an inline hint.
- Keyboard‑only navigation cycle: Tab/Shift‑Tab, Arrow‑keys within containers.
- Screen‑reader friendly markup (even though TUI, we output ARIA‑style tags for downstream wrappers).

## 8. Visual‑bar audit checklist (non‑negotiable)

| ✅ | Item |
|----|------|
| 1 | Header + body + footer on **every** screen |
| 2 | Consistent 4/8/16/24/32 spacing |
| 3 | Semantic color names used, never raw hex in source |
| 4 | Rounded box borders, subtle gradients where tasteful |
| 5 | Truecolor + 256 + 16 fallback path |
| 6 | Smooth motion: eased progress, custom spinners, subtle transitions |
| 7 | Live data: sparklines, live graphs, updating tables |
| 8 | Mouse + keyboard parity, focus indicators, vim mode + default |
| 9 | Graceful 16‑color fallback, resize handling, scrollback |
|10 | Loading states with meaning (never a bare spinner) |
|11 | Error states with the fix (never “error: failed”) |
|12 | Help everywhere: inline hints, `?` key, `--help`, docs links |
|13 | Every screen looks intentional and expensive (no blank slates) |

All screens must pass this audit (A50 visual‑bar gate). Failure ⇒ sent back to owner.

## 9. Token file layout

```
cli/src/studio/design/tokens/
  colors.json          # semantic + raw mapping
  type-scale.json
  spacing.json
  radius.json
  elevation.json
  motion.json
  density.json
```
