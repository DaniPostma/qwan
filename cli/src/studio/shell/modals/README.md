# Studio Modals and Overlays (Run 4 A16)

This package is the Run 4 modal/overlay system for QWAN Studio.  It is pure
Python standard library at import time and replaces the Run 3 single-file
`studio.shell.modals` module while preserving its public API.

## Layout

| Module | Responsibility |
| --- | --- |
| `models.py` | Legacy-compatible `ModalButton`, `ModalSpec`, `ModalState`, `ModalOutcome`; `DialogStatus`, `ModalKind`, `OverlayLayer`, `BackdropMode`; spec factories (`confirm_spec`, `input_spec`, `help_spec`, `notifications_spec`, `onboarding_spec`, `error_spec`). |
| `focus.py` | Focus targets/traps, deterministic restore chains, per-region focus memory. |
| `escape.py` | Esc, Ctrl-C interrupt, back, and backdrop-click resolution with busy/dismissible/pending-write semantics. |
| `input.py` | Normalized key/mouse events, geometry/sheet hit testing, list filtering. |
| `backdrop.py` | Tier-aware backdrop resolution: truecolor/256 scrim, 16-color/mono/plain border emphasis, optional blank mask. |
| `layout.py` | Integer-cell `OverlayRect`, modal/frame/body/footer/button geometry, sheet/drawer sizing. |
| `stack.py` | LIFO `ModalStack` and `ModalFrame` (state, trap, backdrop, saved focus, controller). |
| `manager.py` | `ModalManager`: legacy queue API plus nested stack, focus trap, busy/error/help state, keyboard/mouse dispatch, accessible summary. |
| `confirm.py` | Confirmation dialog state machine with destructive-safe focus, typed confirmation, consequence/reversibility copy, busy/error/retry. |
| `prompt.py` | Single-field prompt dialog with validation, inline help, draft-preserving failures, busy/complete. |
| `wizard.py` | Multi-step wizard controller: validation, back/skip/cancel, step rail, per-field cursors/errors, busy/error, keyboard/mouse. |
| `sheet.py` | Sheet and drawer controllers: sides, overlay/docked modes, resize clamping, scrolling, close/backdrop semantics, focus restore. |
| `overlay.py` | `OverlayManager`: z-ordered entries, one input owner, modal/sheet/custom layers, backdrop queries, focus save/restore coordination. |
| `render.py` | Deterministic `columns x rows` cell renderer with semantic tokens, Unicode/ASCII glyphs, plain/mono/ANSI-16 output, and scroll/empty/loading/error/help states. |

## Integration

`from studio.shell.modals import ModalManager, confirm_spec, ...` keeps the
Run 3 imports working for `studio.shell.__init__`, `components.py`, `screens.py`,
and the CLI.  Run 4 callers can additionally import `ConfirmDialog`,
`PromptDialog`, `WizardController`, `SheetController`, `OverlayManager`, and
the renderer helpers (`render_modal`, `render_wizard`, `render_sheet`,
`render_overlay`).

Typical wiring:

1. Keep an `OverlayManager()` on the app; it owns or adopts an existing
   `ModalManager`.
2. Open legacy specs with `overlay.open_modal(spec)` (queue semantics) or
   nested dialogs with `push_modal`/`push_confirm`/`push_prompt`/`push_wizard`.
3. Open sheets/drawers with `open_sheet(SheetSpec(...))` or a
   `SheetController`.
4. Send normalized input through `overlay.handle_key(...)` /
   `overlay.handle_mouse(...)`; the highest interactive layer receives it and
   lower layers are blocked according to the backdrop contract.
5. Render with `render_overlay(overlay, columns, rows, tier=...)` or render a
   specific modal/wizard/sheet target directly.

## State and fallback contracts

- Focus is always visible with a non-colour cue: a `▸`/`>` marker in content
  and `[>Label ]` on focused buttons.
- Every state carries words as well as tone: `Working…`, `Error: ...`,
  `No notifications`, `(required)/(optional)`, and disabled reasons.
- Escape on a busy dialog is blocked with an explanation unless the spec opts
  into `allow_busy_cancel`; destructive confirmations focus Cancel first and
  can require typed confirmation through `ConfirmDialog`.
- Backdrops: truecolor/256 use a styled scrim; 16-color, mono, and plain keep
  the background visible and emphasize the frame, matching
  `resolve_backdrop`; `mask_outside` blanks outside cells on every tier.
- Plain output has no escape codes and defaults to ASCII-safe glyphs; MONO
  uses only bold/dim/reverse/underline attributes; ANSI-16 maps semantic
  tokens to SGR 30-37/90-97 and 40-47/100-107 only (no literal hex colours).

## Verification

This pass was inspection-only: no compile, build, run, test, check, or lint
command was executed.  Verification covered source review, symbol/import
cross-checks, legacy call-site compatibility, and render-path review.
