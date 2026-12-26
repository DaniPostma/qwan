# A06 Report — Studio Design System (Run 4)

Status: **complete** · Role: **A06 Design Architect / Spec** ·
Deliverable: `docs/spec/studio-design.md` (3088 lines, Sections 1–13) ·
Claim recorded in `docs/swarm/claims.md` Run 4 table.

> Run 3 used this report path for an early-exit / draft-head implementation
> report. This Run 4 report replaces it per the Run 4 dispatch. Verification
> for this task was by inspection and static reasoning only; no compile,
> build, run, test, check, lint, or third-party AI was used.

## 1. Scope and hard-rule compliance

Completed the Run 4 Studio design architecture and published the normative
spec **before** widget/screen implementation:

- Owned paths only: `docs/spec/studio-design.md`, `docs/swarm/A06-report.md`,
  and the Run 4 claim block in `docs/swarm/claims.md`. No other tracked file
  was modified by A06; untracked `cli/src/qwan_cli.egg-info/` and other
  agents' concurrent working-tree files were never staged.
- No compile/build/run/test/check/lint commands were executed.
- No TODO/FIXME stubs, no lorem/placeholder sections, no network AI, no
  remote resource assumptions.
- 13 spec/claim `A06:` commits plus this report commit (14 total; floor: 12).

## 2. Deliverable map (`docs/spec/studio-design.md`)

| Section | Contents |
|---|---|
| §1 | Fused Anthropic-warm / NVIDIA-dense / Google-structured principles, 12 non-negotiables, screen-level promise, anti-pattern gate failures. |
| §2 | Semantic token taxonomy (`qw.<domain>.<role>[.<variant>][.<state>]`): full `qwan-dark` truecolor/256/16 palettes, state token precedence, code/viz/retrieval tokens, gradient allow-list, type roles, 4/8/16/24/32 spacing projected to cells, radius/elevation/size/breakpoint tokens, density modes, color-tier resolution, `ColorToken`/`ThemeTokens` contract. |
| §3 | Typography rules, 35-entry semantic glyph table with ASCII fallbacks, iconography, ASCII structural mappings, fallback selection matrix. |
| §4 | Chrome anatomy, breakpoint/column rules, collapse order, screen layout templates, split panes, focus model, full global/screen keymaps, default/vim parity, mouse parity and safety, Studio screen shortcuts. |
| §5 | A08 widget contract (`WidgetState`, `WidgetSpec`, `StudioWidget`), complete widget inventory tables (shell/navigation/overlays, input/action, data display, retrieval hero widgets), uniform state rules, state-coverage gallery gate. |
| §6 | Motion principles, durations/easing, 60 Hz frame budget with phase budgets, 33 ms streaming coalescing, 10 Hz progress, transition table, loading/skeleton/shimmer policy, reduced motion, verification. |
| §7 | Four built-in themes (`qwan-dark`, `qwan-light`, `qwan-high-contrast`, `qwan-mono`), legacy aliases, light theme token override table, HC/mono rules, custom theme TOML schema `qwan-studio-theme/1` with validation, resolution/precedence/F2 behavior, live preview contract. |
| §8 | Voice rules; empty-state taxonomy; loading standards; error anatomy/codes; three help tiers; confirmations/notifications; good/bad microcopy examples. |
| §9 | Neural retrieval network hero UX: nine-station pipeline vocabulary/contract, Home large hero, persistent spine, Query working hero, per-screen visibility matrix for all 14 screens, explainability, controls per stage, six workflows, accessibility/degradation, typed retrieval service/view-model contracts, anti-lying metric rules, hero acceptance checklist. |
| §10 | Global command contract: `qwan-studio`/`qwan studio` parity, extended Run 4 routes/flags, palette schema/behavior, CLI parity hints, installer/update expectations (reference + extension of `installer-spec.md`), 6-step onboarding flow with presets, persistence/resume/skip/rerun, About surfaces. |
| §11 | Accessibility: computed contrast thresholds for all theme × tier pairs (body 4.5:1 min/7:1 target, subtle ≥3:1 non-essential, focus ≥3:1/4.5:1 target, interactive non-text ≥3:1, HC ≥7:1 body/≥4.5:1 secondary+focus), keyboard-only operation, screen-reader names/roles/live announcements, motion/flashing/time limits, color independence, pointer/targets, forms/errors, data-viz/table accessibility, waivers. |
| §12 | Module boundaries/import laziness, token/glyph migration & alias rules, `LayoutPlan`/`UiEvent` contracts, state/config/persistence path table, deterministic fixture/gallery/`CellSnapshot` contract, authority hierarchy & change control. |
| §13 | Executable A49/A50 visual-bar checklist: evidence bundle contract, required fixture matrix, 100 pass/fail checks (`VB-001`…`VB-100`) with exact evidence, gate decision rules, sign-off template. |

