# A16 Report — Run 4: Studio Modal / Overlay System

## Scope

Owned paths only:

- `cli/src/studio/shell/modals/` (15 Python modules + `README.md`)
- `docs/swarm/A16-report.md`
- Claim entry in `docs/swarm/claims.md`

The Run 3 report previously at this path is superseded. The Run 3
`cli/src/studio/shell/modals.py` file was not modified; the new package
directory shadows it and re-exports the same public API so existing Run 3
callers (`studio/shell/__init__.py`, `components.py`, `screens.py`, `cli.py`)
continue to import and call legacy modal symbols unchanged.

No compile, build, run, test, check, or lint command was executed in this
pass. Verification was inspection-only: source review, import/symbol
cross-checks, legacy call-site comparison, and render-path review.

## Shipped files

| File | Responsibility |
| --- | --- |
| `models.py` | Legacy-compatible `ModalButton`, `ModalSpec`, `ModalState`, `ModalOutcome` with appended optional fields; `ModalKind`, `OverlayLayer` (z-order + focus-trap flag), `BackdropMode`, `DialogStatus`; spec factories `confirm_spec`, `input_spec`, `help_spec`, `notifications_spec`, `onboarding_spec`, `error_spec`. |
| `focus.py` | `FocusTarget`, `FocusSnapshot`, `FocusRestore` (deterministic original → fallback chain → `main`), `FocusRestoreResult`, `FocusTrap` (Tab/Shift-Tab cycling, disabled-target skipping, normalization), `FocusMemory`, `modal_targets`. |
| `escape.py` | `EscapeContext`, `EscapeAction`, `EscapeDecision`, `EscapeRouter`; Esc, Ctrl-C interrupt, back, and backdrop-click semantics covering dismissibility, busy blocking/opt-in cancellation, pending writes, and destructive confirmations. |
| `input.py` | Normalized `KeyEvent`/`MouseEvent`/`KeyResult`/`MouseResult`, `MouseButton`, `HitKind`/`HitResult`, `normalize_key`, `normalize_button`, `key_event`, `mouse_event`, `geometry_hit`, `sheet_hit`, `filter_items`. |
| `backdrop.py` | `RenderTier` (`truecolor`, `ansi256`, `ansi16`, `mono`, `plain`), `BackdropSpec`, `BackdropTreatment`, `resolve_backdrop`, `scrim_cells`/`scrim_spans`, `apply_backdrop_rows`; truecolor/256 scrim vs 16-color/mono/plain border-emphasis fallback and optional blank mask. |
| `layout.py` | `OverlayRect` clipping/inset helpers, `cell_width`, word-wrap line counting, `ModalGeometry`, `modal_rect`, `modal_layout`, `modal_body_geometry`, `sheet_rect`, `point_in`; integer-cell deterministic geometry for modals, footers, buttons, inputs, sheets, and drawers. |
| `stack.py` | `ModalFrame`, `ModalStack`, `make_frame`, `targets_for_spec`, `backdrop_for_spec`; LIFO nested frames carrying live state, focus trap, backdrop request, saved focus, and controller. |
| `manager.py` | `ModalManager`: legacy queue API (`open`, `next_queued`, `replace`, `close`, `cancel`, `activate`, `submit_input`, input editing, focus movement, scrolling) plus nested stack, controller attach/refresh, busy/error/help/filter state, keyboard/mouse routing, backdrop treatment, accessible summary. |
| `confirm.py` | `ConfirmDialog`: destructive-safe cancel focus, consequence/reversibility wording, typed confirmation, busy/error/retry/cancel/complete state machine, keyboard activation, controller hooks. |
| `prompt.py` | `PromptDialog` + `PromptModel`: single-field editing, validation before submit, inline help, draft-preserving failed submissions, busy/complete states, outcome recording. |
| `wizard.py` | `WizardField`, `WizardStep`, `WizardSpec`, `WizardState`, `WizardController`, `wizard_spec`, `onboarding_wizard`: validation, Next/Back/Skip/Cancel/Finish, step rail, per-field cursors/errors, busy/error states, keyboard/mouse navigation, manager-built modal specs. |
| `sheet.py` | `SheetSide`, `DrawerSide`, `SheetMode`, `SheetSpec`, `SheetState`, `SheetController`, `normalize_side`, `normalize_mode`, `sheet_close_rect`/`close_rect`: overlay/docked sheets and drawers, resize clamping, scrolling, close/backdrop behavior, focus save/restore, keyboard/mouse support. |
| `overlay.py` | `OverlayEntry`, `OverlayManager`: z-ordered layer stack, one input owner, modal/sheet/custom layers, sheet open/close/toggle, confirm/prompt/wizard helpers, background blocking, backdrop queries, focus owner/order, dispatch, snapshots. |
| `render.py` | Deterministic plain-cell renderer: `Cell`/`CellBuffer`, `RenderResult`, `Glyphs` (Unicode + ASCII), `Ansi16Style`/`ANSI16_PALETTE` (SGR 30–37/90–97 and 40–47/100–107 only), `resolve_ascii`, `render_modal`, `render_wizard`, `render_sheet`, `render_overlay`, `strip_ansi`. |
| `__init__.py` | Package exports: legacy modal names plus Run 4 models, focus/escape/input/layout/backdrop/manager/confirm/prompt/wizard/sheet/overlay/render APIs. |
| `README.md` | Architecture, integration wiring, state/accessibility contracts, fallback tiers, and verification note. |

