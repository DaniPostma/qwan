# A18 Report — Run 2 `qwan train` Live TUI Dashboard

Owner: A18 (Run 2, Wave 3, retry). Paths written:
`cli/src/commands/train/tui/` and `docs/swarm/A18-report.md`.
No build, compile, run, test, lint, check, or git command was executed; all
verification was limited to manual file inspection against Python 3.10+ and
the Textual/Rich API surface.

## Shipped files

| File | Purpose |
|------|---------|
| `cli/src/commands/train/tui/__init__.py` | Public package exports: launch API, app, store, feeds, events, themes, widgets, palette. |
| `cli/src/commands/train/tui/models.py` | UI-agnostic contracts: `RunStatus`, `LogLevel`, `MetricPoint`, `SeriesSpec`, `DEFAULT_SERIES`, `RunConfig`, `RunState`, `LayerMetric`, `CheckpointInfo`, `LogEntry`, `ThroughputStats`, `TrainEvent` factory methods, metric-key normalization, number/duration/percent/axis formatters. |
| `cli/src/commands/train/tui/series.py` | Pluggable, bounded, thread-safe `SeriesStore` (register specs, append/append_point/extend, latest/min-max/step ranges, snapshot). Charts read only this interface; native trainers can write directly into it or via events. |
| `cli/src/commands/train/tui/store.py` | Observable `TrainStore`: run state, metrics+matching run fields, per-layer dict, checkpoint list, bounded log deque, subscriptions, event ingestion (`apply_event`/`apply_events`), filtered logs, snapshot. |
| `cli/src/commands/train/tui/feed.py` | `TrainingFeed`/`TrainController` protocols; deterministic `DemoFeed`; thread-safe `QueueFeed` with `push`/`push_many`, optional `poll_events`/`drain_events` controller pull, and control delegation. |
| `cli/src/commands/train/tui/theme.py` | `Theme` dataclass and built-in `dark`, `qwan`, `light`, `high_contrast` themes; aliases, cycle helper, `theme_from_mapping` for shell token injection. |
| `cli/src/commands/train/tui/charts.py` | Pure Rich chart renderer: braille-resolution multi-series line charts with auto scaling, log-scale support, legends, y-axis ticks, x step bounds, empty states; Unicode sparkline helper. |
| `cli/src/commands/train/tui/widgets.py` | Textual widgets: header (DEMO/LIVE badge, status), run status panel, live loss/LR/grad-norm charts, step/epoch progress bar, throughput/token stats with sparkline, sortable per-layer table, selectable/loadable checkpoint list, filterable/searchable scrolling log stream, keybinding footer. |
| `cli/src/commands/train/tui/palette.py` | Self-contained `Ctrl+P` command palette modal (`PaletteCommand`, `CommandPaletteScreen`) with type-to-filter, arrow selection, Enter execution; `?` help overlay (`HelpScreen`). |
| `cli/src/commands/train/tui/app.py` | `TrainTUIApp` full-screen Textual app: layout/CSS, resize handling (`compact`/`short` classes), feed polling timer, controls, search input, themes, palette/help, feed-error handling, `create_train_app`, `launch_train_tui`, `launch_train_tui_async`. |
| `cli/src/commands/train/tui/__main__.py` | Standalone demo entry point (`python -m commands.train.tui`) with CLI flags for steps/theme/rate. |

## Integration API for A17

```python
from commands.train.tui import (
    launch_train_tui, create_train_app, launch_train_tui_async,
    RunConfig, TrainEvent, QueueFeed, DemoFeed, TrainStore, SeriesStore,
    PaletteCommand,
)

# Demo dashboard (works before native backend)
launch_train_tui(
    config=RunConfig(run_name="my-run", model_name="qwan-tiny-64m"),
    theme="dark", poll_interval=0.25,
)

# Native backend with controller object
launch_train_tui(config=run_cfg, controller=trainer, theme="qwan")

# Or build app for custom event pumping
app = create_train_app(config=run_cfg, controller=trainer)
# from any thread:
app.feed.push(TrainEvent.metric("loss/train", loss, step=step))
app.feed.push(TrainEvent.layer({"layer": "block.0.attn", "loss": l, "grad_norm": g, "lr": lr}))
app.feed.push(TrainEvent.log(f"step {step} loss {loss:.4f}", "info"))
app.feed.push(TrainEvent.checkpoint({"id": "step-100", "step": 100, "loss": loss, "path": "..."}))
app.feed.push(TrainEvent.throughput({"tokens_per_sec": tps, "total_tokens": tokens}))
app.feed.push(TrainEvent.progress(step=step, epoch=epoch, elapsed=elapsed, eta=eta))
app.feed.push(TrainEvent.status("completed"))
```

