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

| Token category | Description | Example |
|----------------|-------------|---------|
| **semantic colors** | Named for meaning, not raw hex. | `color.success`, `color.warn`, `color.error`, `color.info`, `color.accent` |
| **raw color tokens** | HEX values kept internal; exported as names. | `#1A73E8` → `color.primary` |
| **type scale** | 6‑step scale from display‑1 to label‑2. | `text.size.display1` … `text.size.label2` |
| **spacing scale** | 4/8/16/24/32 units. | `spacing.unit.xs` = 4px, `spacing.unit.sm` = 8px, … |
| **radius** | Consistent border radius. | `radius.sm` = 4px, `radius.md` = 8px, `radius.lg` = 12px |
| **elevation** | Shadow / lift values. | `elevation.raised`, `elevation.sunken` |
| **motion** | Easing curves, duration buckets. | `motion.easing.outCubic`, `motion.duration.fast` = 150ms |
| **density** | `density.compact` (16‑unit grid) vs `density.comfortable` (24‑unit grid). |

All tokens live under `cli/src/studio/design/tokens/` in JSON files.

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