## Delivered behavior

### Modal stack and overlay management

- Legacy single-active-modal queueing and `ModalManager` call signatures are
  preserved, including direct `active`, `is_open`, `kind`, focus movement,
  input editing, validation, activation, cancel, and history outcomes.
- Nested modals open via `push` / `open_state` / `push_state`; popping restores
  focus to the control that opened the nested layer when it still exists, then
  falls back deterministically through the saved chain.
- `OverlayManager` assigns elevation layers from `OverlayLayer.z` (drawers/
  sheets z=3, modals/confirm/prompt/wizard z=4, toasts/tooltips z=5), maintains
  registration sequence for stable tie-breaking, routes input only to the
  highest interactive entry, and reports `blocks_background` accurately for
  modals, scrimmed overlays, and docked sheets.

### Focus, escape, and input

- Focus trapping cycles enabled targets, skips disabled controls, restores
  from saved focus/fallback chains, and preserves per-region memory.
- Escape semantics cover normal close, destructive-cancel action, busy blocks
  with an explanation (`allow_busy_cancel` opt-in), pending-write protection,
  non-dismissible dialogs, backdrop-click enablement, and Ctrl-C interrupts.
- Keyboard normalization and mouse hit-testing cover buttons, inputs, close
  affordances, body scrolling, hover/press feedback, and non-left clicks that
  never trigger destructive actions.

### Confirm, prompt, wizard, and sheet/drawer patterns

- Confirm dialogs focus Cancel first for destructive prompts, surface
  consequence/reversibility text, support typed confirmation, and handle
  busy/error/retry/complete/cancel outcomes.
- Prompt dialogs validate input before submission, retain drafts on error, and
  expose inline help and accessible labels.
- Wizards carry per-step fields, validation errors, cursor positions, visited/
  skipped state, a step rail, Back/Skip/Cancel/Next/Finish semantics, and
  prevent validation bypass while busy.
- Sheets and drawers support all four sides, overlay vs docked modes, clamped
  sizing and keyboard/mouse resize, scrolling, close on backdrop/Esc, and focus
  restoration across close.

### Renderer and accessibility states

- Renderer produces fixed `columns x rows` cell grids with semantic tokens and
  deterministic output for capture or terminal emission.
- Non-colour cues are mandatory: focused content uses `▸`/`>`; focused buttons
  render `[>Label ]`; error banners start with `Error:`; busy states say
  `Working…`; empty lists say why they are empty; disabled controls and fields
  explain their reason; required/optional fields are labelled; inline help is
  rendered in words.
