# A10 Report — Shell Toast / Notification System (Run 2)

Status: implementation complete (code only; per swarm rules no compile,
build, run, test, lint, or git command was executed). All files are under
`cli/src/shell/toasts/` plus this report. This Run 2 report supersedes the
Run 1 A10 compiler-backend report at the same path.

## Files delivered

| File | Purpose |
|---|---|
| `__init__.py` | Public exports and package docstring/version (`1.0.0`) |
| `severity.py` | `Severity` enum (`debug`, `info`, `success`, `warn`, `error`), alias coercion, priority ordering, display labels |
| `models.py` | `Toast`, `ToastAction`, `ToastProgress`, `ToastState`, `ToastPhase`, dedup-key derivation, action coercion, validation |
| `config.py` | `ToastConfig`, `OverflowPolicy`, `DedupPolicy`, per-severity default timeouts, immutable-style `replace()` |
| `queue.py` | `ToastQueue`: visible stack + pending queue, per-severity and total stacking limits, priority promotion, overflow eviction candidates |
| `animation.py` | `MotionSpec`, `AnimationTrack`, `MotionController` (enter/exit easing, slide/fade geometry), `detect_reduced_motion` |
| `theme.py` | `ToastTokenResolver`, `SeverityStyle`, colour/glyph fallback tables, optional design-module token lookup, ASCII glyph mode |
| `history.py` | `HistoryRecord`, `HistoryStore` with atomic JSON persistence, lifecycle tracking, filtering, caps, persistent-notification replay, corrupt-file quarantine |
| `manager.py` | `ToastManager` + `ToastEvent`: notify/dedupe/queue/show/dismiss, timers, pause/resume hover & action pausing, action callbacks (sync + async), progress toasts, history wiring, restore, animations, listeners, optional background ticker |
| `render.py` | `RichToastRenderer` (Rich panels/stacks/history table, progress bars), `PlainToastRenderer`, shared formatting helpers, `render_notification` one-shot helper |
| `widget.py` | `ToastHost` Textual container + `ToastWidget` card + action `Button`s, hover/action pause wiring, tick-driven timer/animation refresh, signature-based widget reconciliation; clear `ImportError` placeholders when Textual is absent |

## Requirements mapping

- **Severity levels**: `Severity.DEBUG/INFO/SUCCESS/WARN/ERROR` with string
  coercion (`warning`, `err`, `ok`, `trace`, …), priority and labels.
- **Queue with stacking limits**: `ToastConfig.max_visible`,
  `max_visible_per_severity`, `max_pending`; overflow policies `QUEUE`
  (default), `DROP_OLDEST`, `DROP_NEWEST`, `DROP_LOWEST_PRIORITY`; pending is
  promoted by severity priority then sequence, skipping severity-blocked items.
- **Auto-dismiss timers with pause-on-hover/action**: deadlines tracked as
  `Toast.remaining`, decremented in `ToastManager.tick()`; pause reasons are a
  set (`hover`, `action_hover`, `action`) so overlapping pauses are safe and
  resuming one does not lose another. Pausing advances timers to the exact
  pause instant so paused wall time is not counted. Configurable
  `pause_on_hover` / `pause_on_action`.
- **Action buttons/callbacks**: `ToastAction(id, label, callback, closes,
  primary, disabled, shortcut)`; `ToastManager.trigger_action()` supports
  callbacks accepting `()`, `(toast)`, or `(toast, action)`, awaits async
  callbacks when an event loop is running, pauses the toast during execution,
  records errors in `last_action_error`, and dismisses after completion when
  `closes=True`. `bind_action` / `rebind_action` attach callbacks to restored
  actions.
- **History store with persistent notifications**: every notification is
  recorded in `HistoryStore` with lifecycle `active`/`dismissed`/`expired`/
  `replaced` and dismiss reason; atomic JSON writes (tmp + `os.replace`),
  configurable caps (`max_history`, separate `max_persistent_history`), query
  filters (severity, text, source, lifecycle, time range, limit), and default
  path `$QWAN_TOAST_HISTORY` → `$QWAN_STATE_DIR/toasts/history.json` →
  `$XDG_STATE_HOME/qwan/toasts/history.json` → `~/.qwan/toasts/history.json`.
  Persistent toasts (`persistent=True` or `persistent_severities`) never
  auto-dismiss, are marked active until dismissed, survive restarts and replay
  via `restore_persistent()` or `ToastConfig.auto_restore_persistent`.
