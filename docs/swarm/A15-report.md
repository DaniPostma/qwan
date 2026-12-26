# A15 Report — Run 4 Toast and Notification System

Owned paths: `cli/src/studio/shell/toasts/**` and this report. Claim entry is
in `docs/swarm/claims.md` under Run 4 — Notification / Toast System. No Run 3
shell files (`notifications.py`, `components.py`, `screens.py`, etc.) were
modified. No compile, build, run, test, check, or lint command was executed;
verification was by inspection only. Standard library only at import time;
Rich/Textual are not imported (the renderer reuses the shell canvas types).

## Files

| File | Responsibility |
| --- | --- |
| `models.py` | `Severity` ladder (INFO/SUCCESS/WARNING/ERROR), `Toast`, `ToastAction`, `ToastConfig`, `NotificationSummary`, `effective_shortcuts`, `utc_now_iso`, `short_timestamp`. |
| `store.py` | `NotificationStore` atomic JSON persistence (`tempfile` + `os.replace`, chmod 0600), defensive corrupt/partial load fallback, `default_store_path()` env resolution. |
| `sound.py` | `SoundPolicy`, `SoundEvent`, `SoundHook`, `SoundController`: opt-in only (off by default), env `QWAN_STUDIO_SOUND` (true/bell/hooks/errors/off), error-contained hooks, terminal bell adapter, injectable clock/throttle. |
| `queue.py` | `ToastQueue` + `ActionResult`: push/info/success/warning/error, dedupe window, max-visible overflow to history, dwell tick with injectable clock, modal pause/resume, per-toast remaining time, progress in place, action invocation with error containment and disabled reasons, dismiss/clear/resolve/remove_record, read tracking, summary, persistence save/restore, plain lines. |
| `help.py` | Inline help text and structured shortcut tables for the toast stack and notification center, wrapped using `ShellGlyphs`. |
| `center.py` | `NotificationCenter`: open/close/toggle, selection and scroll window, severity/unread/query filters, loading/empty/error/help flags, keyboard handling, mouse hit testing using renderer-provided row/footer regions, plain fallback. |
| `render.py` | `ToastRenderKit`/`make_kit` (tier/aspect/ASCII/monochrome), `draw_toast_stack`, `draw_center`, `render_scene`, shared `toast_action_layout`, progress/action/meta rendering, `render_*_plain` helpers. |
| `controller.py` | `MouseEvent`, `NotificationSystem` facade integrating queue, center, sound, optional store, F8 routing, toast click semantics, rendering, plain fallback. |
| `__init__.py` | Public exports for all modules; no side effects. |
| `README.md` | Integration contract, defaults, keys, click semantics, persistence format, fallback kit usage. |

## Public contracts

### Severities and defaults
- `Severity.parse` accepts values, `Tone`, and common aliases.
- Default dwell: info/success 4000 ms, warning 6000 ms, error 0 ms (sticky).
- `ToastConfig`: `max_visible=4`, `history_limit=100`, `dedupe=True`,
  `dedupe_window_ms=2500`, `persist_history=False`, `restore_history=True`,
  `persist_errors=True`.
- Errors are sticky and persistent by default; warnings use the 6 s dwell;
  `Toast.should_auto_dismiss` excludes sticky/error/dismissed/resolved cards.

### Queue (`ToastQueue`)
- Mutations are explicit and framework-free. Timers advance only via
  `tick(now=None, modal_open=None)`; `set_modal_open(True)` pauses and
  `False` resumes, resetting the clock delta so paused time is not charged.
  Hover does not pause dwell.
- Visible stack is newest-first, max `max_visible`. Overflow leaves the stack
  but keeps the record in history for the notification center.
- Dedupe increments `count`, refreshes remaining dwell, updates progress and
  actions, and avoids duplicate sound cues within the window.
- `invoke_action` returns `ActionResult` and never raises callback errors;
  disabled actions return their reason. Error/sticky actions dismiss on
  successful activation; info/success with no actions dismiss on activation.
- `dismiss`, `dismiss_oldest`, `dismiss_latest`, `clear`, `clear_history`,
  `resolve`, `remove_record`, `mark_read`, `mark_all_read`,
  `update_progress`, `flush`, `restore` are all idempotent-safe and return
  counts/bools/records as documented in docstrings.
- History trimming keeps visible records referenced even when
  `history_limit < max_visible`.
- Persistence stores active persistent records (`is_persistent` and not
  resolved/dismissed) plus history when `config.persist_history` is enabled;
  restore reloads active persistent records into the visible stack newest-first
  and marks history-only records inactive.