- Empty, loading, error, and scroll indicators are rendered for help,
  notifications, sheets/drawers, confirm/prompt, and wizards.
- Plain output emits no ANSI escapes and defaults to ASCII-safe glyphs; mono
  uses only bold/dim/reverse/underline attributes; ANSI-16 maps semantic tokens
  to the 16-color SGR set with no literal hex colors. Backdrop resolution
  follows tier: truecolor/256 scrim styling, 16-color/mono/plain background kept
  visible with frame emphasis, and optional `mask_outside` blanking.

## Legacy compatibility notes

- All Run 3 names imported by `studio.shell.__init__`, `components.py`,
  `screens.py`, and `cli.py` are exported from the package:
  `ModalButton`, `ModalManager`, `ModalOutcome`, `ModalSpec`, `ModalState`,
  `confirm_spec`, `error_spec`, `help_spec`, `input_spec`,
  `notifications_spec`, `onboarding_spec`.
- Appended dataclass fields preserve positional construction order for
  `ModalButton`, `ModalSpec`, `ModalState`, and `ModalOutcome`.
- `screens.py` legacy flows (queue open, replace, close/cancel, focus cycling,
  input editing, scrolling, and outcome handling) use methods preserved on
  `ModalManager`.
- `onboarding_spec` continues to obtain `DEFAULT_ONBOARDING_STEPS` from
  `studio.shell.models` read-only.
- The legacy `cli/src/studio/shell/modals.py` remains untouched (empty diff).

## Verification

Inspection-only checks performed:

- Reviewed all package modules for import/name consistency and relative import
  cycles; package imports only standard-library modules at import time and lazy
  local imports inside renderer helpers where needed.
- Cross-checked package `__all__` exports against each submodule definition and
  the legacy import list in `studio/shell/__init__.py`, `components.py`,
  `screens.py`, and `cli.py`.
- Cross-checked renderer field/property references against `ModalSpec`,
  `ModalState`, `SheetSpec`/`SheetState`, `WizardController`,
  `OverlayEntry`/`OverlayManager`, `BackdropSpec`, and layout geometry APIs.
- Reviewed legacy `ModalManager` call sites and preserved methods/signatures.
- Confirmed `cli/src/studio/shell/modals.py` has no diff.
- No compile/build/run/test/check/lint commands were run.

## Run 4 A16 commits

| Commit | Title |
| --- | --- |
| `7317142` | claim Run 4 modal and overlay system paths |
| `eba3cce` | add modal and overlay models and legacy-compatible spec factories |
| `a3241ea` | add focus trap and deterministic focus restore semantics |
| `7438605` | add escape interrupt and backdrop-click semantics |
| `30a6305` | add tier-aware best-effort backdrop treatment |
| `9b630b4` | add modal and sheet layout geometry |
| `c6ab206` | add modal stack and keyboard/mouse input routing |
| `9cb457d` | add modal manager with stack, trap, busy and input routing |
| `48b2baf` | add confirmation dialog state machine with typed confirmation |
| `494f2df` | add prompt dialog with validation and draft-preserving failures |
| `fefad36` | refresh trap and validate controller activation in modal manager |
| `fb64915` | add wizard shell with steps, validation, rail, and back/skip semantics |
| `8d7cf2b` | add sheet and drawer controller with resize, scrolling, and focus restore |
| `b9e0a1b` | harden sheet keyboard guards and focus restore resolution |
| `4b0dd6a` | add layered overlay manager with z-order, focus ownership, and dispatch |
| `fff1c92` | add deterministic modal, wizard, sheet, and overlay cell renderer |
| `f40cdeb` | export modal and overlay package API with legacy compatibility |
| `03f79ba` | preserve focus fallbacks when opening controller-owned modal state |
| `fb6624d` | respect docked sheet backdrop when reporting background blocking |
| `9b69b5a` | document modal and overlay architecture and integration |
| `2ad0e36` | mark Run 4 modal and overlay system claim complete |

The report commit follows the commits above.