## 3. Key design decisions and reconciliations

1. **Authority hierarchy**: `studio-design.md` is normative for Run 4 Studio
   UI; `cli-theme.md`, `cli-keybinds.md`, `cli-layout.md`, `cli-output.md`
   remain authoritative for non-Studio CLI; `installer-spec.md` and
   `cli-commands.md` govern installer/CLI non-UI contracts and are extended by
   §10 for Studio-facing routes/UX. Conflicts resolve to the Run 4 spec only
   where it explicitly says so. Run 3 local Studio approximations remain as
   aliases until migrated.
2. **One token vocabulary**: canonical dotted names; legacy Run 3 names are
   aliases through a single table. Raw hex/ANSI/glyph literals are allowed only
   in definition modules (static gate VB-001/VB-002).
3. **Terminal projection**: 1 terminal cell = 4 logical units (so
   `space.1/2/3/4/5/6/8` = 1/2/3/4/5/6/8 cells); spacing tokens are integers
   and consistent with the 4/8/16/24/32 design scale (web-mirror equivalents
   noted).
4. **Four themes, no fifth source of truth**: built-ins are `qwan-dark`,
   `qwan-light`, `qwan-high-contrast`, `qwan-mono`; legacy names
   (`midnight`, `dawn`, `contrast`, `monochrome`, …) normalize; `F2` is
   session-only; persistence goes through config `ui.theme`.
5. **Retrieval-first identity**: nine stations
   `source→ingest→chunk→index→query→candidates→score→RAG→explain` share one
   availability/staleness snapshot across hero, spine, screens, and retrieval
   widgets; `None` is never coerced to zero; RAG-off never shows grounding.
6. **Motion bounded**: 60 Hz transition target, 16.7 ms frame budget, 33 ms
   text coalescing floor, 10 Hz progress, 0 ms reduced motion, spinner/signal
   bounded (signal max 3 loops; shimmer only truecolor/non-reduced ≤2 loops).
7. **Accessibility is functional**: explicit contrast thresholds are tied to
   theme validation (`E_THEME_CONTRAST`) and VB-051; 48×16 floor; complete
   mono/16-color/ASCII/reduced-motion/screen-reader operation; graph/hero
   list fallback is mandatory.
8. **Routes/commands**: §10.1 extends `qwan studio --route` with
   `retrieval`/`query`, `ingest`/`corpus`, `index`, `doctor`, `settings`,
   `onboarding` while retaining legacy spellings; `qwan-studio` parity is
   preserved. Exit codes follow the existing CLI table. No startup mutation
   or network activity.
9. **Onboarding**: six steps, retrieval-first preset with honest local
   defaults, resume/skip/rerun semantics in
   `$XDG_STATE_HOME/qwan/studio/onboarding.json`; live theme preview with no
   side effects before Apply/Finish.
10. **Gateability**: §13 converts the visual bar into 100 binary checks with
    a defined fixture matrix and evidence bundle, so A49/A50 can evaluate
    static/fixture evidence without running a live backend or network.

## 4. Downstream integration contracts (for A08, screens, A49/A50)

- **A08 widget contract**: implement `WidgetState` (D/H/F/A/P/X/L/E/M/R/S codes
  map to default/hover/focus/active/pressed/disabled/loading/error/empty/
  readonly/stale), `WidgetSpec`, and `StudioWidget` from §5.1. Every listed
  widget id in §5.2–§5.5 must exist and support every state code listed for
  it; the gallery fixture manifest (VB-036) must be generated from schema
  constants, not a hand-copied list.
- **Token/theme modules**: expose canonical dotted token resolution, alias
  table, `ThemeTokens` with truecolor/x256/ansi16 fallbacks, validation errors
  `E_THEME_INVALID`/`E_THEME_CONTRAST`/`E_CONFIG_INVALID` (exit 3 for active
  unknown theme), glyph/ASCII resolver, motion/`60fps` scheduler hooks.
  Renderers/screens must not contain literal colors/glyphs.
