# A04 Report — Consolidated Design Spec + Design Tokens

**Status:** COMPLETE (A07 Design Architect + A08 Design Tokens consolidated run)
**Ownership:** `cli/docs/spec/studio-design.md`, `cli/src/studio/design/tokens/`,
`cli/docs/swarm/claims.md`, `cli/docs/swarm/coordination.md`,
`cli/docs/swarm/A04-report.md`. All edits stayed inside `cli/`.
**Verification:** static inspection only — no compile/build/run/test/check/lint
was performed (per run rules); no TODO stubs; no third-party AI.

## Delivered

### 1. Design spec — `cli/docs/spec/studio-design.md`

Extended the existing on-disk spec (published baseline first, then extended
incrementally):

1. **Design Principles (the three fuses):** core principles, Studio voice,
   and token authority (`__init__.py` exports are the single source of truth).
2. **Token taxonomy:** canonical semantic colour roles, raw ramps, type scale,
   4/8/16/24/32 spacing rhythm, radii, elevation, motion, density, focus/state
   roles, glyphs and cross-surface usage rules.
3. **Widget inventory:** state contract (`default`/`hover`/`focus`/`active`/
   `disabled`/`loading`/`error`/`empty`), required states per widget for all
   Studio widgets (`box`, `panel`, `card`, `table`, `tree`, `list`, `input`,
   `select`/`multiselect`, `progress`, `spinner`, charts, `key-value`,
   `code-block`, `diff`, `toast`, `modal`, `tabs`, `split-pane`, empty/loading/
   error states), component expectations and shared widget chrome.
4. **Layout rules:** 4 px grid/rhythm, 12-column browser grid, terminal-cell
   snapping, responsive breakpoints for browser content/shell/terminal,
   three-region shell chrome (header/body/footer), z-layer order, flex+grid
   constraint solver rules, split panes, scroll regions, and compact/
   comfortable density behaviour.
5. **Motion spec:** duration buckets, easing curves, component recipes with
   terminal caps, operational cadence, executable transition primitives
   (`fade`/`slide`/`pop`/`expand`), frame budget and automatic degradation,
   reduced-motion detection and fallbacks.
6. **Theme system:** built-in dark/light/high-contrast/mono variants, colour
   capability tiers (truecolor/ansi256/ansi16/monochrome), resolution order,
   live switching, custom theme rules and automated contrast validation targets.
7. **Accessibility rules:** WCAG contrast floors, colour-independent status
   cues, focus indicators, keyboard cycle/shortcuts/no-traps, vim mode parity,
   pointer parity, labels/ARIA-style semantics/help, reduced motion, zoom,
   resize and textual chart equivalents.
8. **Visual-bar audit checklist:** executable 13-row gate with pass criteria
   and verification probes plus gate procedure (token gate, snapshot matrix,
   interaction pass, A50 ship gate).
9. **Token package layout:** canonical module map, JSON mirrors, consumer
   import example and CSS/Textual export contracts.

### 2. Tokens package — `cli/src/studio/design/tokens/`

Extended (not rewritten) the existing pure-Python, stdlib-only package:

- **`states.py` (new):** `INTERACTION_STATES`, `InteractionState`,
  `interaction_state()`, `interaction_states()`, `interaction_state_colors()`.
  Binds `default`, `hover`, `focus`, `active`, `selected`, `disabled`,
  `loading`, `error`, `empty` to semantic fg/bg/border tokens, glyph keys and
  ASCII markers; aliases accepted; exported from package root.
- **`themes.py`:** added `Theme.interaction_state()` and
  `Theme.interaction_colors()`; cleaned redundant `Theme.hex` branch.
- **`motion.py`:** added `TransitionPrimitive`, `TRANSITIONS`
  (`fade`, `slide`, `pop`, `expand`), `transition_primitive()`,
  `transition_primitive_css()`, with reduced-motion and terminal/browser-only
  fallbacks; exported from package root.
- **`*.json` (8 canonical mirrors):** `colors.json`, `type-scale.json`,
  `spacing.json`, `radius.json`, `elevation.json`, `motion.json`,
  `density.json`, `states.json` — full raw/semantic palettes, type scale and
  terminal roles, spacing/breakpoints/z-layers/layout, radii, elevation/
  terminal hints, durations/easings/recipes/transitions/dwell/cadence,
  compact/comfortable metrics, runtime/retrieval/interaction state maps.
- **`assets.py` (new):** `load_token_json()`, `load_all_tokens()`,
  `token_json_path()`, `snapshot_tokens()` (rebuilds all mirrors from live
  Python tables), `color_to_json()`, `validate_json_assets()` drift report,
  `TOKEN_JSON_FILES`, `TOKEN_JSON_SCHEMAS`.
- **`__init__.py`:** exports `assets` module/symbols, updated module map and
  docstrings.
- **`validation.py`:** added `check_assets()` (wired into `_CHECKS`,
  `validate_all()` and `validate_theme()`), added transition-primitive checks
  to `check_motion()`, and fixed missing `EasingName` import in the motion
  check (previously would raise/report `validation.exception`).
- **`README.md`:** documented `states.py`, transition primitives, JSON mirrors,
  asset loader/validator and interaction-state theme accessors.

## Commits this run (all `A04:` prefix, scoped to `cli/`)

```
791036e A04: claim design spec and tokens package paths
c30f469 A04: publish existing studio design spec baseline
b7a6a12 A04: expand studio design principles, voice, and token authority
fb511e5 A04: expand token taxonomy with canonical token names and scales
6a65617 A04: specify widget inventory, state contract, and component expectations
4727b12 A04: specify layout grid, breakpoints, chrome, and constraint rules
19b9b8f A04: specify theme variants, tiers, switching, custom themes, contrast targets
1e95167 A04: specify accessibility contrast, focus, keyboard, pointer, labels, resizing
aeb8db5 A04: publish executable visual-bar checklist and token package layout
a873517 A04: add interaction-state token map and theme accessors
a76fecc A04: add fade, slide, pop, expand transition primitives
6117dd2 A04: add canonical JSON token mirrors
035096f A04: add JSON token mirror loader and snapshot validator
5a178d1 A04: export token assets loader and validate JSON mirrors plus transition primitives
0c0b182 A04: document states, transition primitives, and JSON token mirrors
958e902 A04: mark design architect and tokens claims complete
```

Plus this report commit (`A04: write consolidated run report`) — **17 `A04:`
commits in this run**, exceeding the floor of 16. The claim/coordination
update records A07 and A08 as COMPLETE; the separate A04 packaging line was
left untouched.

## Notes / handoff

- JSON mirrors were generated to match the live Python tables (`palette.py`,
  `typography.py`, `scales.py`, `motion.py`, `states.py`); `check_assets()`
  enforces parity in `validate_all()`/`validate_theme()`. Validation was not
  executed in this design-only run.
- Spec §9 remains the authoritative module/layout map for downstream Studio
  widget/shell implementers; §8 is the A49/A50 visual-bar gate.
- Unrelated working-tree changes from other agents (installer specs, A01
  files, etc.) were not staged or modified.