- **Deduplication**: content-derived key when `dedup_key` is omitted; active
  duplicate detection within `dedup_window`; policies `REFRESH` (default:
  bump count, refresh timer, merge new actions/metadata/progress), `IGNORE`
  (return existing untouched), `REPLACE` (dismiss old as replaced, show new).
- **Progress toast**: `ToastManager.progress(...)` creates a sticky toast with
  `0..1` or indeterminate state; `update_progress(...)` updates value, label,
  message, severity and auto-completes at `1.0`; `complete_progress(...)`
  marks success/failure, updates severity, starts the completion timer;
  `cancel_progress(...)` dismisses as cancelled or clears progress.
- **Animations / reduced motion**: `MotionController` provides eased
  enter/exit tracks with opacity and slide offsets; reduced motion is detected
  from config override, `QWAN_REDUCED_MOTION` / `REDUCED_MOTION` / `NO_MOTION`,
  `TERM=dumb`, or optional `design.motion` helpers, and collapses motion to
  instant visibility. `set_reduced_motion()` supports runtime changes.
- **Textual widget container**: `ToastHost(manager)` mounts `ToastWidget`
  cards for visible toasts, updates/reconciles on manager events, ticks timers
  and animations via `set_interval`, exposes real `Button`s for actions, pauses
  on hover/action hover, and unsubscribes/stops cleanly on unmount. Supports
  `renderer=` injection.
- **Rich fallback renderer**: `RichToastRenderer` renders panels, stacks and a
  history table with progress bars and action hints; degrades to plain text if
  Rich is unavailable. `PlainToastRenderer` provides width-aware text output
  and history lines. `render_notification()` is a one-shot helper for simple
  CLI commands.

## Public contracts / integration notes

- Import path: `shell.toasts` (source root `cli/src/`). Textual and Rich are
  imported defensively so `shell.toasts` stays importable in non-TUI or
  dependency-light environments; instantiating `ToastHost`/`ToastWidget`
  without Textual raises a clear `ImportError`.
- Design tokens/glyphs are never hardcoded in renderers: both renderers go
  through `ToastTokenResolver` (`shell.toasts.theme`). It supports constructor
  `overrides` (dotted keys like `toast.info.color`), a custom
  `token_lookup(kind, severity)` hook, and best-effort lookups against
  `design.tokens` / `design.theme` / `design.glyphs` using common callables
  (`get_token`, `resolve`, …) or mapping tables. `set_token_resolver()` can
  install an integrator resolver process-wide; `ascii_mode_enabled()` honours
  `QWAN_ASCII_GLYPHS` and `TERM=dumb`. Defaults are neutral fallbacks only.
- Clocks are injectable (`monotonic=`, `wall_clock=`) for deterministic
  embedding/testing. `ToastManager.subscribe(callback)` emits `ToastEvent`s
  (`notified`, `shown`, `queued`, `deduplicated`, `restored`, `updated`,
  `progress`, `action`, `dismissed`, `dropped`, `animation`,
  `history_cleared`).
- Lifecycle: `manager.tick()` must be called by a UI loop or
  `start_auto_tick()` (daemon thread) for auto-dismiss/animation progress.
  `ToastHost` runs its own `set_interval` tick and does not require the
  background thread.
- Default timeouts: debug 3s, info 5s, success 4s, warn 8s, error sticky
  (`None`); persistent notifications override any timeout to sticky. Errors
  are sticky by default but are only persisted across restarts when
  `persistent=True` or listed in `persistent_severities`.
- Progress completion default: success auto-dismisses after
  `progress_complete_timeout` (3s default); failure follows the severity
  timeout (sticky by default).

## Open items / handoff

- Design modules (`design.tokens`, `design.glyphs`, `design.motion`) were not
  present in the checkout when this package was authored; the resolver hooks
  above let the integrator wire exact token names/API without edits to the
  toast renderers.
- No pyproject/packaging files were touched (reserved to A44/A36); the package
  expects `cli/src` on `sys.path` as `shell.toasts`.
