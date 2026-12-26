# A33 Report — Studio Training Dashboard TUI

Owner: A33 (Studio: Train). Paths written:
`cli/src/studio/train/` and `docs/swarm/A33-report.md`.

**Verification:** Per swarm rules, no build, compile, run, test, check, linter,
or git command was executed. Verification was limited to static review of the
written files. The standalone demo path, Textual layout, and JSONL adapter
should be smoke-tested during integration when runs are permitted.

## Files shipped

| File | Purpose |
|------|---------|
| `cli/src/studio/train/__init__.py` | Public package API. Core store/adapters/charts/snapshot/render export eagerly; Textual symbols (`TrainScreen`, `TrainDashboardApp`, `build_train_screen`, `run_standalone`, `main`) resolve lazily so non-TUI consumers don't need Textual imported. |
| `cli/src/studio/train/__main__.py` | `python -m studio.train` entry point. |
| `cli/src/studio/train/models.py` | Dataclasses & status/metric normalisation: `TrainConfig`, `MetricPoint`, `MetricSeries`, `RunSummary`, `CheckpointInfo`, `LogEntry`, `TrainRunState`, `TrainStoreState`, `checkpoint_delta`; JSON to/from dict with non-finite floats handled. |
| `cli/src/studio/train/util.py` | Portable mulberry32 `DeterministicRNG` (same algorithm as Run 1 Studio), gaussian noise, `lr_at_step` warmup+cosine schedule, `push_point`, `recompute_summary`, formatting helpers, strict JSON helpers. |
| `cli/src/studio/train/demo.py` | Deterministic demo generator (completed `qwan-tiny`, live `running` `qwan-small`, failed high-LR sweep) matching Run 1 Studio traces, plus `make_live_demo_run` for the New demo action and `evaluate_demo_at` for the live feed. All demo runs are `is_demo=True`, `source="demo"`, logs prefixed `[DEMO DATA]`. |
| `cli/src/studio/train/hooks.py` | Optional control hook contract `TrainControlHooks` (`start`, `pause`, `resume`, `stop`, `load_checkpoint`, `snapshot`), `CallbackHooks`, `CompositeHooks`, `dispatch_hook`. |
| `cli/src/studio/train/store.py` | Observable `RunStore`: run/metric/checkpoint/log ingestion, selection, checkpoint compare (up to 4), search agnostic; run controls invoke hooks with error capture; snapshot export; listener errors isolated; `max_logs_per_run` ring per run. |
| `cli/src/studio/train/adapters.py` | `MockTrainerFeed` deterministic timer-driven demo simulation; `TrainerMetricsAdapter` normalises trainer dict/object events; `CallbackTrainerAdapter` callback-oriented helpers; `JSONLTrainerAdapter` incremental JSONL tailer. |
| `cli/src/studio/train/charts.py` | Pure-text charts: `sparkline`, `progress_bar`, multi-series `block_plot` on a 2x4-dot Braille canvas (colored via Rich `Text`), ASCII fallback, log/linear scale, NaN gaps, axis labels, legends, `line_plot` plain-string wrapper. |
| `cli/src/studio/train/logs.py` | `LogFilter` (level threshold, case-insensitive query or regex when wrapped `/.../`, step range, tail), level cycling, line formatting, level inference. |
| `cli/src/studio/train/render.py` | Rich-text renderers shared by widgets and plain fallback: top bar, run controls/fact chips/progress, KPI metric cards, loss/LR/grad chart sections, run list with sparklines, checkpoint list/detail/compare table with deltas, log lines, footer, `render_text_dashboard` / `render_text_dashboard_plain`. |
| `cli/src/studio/train/snapshot.py` | Snapshot schema `qwan.studio.train.snapshot.v1`: `build_snapshot` (series downsampling, log tail), atomic `write_snapshot`, `export_snapshot`, `parse_snapshot`, `snapshot_to_state` replay, `snapshot_to_text`. |
| `cli/src/studio/train/widgets.py` | Textual widgets: `TopBar`, `LineListBody` (focusable scrollable line list with row click mapping), `RunListPanel` (search + status filter), `ControlsPanel` (buttons + progress), `MetricChartPanel` (KPI cards + charts, `l` toggles linear/log, `+/-` chart height), `CheckpointPanel` (select/compare/load keys + buttons), `LogPanel` (filter input + level cycle + RichLog), `SplitHandle` and `SplitPane` (draggable and keyboard/`[`/`]` resizable horizontal/vertical splits). |
| `cli/src/studio/train/screen.py` | Reusable `TrainScreen(Screen)`: composes top bar, controls, nested resizable splits (left runs/checkpoints, right metrics/logs), footer hints; subscribes to store; optional demo feed timer + adapter polling; bindings `g/p/r/s/e/n/ctrl+r/[/]/q`. `build_train_screen(...)` factory. |
| `cli/src/studio/train/app.py` | Standalone `TrainDashboardApp(App)`, `run_standalone`, argparse CLI `main()` with `--plain`, `--snapshot-json`, `--jsonl`, `--snapshot`, `--no-demo`, `--no-tick`, `--scale`, `--chart-height`, `--ascii`, `--width`, `--steps-per-tick`, `--tick-seconds`. |

