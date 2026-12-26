# A17 — `qwan train` (Run 2) report

**Owner:** A17
**Scope:** `cli/src/commands/train/` excluding `cli/src/commands/train/tui/` (owned by A18).
**Deliverable status:** complete (10 Python modules, no TODO/FIXME stubs).

> Verification note: per Run 2 hard rules this agent did **not** execute any
> compile/build/run/test/lint/check or git command. Verification was limited to
> manual inspection of every file (imports, syntax, control flow, and cross-module
> contracts). No runtime result is claimed.

## Shipped files

| File | Responsibility |
| --- | --- |
| `cli/src/commands/train/__init__.py` | Public API re-exports; `run`/`handle` aliases for `run_train`; TUI hook re-export. |
| `cli/src/commands/train/cli.py` | argparse parser (`add_train_arguments`, `build_parser`, `TrainArgumentParser`), `run_train`, `main`, human/JSON error and summary emission, dry-run output, TUI dispatch. |
| `cli/src/commands/train/config.py` | `TrainConfig` dataclass, aliases/coercion, layered merge (defaults < `qwan.toml` < `QWAN_TRAIN_*` < CLI), minimal TOML parser fallback for Python 3.10, `runner_arguments()`. |
| `cli/src/commands/train/errors.py` | `ExitCode` IntEnum, `Diagnostic`, `TrainError` hierarchy, `map_returncode`, `signal_exit_code`. |
| `cli/src/commands/train/log_parser.py` | `TrainEvent`, tolerant JSONL + human `key=value` parser, ANSI stripping, `LogParser`, `parse_stream`. |
| `cli/src/commands/train/process.py` | Executable discovery, `RunnerSpec`, `ProcessLauncher`/`SubprocessLauncher`, `ProcessHandle`/`SubprocessHandle`, `SignalManager`, `SubprocessTrainRunner`, `CallableTrainRunner`, `run_process`, `run_training`. |
| `cli/src/commands/train/checkpoints.py` | Checkpoint metadata/sidecar discovery, resume resolution, history discovery, `RunHistoryWriter`, `make_run_id`. |
| `cli/src/commands/train/validation.py` | `validate_config`, `validate_or_raise`, `DryRunPlan`, `build_dry_run_plan`. |
| `cli/src/commands/train/render.py` | `MetricsTracker`, `build_summary`, plain/JSON/Rich-log/Rich-Live renderers, `create_renderer`. |
| `cli/src/commands/train/tui_bridge.py` | Lazy A18 TUI loader/launcher (`load_train_tui`, `is_train_tui_available`, `launch_train_tui`). |

No files outside the owned paths were modified.

## Command flags

Positional: `SPEC` (optional, alias of `--spec`).

Core: `--spec PATH`, `--dataset PATH`, `--epochs N`, `--batch-size N`, `--lr RATE`, `--min-lr RATE`.

Optimizer / clipping: `--optimizer {sgd,adam,adamw}` (aliases `adam_w`, `adam-w`), `--weight-decay F`, `--momentum F`, `--nesterov`, `--beta1/--beta2/--eps`, `--max-grad-norm F`, `--max-grad-value F`.

Schedule: `--schedule {constant,linear,cosine,cosine_warm_restarts,step,inverse_sqrt}` plus aliases (`const`, `none`, `warmup_decay`, `step_decay`, `inv_sqrt`, `cosine_restarts`, `warm_restarts`), `--warmup-steps`, `--total-steps`, `--decay-steps`, `--decay-rate`, `--power`, `--restart-period`, `--restart-mult`, `--cycle-min-lr`.

Run control: `--checkpoint-dir DIR` (default `checkpoints`), `--resume [PATH|latest]` (bare `--resume` = `latest`), `--seed N`, `--precision {fp32,fp16,bf16}` (aliases `float32`, `f32`, `full`, `float16`, `f16`, `half`, `bfloat16`), `--device {cpu,auto}` (aliases `default`, `host`), `--cpu`, `--grad-accum N`, `--eval-every N`, `--log-format {human,plain,json,jsonl}` (aliases `pretty`, `rich`, `text`, `ndjson`, `json-lines`), `--log-every N`, `--max-seq-len N`, `--objective {causal,mlm}` (aliases `causal_lm`, `autoregressive`, `masked`, `masked_lm`), `--shuffle` / `--no-shuffle`, `--drop-last`, `--early-stop-patience N`, `--checkpoint-every-steps N`, `--checkpoint-every-epochs N`, `--keep-history` / `--no-history`.