- **Screen implementers**: provide `ViewSpec` entries for all 14 screens
  (§4.3, §9.4, §10.1), render retrieval content from
  `RetrievalService`/`RetrievalSnapshot` (§9.9), implement the §9.4 visibility
  matrix and §9.6 controls, and honor §10 route/flag/palette contracts.
- **Retrieval services**: implement the typed snapshot/candidate/score/trace/
  grounding/record interfaces in §9.9 with honest `None`→`unavailable`
  semantics, single-source staleness, cancellable jobs, local-only feedback/
  trace export, and deterministic tie-breaking. Existing Run 3 retrieval code
  may back these with adapters; do not fake unsupported metrics.
- **Persistence**: adoption of state vs config path rules in §12.4 (shell
  state `$XDG_STATE_HOME/qwan/studio/studio.json`, onboarding
  `onboarding.json`, theme files under config themes dir) with atomic writes.
- **A49/A50**: execute §13 using the required fixture matrix and evidence
  bundle; every `VB-001`…`VB-100` row needs a status and existing evidence
  path; gate decision rules and template are in §13.4–§13.5.

### Notes for implementers

- Existing Studio code under `cli/src/studio/**` was deliberately not modified
  (out of Run 4 A06 ownership). Implementers should map current local token
  names/theme names to the canonical aliases in §2.1/§7.1 and replace raw
  literal usage through the resolver.
- Where §10.5 preset keys reference config schema names, implementers MUST map
  them to the canonical active schema keys and record the mapping in their
  report rather than inventing duplicate keys.
- The onboarding/theme/retrieval fixtures require no live project or backend;
  any real user-state shown in captures must be injected deterministically and
  labeled per §9.10.

## 5. Commit log (spec/claim commits; plus the report commit = 14 total)

| Commit | Message |
|---|---|
| `723b5ca` | A06: claim Studio design spec and publish principles and tokens |
| `6268eec` | A06: specify Studio typography, glyphs, icons, and ASCII fallback |
| `8b4e0e8` | A06: specify Studio layout, responsive panes, focus, keyboard, and mouse parity |
| `91b95d5` | A06: define A08 widget inventory, states, and contracts |
| `ae20f07` | A06: specify retrieval hero widgets and uniform widget state rules |
| `7903bc2` | A06: specify Studio motion, frame budget, reduced motion, and skeleton policy |
| `03633e5` | A06: specify Studio themes, custom theme validation, and live preview |
| `5b17d7a` | A06: define empty, loading, error, and help standards |
| `c9e2bd0` | A06: specify neural retrieval network hero UX and contracts |
| `d7b2cdb` | A06: specify global commands, palette, installer, and onboarding expectations |
| `96d14fd` | A06: define Studio accessibility requirements and contrast thresholds |
| `a6d009f` | A06: define Studio integration, fixture, persistence, and change-control contracts |
| `bb0beaa` | A06: publish executable A49/A50 visual-bar checklist and gate template |

## 6. Verification checklist (inspection only)

- [x] All required domains covered: principles, token taxonomy, widget
  inventory, layout/responsive/split panes, focus/keyboard/mouse+vim parity,
  motion, themes/live preview, glyph/typography/ASCII, retrieval hero UX,
  accessibility, empty/loading/error/help, commands/installer/onboarding,
  executable visual-bar checklist.
- [x] Cross-references resolve: Section 9 (retrieval), 11 (contrast), 13
  (gate) exist and are referenced consistently; section numbers 1–13 are
  contiguous.
- [x] No TODO/FIXME/stub markers authored in spec or report.
- [x] Claim block records A06 ownership and Run 4 conventions; only owned paths
  edited.
- [x] 14 commits with `A06:` prefix authored in this run; working tree changes
  from other agents left untouched.
- [x] No compile/build/run/test/check/lint commands or third-party AI used.

## 7. Residual risks / handoff observations

- `cli-commands.md` §12.1 lists the older route
  set; §10.1 of this spec formally extends it for Run 4 Studio. CLI owner
  should update `--help` generation/route validation to the shared schema so
  `--help`, completions, and Studio palette agree (VB-073/VB-074/VB-082).
- Contrast ratios in §13 VB-051 must be computed by the theme builder or QA
  tooling against the actual rendered tier colors; A06 validated the threshold
  definitions and representative dark/light pairs by inspection only, not an
  exhaustive automated calculation.
- Existing Run 3 Studio code may use local theme/glyph names not yet mapped to
  the canonical alias table; implementers should treat VB-002/VB-045 as the
  migration completion bar.