## Feature checklist

- **Run selector/list:** searchable/filterable run list with status glyphs, progress bars, step/loss/LR/val metrics, per-run loss sparkline, selected highlight, keyboard (`up/down/j/k/home/end/enter`) and mouse row click.
- **Live charts:** loss (train + validation), learning rate, grad norm rendered as sparklines plus multi-series Braille block plots (ASCII fallback), linear/log scale toggle, NaN gaps for diverged runs, axis labels/legends.
- **Metric panels:** KPI cards for step, progress, loss, learning rate, grad norm, tokens/sec, ETA, val loss, with divergence/overflow warning styling.
- **Epoch/step progress:** epoch/step/progress bar/ETA/elapsed line in controls and run rows.
- **Checkpoints:** list with kind badge/size/losses, detail (path, epoch, LR, tokens, saved time, tags), multi-select compare (up to 4) with deltas vs baseline; select, compare toggle, clear, load/resume hook; keys + buttons.
- **Log tail:** per-run log ring, filter input (substring, or `/regex/`), level cycle debug→info→warn→error, tail cap, RichLog output.
- **Run controls:** Start/Restart, Pause, Resume, Stop, New demo, Export buttons + hotkeys. Store transitions run state and calls optional user hooks; hook exceptions become notices (start aborts, pause/resume/stop still apply locally, load aborts).
- **Mock deterministic feed:** seeded mulberry32 demo runs; feed advances running demo runs by deterministic steps, records train/val loss/LR/grad/tokens, periodic checkpoints, log lines, and completion. No thread is spawned; the screen interval drives `tick()`.
- **Real trainer adapter:** `TrainerMetricsAdapter.ingest()` accepts dicts/callback objects with event types `train.run`, `train.metric`, `train.status`, `train.checkpoint`, `train.log` (plus implicit metric/log/status inference), maps common metric aliases (`train_loss`, `learning_rate`, `grad_norm`, `tokens/sec`, etc.) and status aliases (`done`, `error`, …). `JSONLTrainerAdapter` tails a JSONL file incrementally; `CallbackTrainerAdapter.step()` ingests metric mappings.
- **Resizable split panes:** `SplitPane` (horizontal/vertical) with draggable `SplitHandle`, keyboard arrows on the focused handle, and screen `[`/`]` horizontal resize. Layout has a main horizontal split and vertical splits on both sides.
- **Export snapshot:** Export button/hotkey writes atomic JSON snapshot to `store.export_path` (defaults to `$QWAN_TRAIN_SNAPSHOT` or `./qwan-train-snapshot.json`), optionally calls `snapshot` hook, and shows notice. Plain CLI `--snapshot-json` prints snapshot for automation.
- **Reusable + standalone:** `TrainScreen` is a `Screen` subclass usable by A30; standalone `TrainDashboardApp` / `python -m studio.train`; non-TUI `render_text_dashboard_plain` / `--plain` fallback uses Rich only.

## Contracts for A30 / integration