Output / UI: `--json`, `--no-tui`, `--live` (one-shot Rich Live dashboard), `--dry-run`.

Meta: `--config PATH`, `--runner PATH`.

All argparse options use `SUPPRESS` defaults so only explicitly supplied flags
enter the merge layer.

## Configuration precedence and sources

`defaults < qwan.toml < QWAN_TRAIN_* environment < CLI flags`.

- `qwan.toml` discovery: `--config PATH` → `$QWAN_CONFIG` → nearest `qwan.toml`
  walking up from `cwd`/process cwd.
- Reads the `[train]` table; if absent, accepts top-level scalar keys that map
  to known train fields (does not pull unrelated tables such as `[compile]`).
- Key aliases include `model`/`model_spec` → `spec`, `data`/`data_dir` → `dataset`,
  `learning_rate`/`base_lr` → `lr`, `scheduler`/`lr_schedule` → `schedule`,
  `ckpt_dir`/`checkpoint_directory` → `checkpoint_dir`, `resume_from`/`checkpoint`
  → `resume`, `dtype` → `precision`, `grad_accum_steps` → `grad_accum`,
  `eval_interval` → `eval_every`, `format` → `log_format`, etc.
- Env: `QWAN_TRAIN_<FIELD>` (case-insensitive field names with `_` or `-`).
  Special: `QWAN_TRAIN_TUI=false` maps to `no_tui=true`; `QWAN_TRAIN_JSON=true`
  triggers JSON error output; `QWAN_TRAIN_BIN` selects the runner binary;
  `QWAN_NO_TUI=true` disables TUI dispatch; `QWAN_DEBUG=true` prints tracebacks.
- Unknown TOML keys / unknown `QWAN_TRAIN_*` env vars produce non-fatal
  warnings; invalid values or bad syntax produce config errors (exit 3).
- `--cpu` forces `effective_device == "cpu"`.
- Python 3.11+ uses stdlib `tomllib`; Python 3.10 uses the built-in minimal TOML
  subset parser (comments, tables, dotted keys, inline tables, arrays, strings,
  numbers, booleans).

## Native runner contract

The runner is the self-based C++ `qwan-train` executable. Discovery order:

1. `--runner` / `runner` config key.
2. `$QWAN_TRAIN_BIN`.
3. Repository/cwd build candidates: `build/qwan-train`, `build/bin/qwan-train`,
   `build/train/qwan-train`, `build/Release/qwan-train`, `build/Debug/qwan-train`,
   `bin/qwan-train`.
4. `qwan-train` on `$PATH`.

An explicit configured runner that cannot be resolved does not silently fall
back to another binary.

`TrainConfig.runner_arguments()` builds the deterministic argv tail and
`build_runner_spec()` prepends the resolved executable. Selected options are
emitted explicitly so the native runner does not need to guess defaults:

```
<executable> --spec S --dataset D --epochs N --batch-size N --lr R --min-lr R
--optimizer NAME --weight-decay F [sgd: --momentum F --nesterov]
[adam|adamw: --beta1 F --beta2 F --eps F] --max-grad-norm F --max-grad-value F
--schedule NAME --warmup-steps N --total-steps N
[step: --decay-steps N --decay-rate F] [inverse_sqrt: --power F]
[cosine_warm_restarts: --restart-period F --restart-mult F --cycle-min-lr R]
--checkpoint-dir DIR [--resume PATH] --seed N --precision DTYPE --device cpu
[--cpu] --grad-accum N --eval-every N --log-format human|plain|jsonl
--log-every N --max-seq-len N --objective NAME [--no-shuffle] [--drop-last]
--early-stop-patience N --checkpoint-every-steps N --checkpoint-every-epochs N
```

`--log-format` passed to the runner is `plain` or `jsonl` when configured,
otherwise `human` (`--json` and `human` both request human runner output while
the Python side formats/aggregates). The child also receives
`QWAN_TRAIN_LOG_FORMAT=<config.log_format>` and `PYTHONUNBUFFERED=1`, runs with
stdin `/dev/null` unless a stream is injected, and is started in a new session
/ process group on POSIX.

### Log contract

Parsed by `log_parser.py`, tolerating both JSONL and human `key=value` lines:

- Events kinds: `train`/`metric`, `eval`, `checkpoint`, `error`, `status`,
  `log`, `raw`.
