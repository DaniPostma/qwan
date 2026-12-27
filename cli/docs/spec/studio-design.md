# QWAN Studio Design Specification

**Owner:** A07  
**Status:** published  
**Path:** `cli/docs/spec/studio-design.md`  
**Scope:** All UI work lives inside `cli/src/studio/`. This spec is the executable checklist for the visual bar.

## 1. Design Principles (the three fuses)

- **Anthropic:** clean, warm, minimal, generous spacing, thoughtful typography.
- **NVIDIA:** technical, dense, data‑rich, sharp, confident language, data‑first.
- **Google:** material, card‑based, clean, accessible, structured layout.

> The goal is to fuse the three into a product that feels simultaneously warm, data‑rich, and material‑polished.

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