```python
from studio.train import (
    RunStore, MockTrainerFeed, JSONLTrainerAdapter, CallbackHooks,
    TrainConfig, TrainScreen, build_train_screen,
    render_text_dashboard_plain, export_snapshot,
)

# Reuse inside the studio shell app:
store = RunStore(seed_demo=True, hooks=hooks, export_path="out/train-snapshot.json")
screen = TrainScreen(store, auto_tick=True, tick_seconds=0.9)
app.push_screen(screen)

# Or factory:
screen = build_train_screen(store, hooks=hooks, snapshot_path="out/train-snapshot.json")

# Real trainer JSONL feed:
store = RunStore(seed_demo=False)
adapter = JSONLTrainerAdapter("metrics.jsonl", store)
screen = TrainScreen(store, adapter=adapter, auto_tick=True)

# Callbacks:
hooks = CallbackHooks(
    start=lambda run_id, config: trainer.start(run_id, config),
    pause=lambda run_id: trainer.pause(run_id),
    resume=lambda run_id: trainer.resume(run_id),
    stop=lambda run_id: trainer.stop(run_id),
    load_checkpoint=lambda run_id, ckpt: trainer.load(run_id, ckpt),
    snapshot=lambda payload, path: None,
)

# Headless:
print(render_text_dashboard_plain(store, width=120))
```

- `RunStore.subscribe(listener)` receives the `TrainStoreState` and returns an
  unsubscribe callable. `store.get_state()`, `store.get_selected_run()`,
  `store.select_run(run_id)`, `store.select_checkpoint(run_id, cp_id)`,
  `store.toggle_compare_checkpoint(run_id, cp_id)`, `store.clear_compare(run_id)`,
  `store.start_run/pause_run/resume_run/stop_run/load_checkpoint`,
  `store.create_demo_run()`, `store.ingest_metric/batch`, `store.add_checkpoint`,
  `store.append_log`, `store.set_notice`, `store.set_bridge_connected`,
  `store.export_snapshot(path=None)` are the stable API.
- `TrainScreen.__init__` accepts `store=None`, `hooks=None`, `feed=None`,
  `adapter=None`, `auto_tick=True`, `tick_seconds=0.9`, `steps_per_tick=8`,
  `snapshot_path=None`, `unicode=True`, `chart_scale="linear"`,
  `chart_height=10`, `state=None` (rehydrate from `TrainStoreState`). It does
  not take/require any argv; A30 can push it into an existing `App` and remove
  the `q` binding or intercept quit if the host app owns app exit.
- Textual dependency is lazy at package import; `RunStore`, adapters, charts,
  render, snapshot, and `--plain` only require Rich (and stdlib). `--plain`
  output can be captured with `render_text_dashboard_plain`.
- Snapshot schema: `qwan.studio.train.snapshot.v1`; top-level keys `schema`,
  `generated_at`, `revision`, `selected_run_id`, `demo_mode`,
  `bridge_connected`, `notice`, `runs[]`. Each run includes config, summary,
  checkpoints, selected/compare ids, downsampled `series[]` (`total_points`,
  `downsampled` flags), sparkline, and log tail. Non-finite floats serialize as
  `null` (strict JSON). `snapshot_to_state(parse_snapshot(text))` replays it.
- Design note: CSS uses Textual theme variables (`$surface`, `$panel`,
  `$text`, `$text-muted`) and Rich named colours; no hardcoded hex palette.
  A30/themes can override widget CSS to match design tokens if desired.

## Known limits / follow-ups

- Untested at runtime due to swarm rules; verify Textual CSS/API against the
  pinned Textual version during integration (`Button.label` assignment,
  `RichLog(wrap=...)`, mouse capture on `SplitHandle`, `Screen` CSS selectors).
- Demo feed updates only running demo runs; real trainer runs rely on adapter
  events (there is no subprocess trainer launcher in this screen).
- `snapshot_to_state` replays exported series/logs; live adapter state (hooks,
  trainer handle) is not serialized.
- Mouse row clicking on run/checkpoint lists assumes one rendered line per text
  row and no wrapped lines (wide/narrow widths truncate lines instead of
  wrapping). Keyboard navigation is the primary interaction path.
- Marking a single checkpoint for compare shows a prompt to select a second;
  deltas appear once at least two checkpoints are marked (ordered by selection,
  first is baseline).