- Recognised keys/aliases: `step`/`global_step`, `epoch`, `loss`/`train_loss`,
  `eval_loss`/`val_loss`/`validation_loss`, `lr`/`learning_rate`,
  `grad_norm`/`gnorm`, `tokens_per_sec`/`tok/s`/`tps`, `valid_tokens`/`tokens`,
  `elapsed`/`elapsed_s`, `eta`/`eta_s`, `checkpoint`/`path`/`ckpt`,
  `checkpoint_kind`, `message`/`msg`.
- Human lines may use prefixes `[train]`, `train:`, `[eval]`, `eval:`,
  `[checkpoint]`, `checkpoint:`, `error:`, `status:`, or plain `key=value`.
- JSON objects may be flat events or wrapped `{"type": ..., "payload": {...}}`;
  `type`/`event`/`kind` are normalised (e.g. `train.metric` → `train`).
- ANSI escapes are stripped; unknown lines become `raw` events and are still
  forwarded to renderers.
- `TrainEvent.to_dict()` is JSON-serialisable and reused for history records.

### Subprocess abstraction and signals

- `ProcessLauncher.launch(RunnerSpec, stdin=...) -> ProcessHandle` is the
  injectable boundary; `SubprocessLauncher` is the default using
  `subprocess.Popen(text=True, utf-8)` with piped stdout/stderr.
- Reader threads pump both streams into a queue; `run_process` parses lines in
  arrival order, records events, and invokes `on_event` (callback failures are
  collected as warnings, never aborting the run).
- `SignalManager` temporarily installs SIGINT/SIGTERM/SIGBREAK handlers on the
  main thread and restores them afterwards. The first signal is forwarded to
  the child process group; a second signal escalates to `kill()`.
- Ctrl-C / SIGINT maps to exit 130; SIGTERM maps to 143. Child return codes are
  mapped through `map_returncode` (0 → 0, 1..7 → matching `ExitCode`, signal
  codes → 130/143, other non-zero → 7).
- `CallableTrainRunner` adapts an in-process callable/binding with the same
  event and `ProcessResult` contract.

## Renderers

`create_renderer(config, stdout=, stderr=)` selects:

- `--json`: logs go to **stderr** (`PlainRenderer` for human/plain, `JsonRenderer`
  for json/jsonl) so stdout carries exactly one final JSON document.
- `--log-format json|jsonl`: one JSON object per parsed event on stdout.
- `--log-format plain`: `PlainRenderer` (`[train] step=... loss=...` lines).
- human (default): Rich log renderer when Rich is importable, else plain.
- `--live`: one-shot `RichLiveRenderer` with a Rich Live panel (header, metrics
  table, progress bar, checkpoint line, last log lines), active only when Rich
  is available and stdout is a TTY. The panel is stopped on completion and a
  final summary table/state line is printed; it never retains terminal control.

`MetricsTracker` accumulates latest/best train and eval loss, LR, grad norm,
throughput, tokens, elapsed/ETA, checkpoint list, and error state. The final
result (human summary or JSON document) contains: `ok`, `status`, `exit_code`,
`returncode`, `run_id`, `duration`, `duration_human`, `metrics`, `config`,
`checkpoint_dir`, `command`, optional `signal`, `error`, `warnings`, and
`diagnostics`.

## Checkpoints, resume, and history

- Checkpoint discovery scans `--checkpoint-dir` recursively for files with
  extensions `.qbin`, `.ckpt`, `.checkpoint`, `.chk`, `.bin` (`.json`/`.jsonl`
  excluded) or files with an accompanying `.json` / `.meta.json` /
  `.metadata.json` sidecar, and directories containing `metadata.json`.
- Metadata is inferred from filenames (`stepN`, `epochN`, `loss0.123`,
  `best`/`latest`/`final`/`resume`) and overlaid with JSON sidecar /
  `metadata.json` fields (`step`/`global_step`, `epoch`, `loss`/`train_loss`,
  `eval_loss`/`val_loss`, `lr`/`learning_rate`, `kind`/`checkpoint_kind`,
  nested `metadata` object supported).
- `--resume` resolves in order: explicit path, path relative to checkpoint dir,
  checkpoint filename match under the directory, or `latest`/`auto`/`last` →
  newest valid checkpoint. Missing resume target → exit 5 (`NOT_FOUND`);
  under `--dry-run` the unresolved resume becomes a warning and the plan still
  prints.
- History readers look for `history.jsonl`, `metrics.jsonl`, `events.jsonl`,
  `log.jsonl`, `training_history.json`, `history.json`, and `runs/*.json`.