- `launch_train_tui(...)` is keyword-only and returns `TrainTUIApp.run()`'s
  result. `create_train_app(...)` does not start Textual.
- `controller` methods used: `pause()`, `resume()`, `stop()`,
  `load_checkpoint(id)`; optionally `initial_state()`, `poll_events()` /
  `drain_events()`, `close()`. Falsy return rejects a control request.
- Feed/event adapter: `QueueFeed(controller=...)`; events are `TrainEvent`
  dataclasses with `kind` in `metric`, `layer`, `log`, `status`, `checkpoint`,
  `throughput`, `progress`, `config`, `error`, plus convenience constructors.
- Coefficients accepted: `RunConfig`, mapping, or argparse namespace via
  `coerce_config`. `run_name` overrides `config.run_name`.
- `store` and `feed` can be injected to share state; `SeriesStore` can be
  written directly from a backend or shared across views (open `app.store.series`).
- Custom palette commands: pass `extra_commands=[PaletteCommand(...)]` or call
  `app.register_command(...)`; `app.command_entries()` returns the current
  entries including dynamic pause/resume/stop/theme/checkpoint/log actions for
  A09 shell palette integration.
- A17 can omit `controller` entirely to ship the demo dashboard immediately;
  `demo=False` can force the LIVE badge when using a custom non-demo feed.

## Features delivered

- Full-screen Textual dashboard: header banner, run status/config facts,
  three live charts (loss train/val, learning rate, grad norm), progress +
  epoch bars, throughput/token stats, per-layer metrics table, checkpoint
  timeline/list, searchable/filterable colorized log stream, footer key hints.
- Pluggable series store (`SeriesStore`) with bounded retention and
  auto-registration/metadata for unknown backend metric keys.
- Per-layer table sortable by layer/loss/grad/weight/LR (`m`), responsive
  column hiding based on width, warning/danger colors for high grad norms.
- Checkpoint list with keyboard selection (`↑/↓`, `j/k`, Home/End), Enter to
  load via feed/controller, auto-follow of latest checkpoint until the user
  navigates, kind badges (`init`/`step`/`best`/`final`…), loss/size/time.
- Log stream: `/` focuses search box; live substring search over message,
  source, level, step with match highlighting; `l` cycles minimum level
  ALL/INFO/WARNING/ERROR/DEBUG; `f` toggles follow; scrolling via
  arrows/PgUp/PgDn/Home/End; Esc clears search/filter.
- Keybindings: `p` pause, `r` resume, `s` stop, `c` load checkpoint, `t` cycle
  theme, `g` chart log scale, `m` layer sort, `/` search, `l` level, `f`
  follow, `Esc` clear, `?` help, `Ctrl+P` command palette, `q` quit.
- Command palette: filterable modal with dynamic commands plus externally
  registered commands; disabled Textual built-in palette conflict via binding.
- Theme support: four built-in themes; `t` cycles; runtime screen/input/chart
  recolor; `Theme`/`theme_from_mapping` for shell token injection.
- Resize handling: `on_resize` toggles `compact` (width < 100) and `short`
  (height < 32) CSS classes; charts, tables, headers, logs adapt to widget
  dimensions; narrow layout stacks status/charts/mid sections.
- Mock/demo feed: deterministic seeded loss/LR warmup+cosine/grad-norm/val
  loss/per-layer metrics/throughput/logs/checkpoints, epoch boundaries,
  warning spike window, best/final checkpoints; wall-clock paced, pausable,
  resumable, stoppable, checkpoint-loadable; explicitly badged `DEMO DATA`.
- Error handling: feed poll exceptions mark the run FAILED, add a UI error log
  and footer message without crashing the dashboard; control failures are
  announced; fatal `error` events are handled by the store.

## Known limits / notes

- No runtime verification was possible under swarm rules. The code targets
  current Textual `App`/`Widget`/`ModalScreen` APIs (`compose`, `render`,
  `BINDINGS`, `set_interval`, `Input.Changed`); if an older pinned Textual is
  selected by A36/A01, verify `ModalScreen.dismiss`, `set_class`, and
  `App.call_after_refresh` signatures.
- The checkpoint list is a compact windowed list rather than a graphical
  timeline bar to stay readable in small terminals; kind badges and step order
  convey the timeline.
- Loading a checkpoint pauses the run and requires `r` to resume by design.
- Model-specific knobs (precision, optimizer options) are displayed from
  `RunConfig`; unknown extra config keys are ignored by `coerce_config`.
- No files outside the claimed TUI directory and this report were modified.
