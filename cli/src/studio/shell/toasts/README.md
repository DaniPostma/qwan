# Studio Toasts and Notification Center (Run 4, A15)

Self-contained notification system for the Studio shell.  It does not modify
Run 3 `shell/notifications.py`; it reads shared shell models, theme, glyphs,
canvas, and layout helpers without requiring Rich or Textual at import time.

## Layout

| Module | Responsibility |
| --- | --- |
| `models.py` | `Severity`, `Toast`, `ToastAction`, `ToastConfig`, `NotificationSummary`, timestamp helpers, action shortcut assignment. |
| `queue.py` | `ToastQueue` and `ActionResult`: stack max 4 newest-first, dedupe window, dwell timers with injectable clock, modal pause, progress updates in place, callbacks, history, mark read, resolve, persistent restore. |
| `store.py` | Optional atomic JSON `NotificationStore` (`tempfile` + `os.replace`), defensive reads, corrupt-file fallback. |
| `sound.py` | `SoundPolicy`, `SoundEvent`, `SoundController`: opt-in hooks and terminal bell, off by default, env via `QWAN_STUDIO_SOUND`. |
| `help.py` | Inline help text and shortcut tables for toasts and the notification center. |
| `center.py` | `NotificationCenter`: open/close, selection/scroll window, filters (severity, unread, query), loading/error/help states, keyboard and mouse handling, plain fallback. |
| `render.py` | Canvas renderers for the toast stack and notification center using semantic tokens and `ShellGlyphs`; plain and 16-colour kits. |
| `controller.py` | `MouseEvent` and `NotificationSystem` facade integrating queue, center, sound, store, input, and rendering. |

## Defaults and behavior

- Severities: `INFO`, `SUCCESS`, `WARNING`, `ERROR`.
- Dwell: info/success 4000 ms, warning 6000 ms, error 0 ms (sticky until
  dismissed or resolved).  Modal pause is explicit via
  `set_modal_open(True/False)` or `tick(modal_open=...)`; hover never pauses.
- Stack: default max 4 visible cards, newest first.  Overflow cards remain in
  history for the notification center (F8 / palette route).
- Dedupe: identical visible records increment `count`, refresh remaining dwell,
  and update progress/actions instead of stacking duplicates (default window
  2500 ms; disable with `ToastConfig(dedupe=False)`).
- Actions: `ToastAction` callbacks are error-contained and return
  `ActionResult`; disabled actions explain their reason.  Shortcuts default to
  `Enter`, `a`, `b`, `c`, `d` unless explicitly set.
- History: capped by `ToastConfig.history_limit` (default 100), retained in
  memory; dismissed/resolved records stay in history.  Errors default to
  persistent (`persist_errors=True`) and survive restart when a
  `NotificationStore` is supplied.
- Store: opt-in only.  Pass `store=NotificationStore(path)` or
  `NotificationSystem(store_path=...)`.  Active persistent records reload
  into the stack on construction; `persist_history=True` restores history.
- Sound: off by default.  Enable with `SoundPolicy(enabled=True)` or
  `QWAN_STUDIO_SOUND=1|bell|hooks|errors`; hooks are error-contained and the
  bell writes `\a` to a caller-supplied stream (stderr by default).
- Click parity: toast action buttons invoke their action; clicking the body
  dismisses info/success cards only; warning/error bodies do not dismiss.
  Clicks are ignored while `modal_open=True`.
- Center keys: `Up/Down` or `j/k`, `Home/End` (`g/G`), `PageUp/PageDown`,
  `Enter`/`a` action, `d`/`Delete` dismiss record, `c` clear visible, `C`
  clear non-persistent history, `f` cycle severity filter, `u` unread filter,
  `/` search, `x` clear filters, `m` mark all read, `Space` mark selected
  read, `r` retry/reload, `?` inline help, `Esc/q/F8` close.
- Center mouse: wheel moves selection, single click selects and marks read,
  double click activates the first action, footer hints click clear/help/retry/
  filter/search/close, clicks on the scrim close the overlay.

## Rendering and fallbacks

`draw_toast_stack(canvas, plan, queue_or_toasts, kit)` and
`draw_center(canvas, plan, center, queue, kit)` accept any kit exposing
`.s(**style_kwargs)` and `.glyphs` (including the existing shell `RenderKit`).
`make_kit(theme, tier="ansi16", ascii=True, no_color=True)` builds a standalone
kit for 16-colour and monochrome/ASCII fallbacks.  All styles use semantic
tokens (`info`, `success`, `warning`, `error`, `accent`, `text_primary`,
`text_secondary`, `text_muted`, `text_subtle`, `surface_raised`, `elevated`,
`selection`, `border_*`, `background`, `background_alt`) and all symbols use
`ShellGlyphs`; severity glyphs and words, unread words, sticky/paused labels,
selection marker, errors, empty/loading/help states never rely on colour alone.
Progress updates redraw the same card; no animation thread or motion is
required.

Plain fallback helpers: `render_toast_stack_plain(queue)`,
`render_center_plain(center, queue, width=72)`, `NotificationCenter.plain_lines`,
and `NotificationSystem.plain_lines` / `center_plain_lines` produce
ASCII-safe text without Rich.

## Integration sketch

```python
from studio.shell.layout import compute_layout
from studio.shell.canvas import Canvas
from studio.shell.toasts import NotificationSystem, MouseEvent

system = NotificationSystem()          # sound off, store off
system.success("Index built", "1,240 chunks")
system.error("Query failed", "retrieval backend unreachable", code="E_RETRIEVAL")

def draw(width, height):
    plan = compute_layout(width, height)
    canvas = Canvas(width, height)
    system.render(canvas, plan)        # center if open, else toast stack
    return canvas.to_plain()

def on_tick(now, modal_open=False):
    system.tick(now=now, modal_open=modal_open)

def on_key(key):
    return system.handle_key(key)      # F8 opens/closes center when open

def on_mouse(x, y):
    return system.handle_mouse(MouseEvent(x=x, y=y), plan=plan, modal_open=False)
```

Timer safety: call `tick` from the host event loop with the same clock passed
to the constructor (or `now` explicitly); no timers, threads, or focus grabs
are created inside this package.

## Persistence format

`NotificationStore` writes version 1 JSON with `history`, `persistent`, and
`next_id` keys.  `Toast.to_dict()` stores severity, state flags, actions, and
timestamps without callbacks; callbacks are runtime-only and are not restored.
Store writes are atomic and best-effort (failures set `last_error` rather than
raising).  `default_store_path()` honors `QWAN_STUDIO_NOTIFICATION_STORE`,
`QWAN_STUDIO_STATE_DIR`, `XDG_STATE_HOME`, then
`~/.local/state/qwan/studio/notifications.json`.