- `RunHistoryWriter` appends `run_start`, one record per parsed `TrainEvent`,
  and `run_end` records to `<checkpoint-dir>/history.jsonl`, each tagged with
  `run_id` and timestamp. I/O failures are non-fatal and reported as warnings
  in the final summary. `--no-history` disables writing.

## Validation and dry-run

`validate_config` checks:

- Scalar ranges: epochs ≥ 1, batch-size ≥ 1, grad-accum ≥ 1, seed ≥ 0,
  eval-every ≥ 0, log-every ≥ 1, max-seq-len ≥ 0, early-stop-patience ≥ 0,
  checkpoint intervals ≥ 0.
- Optimizer/schedule parameters: LR/min-LR finite and ≥ 0 with min-lr ≤ lr,
  weight decay ≥ 0, momentum/beta1/beta2 in [0, 1), Nesterov requires
  momentum > 0, eps > 0, clip values ≥ 0; warmup ≥ 0, total-steps ≥ 1,
  decay rate in (0, 1], power > 0, restart period/mult ≥ 1, cycle-min-lr ≥ 0
  and ≤ lr, step schedule requires decay-steps ≥ 1.
- Enum values for optimizer, schedule, precision, device, log-format, objective.
- Device must resolve to CPU (self-based runner); non-fp32 precision on CPU is a
  warning.
- Inputs: at least one of `--spec` / `--dataset` required; provided paths must
  exist (spec must be a file); missing spec or dataset individually is a
  warning. Explicit resume paths must exist.
- `--json` with `--live`/human formats emits warnings.

`--dry-run` validates, resolves resume when possible, discovers existing
checkpoints/history, prints a human plan or a single JSON `DryRunPlan`
(`argv`, `command`, `executable`, `runner_found`, counts, `resume_resolved`,
diagnostics) and exits without creating directories or spawning a process. A
missing runner is a warning in dry-run (exit 0) and a launch error in a real run
(exit 6).

## TUI hook (A18)

`tui_bridge.py` lazily imports `cli/src/commands/train/tui` and prefers the
contract:

```python
def launch_train_tui(
    config: TrainConfig,
    *,
    runner: TrainRunner | None = None,
    history_writer: RunHistoryWriter | None = None,
    stdout=None,
    stderr=None,
    stdin=None,
) -> int | None: ...
```

It also accepts `run_tui`, `launch`, `run_app`, `run`, an optional `tui.app`
submodule, or classes `TrainTUI` / `TrainApp` / `TrainUI` / `QwanTrainApp`
(instantiating with `config` and calling `.run()`). Keyword arguments are
filtered by `inspect.signature`, so the TUI can accept a subset or `**kwargs`.
The TUI is auto-launched only when stdin/stdout are TTYs, `--no-tui`, `--live`,
`--json`, and `QWAN_NO_TUI=true` are all absent, and an entry point exists.
Exit codes are passed through; if the TUI package/entry point is unavailable
the command silently falls back to the one-shot renderer. If the TUI module
exists but fails to import/launch, that error is surfaced (not masked).

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success (also `--help`, successful dry-run with warnings only) |
| 1 | Generic failure / I/O failure |
| 2 | Usage / argument error, TUI launch wrapper misuse |
| 3 | Configuration error (parse, invalid value, bad config path, checkpoint-dir creation) |
| 4 | Validation error |
| 5 | Not found (missing resume checkpoint / target) |
| 6 | Launch error (executable missing in real run, not executable, spawn failure) |
| 7 | Runtime failure (child failure/unexpected internal error) |
| 130 | Interrupted (SIGINT) |
| 143 | Terminated (SIGTERM) |

`--json` guarantees stdout contains exactly one JSON object (error object
`{"ok": false, "error": ..., "exit_code": ...}` or success summary/dry-run
plan); human diagnostics, warnings, and event logs go to stderr.

## Async / concurrency notes and known limits

- Log pumping uses daemon threads per stream and a queue; callback and history
  writer exceptions are captured so training continues.
- `TUI` auto-launch requires interactive stdin+stdout TTYs and a loadable A18
  entry point; currently `cli/src/commands/train/tui/` exposes neither, so the
  bridge falls back to one-shot output until A18 lands the entry point.
- No automated tests were added or executed in this run (hard rule); the
  implementation is self-contained and relies only on Python standard library
  plus optional Rich for human/live output and optional Textual via A18.