### Sound (`SoundController`)
- Disabled unless `SoundPolicy(enabled=True)` or `QWAN_STUDIO_SOUND` opts in.
  `errors` enables only error cues; `off`/`0` disables even with hooks.
- Hooks receive `(event, toast)`, are best-effort with errors captured in
  `last_errors`; bell writes `"\a"` to a caller-supplied stream or stderr.
  Throttling uses the injectable monotonic clock.

### Notification center (`NotificationCenter`)
- Selection/scroll are clamped whenever filters, queue state, or disposed
  records change. `window(rows)` returns `(records, start, end)` for renderers.
- Filters: severity cycle (`f`), unread-only (`u`), substring query over
  title/body/code/source (`/`), clear all (`x`).
- Keys: Up/Down (or j/k), Home/End (or g/G), PageUp/PageDown, Enter/a action,
  d/Delete dismiss selected, c clear visible toasts, C clear non-persistent
  history, m mark all read, Space mark selected read, r retry/reload, ? inline
  help, Esc/q/F8 close. Typing while search editing appends, Backspace deletes,
  Enter applies, Esc closes search.
- Mouse: wheel moves selection; single left click selects + marks read; double
  click activates the selected record's first action; footer hints click
  close/clear/help/retry/filter/search; scrim click closes. Help visible click
  returns to list.
- States: `begin_loading`/`finish_loading`/`set_error`/`retry`, empty with and
  without active filters, inline help page, error banner with retry, status line.

### Rendering (`render.py`)
- `draw_toast_stack(canvas, plan, queue_or_toasts, kit)` uses `toast_rect` and
  draws severity glyph + word in the frame title, body/progress row, action
  hints and meta (sticky/paused/xN/percent) rows.
- `draw_center(canvas, plan, center, queue, kit)` uses `modal_geometry(...,
  kind="notifications")`, header summary/filter chip, rule, list rows with
  selection marker and severity glyph+word+unread, detail/status line, and
  clickable footer hints. It records `center.row_hits` and
  `center.footer_hits` for mouse parity.
- Shared `toast_action_layout` computes action-button hit rectangles used by
  both rendering and controller clicks.
- Theme: only semantic tokens resolved through `StyleResolver`
  (`info`, `success`, `warning`, `error`, `accent`, `text_primary`,
  `text_secondary`, `text_muted`, `text_subtle`, `surface_raised`, `elevated`,
  `selection`, `border*`, `background*`, `overlay`). `make_kit(..., tier=
  "ansi16", ascii=True, no_color=True)` provides the 16-colour/plain fallback;
  `ASCII` uses `ShellGlyphs(ascii=True)` and box/ASCII keycaps. No raw colour
  values or hard-coded symbol glyphs are used in the renderers.
- Non-colour carriers: severity word + glyph, `unread` text, `sticky`/`paused`
  text, selected bar, `(disabled)` suffix, `Loading`/error/help labels.
- Progress updates redraw the same card in place; no motion/threads required.

### Controller (`NotificationSystem`)
- `push/info/success/warning/error/dismiss/clear/resolve/mark_read/
  update_progress/invoke_action/flush/tick` delegate to the queue.
- `tick(now=None, modal_open=None)` advances timers and clamps an open center.
- `handle_key`: F8 opens/closes center; while open, keys route to center.
- `handle_mouse(event, plan=None, modal_open=False)`: clicks are ignored while
  a modal is open; center hits route to the center; toast action hit invokes
  that action; info/success body click dismisses; warning/error body click does
  not dismiss. `plan` defaults to the last rendered plan.
- `render(canvas, plan, kit=None)` draws center when open else toast stack and
  remembers the plan/glyph mode for hit testing.
- Plain fallback: `plain_lines()`, `center_plain_lines()`, and module helpers
  in `render.py` produce ASCII-safe text without Rich.

## Integration notes
- Hosts can use `NotificationSystem` directly or keep the Run 3
  `ToastManager`/`components` renderers and call only the new queue/center/
  render modules. Existing shell `RenderKit` can be passed as `kit` because it
  exposes `.s()` and `.glyphs`.
- Open the center from the palette by calling `open_center()` / routing F8;
  pass `modal_open=True` to `handle_mouse` and the modal state to `tick` so
  timers pause while true modals are active.
- Store and sound are opt-in: omit `store`/`store_path` for in-memory history
  and omit sound policy/env for silent operation.

## Verification
By instruction, verification was limited to source inspection and git
inspection. No compile/build/run/test/lint/check commands were executed, so
runtime behavior is not machine-verified here.
