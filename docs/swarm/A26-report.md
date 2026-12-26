# A26 Report — Command: Bench

Owner: A26 (`cli/src/commands/bench/`, Run 2 Wave 4). No compile, build, run,
test, check, lint, or git command was executed in this pass; verification was
by source inspection only. All writes stayed inside
`cli/src/commands/bench/` and this report.

## What shipped

| File | Purpose |
|------|---------|
| `cli/src/commands/bench/__init__.py` | Public package exports and version (`0.1.0`). |
| `cli/src/commands/bench/models.py` | Dependency-free serialisable models: `BenchmarkConfig`, `LatencyStats` (p50/p90/p95/p99, min/max/mean/median/stdev), `MemoryStats`, `TargetCheck`, `CaseResult`, `RunResult`, percentile helper, synthetic-labelling constants, schema version. |
| `cli/src/commands/bench/harness.py` | Deterministic harness abstraction: `WorkloadContext` (seeded per-invocation RNG), callable-runner normalisation (`as_runner`), warmup/target/iteration measurement, `SteppingClock`/`SequenceClock` deterministic clocks, `MeasurementHarness` (alias `Harness`/`BenchmarkHarness`), RSS + dedicated `tracemalloc` memory probe. |
| `cli/src/commands/bench/suites.py` | Built-in suite/workload registry: `compile`, `load`, `tokenize`, `matmul`, `generate`, `retrieval`; six deterministic pure-Python synthetic workloads, all labelled `demo-local-synthetic`; `Workload`, `SuiteInfo`, `WORKLOADS`, `CASES`, `SUITES`, `select_workloads`, `suite_workloads`, `list_suites`. |
| `cli/src/commands/bench/runner.py` | `BenchmarkRunner`, `run_benchmark`, `run_callable_benchmark` (arbitrary callable runner), progress callback, deterministic per-case seed derivation, environment metadata, backend/synthetic labelling, `BenchmarkError`/`WorkloadExecutionError`. |
| `cli/src/commands/bench/compare.py` | Baseline/candidate comparison: `ComparisonThresholds`, `MetricDelta`, `CaseComparison`, `RunComparison`, `compare_runs`; per-case latency/throughput/memory deltas with improvement/regression classification, new/removed case handling, summary counts and regression verdict. |
| `cli/src/commands/bench/history.py` | Persistent JSON history (`HistoryStore`) at `.qwan/bench/history.json` by default; atomic write via temp file + `os.replace`; append/replace, newest-first listing, prefix/exact/`latest`/`previous` resolution, delete, clear, prune, `HistoryError`. |
| `cli/src/commands/bench/export.py` | JSON, CSV and Markdown export for runs, histories and comparisons; format inference by extension; file and string APIs. |
| `cli/src/commands/bench/render.py` | Rich renderers with plain-text fallbacks; results/history/comparison/suites tables; Unicode `sparkline`, `render_graph` point/line graph, per-case trend sparklines, target result formatting. Rich is imported lazily and never hardcoded with colors. |
| `cli/src/commands/bench/tui.py` | `BenchTUIApp` Textual live results `DataTable` (background worker thread streams case results, shows p50/p95/p99, throughput, memory, per-case sparkline, completion summary and synthetic warning); `run_tui` degrades to synchronous Rich/plain output when Textual is absent or `QWAN_BENCH_PLAIN` is set. |
| `cli/src/commands/bench/cli.py` | Argparse surface `run`, `compare`, `history`, `export`, `suites`; `register(subparsers)`, `configure_parser`, `build_parser`, `handle_args`, `main(argv) -> int`. |
| `cli/src/commands/bench/util.py` | Formatting/alignment helpers (ms, bytes, rates, percents, plain tables). |

## Behaviour and contracts

### Built-in synthetic suites (clearly labelled)

All built-in workloads are deterministic, seeded, pure-Python in-process
simulations for harness/CLI validation. They are **not** real model or hardware
measurements and every surface labels them (`synthetic: true`,
`backend_label: demo-local-synthetic`, `SYNTHETIC_NOTICE` banner in plain,
Rich, TUI, JSON, CSV, Markdown, and JSON schema includes `synthetic_notice`).

| Suite | Case ID | Unit | Synthetic workload |
|-------|---------|------|--------------------|
| `compile` | `compile.small` | ops | Lex/parse/IR/fold/bytecode pipeline over 48 seeded statements. |
| `load` | `load.64k` | MB | Seeded 64 KiB payload generation, header parse, block decode. |
| `tokenize` | `tokenize.batch` | tokens | Seeded vocab encode + pair features over 192 tokens. |
| `matmul` | `matmul.24x24` | FLOPs | Seeded pure-Python 24×24 float matrix multiplication. |
| `generate` | `generate.decode` | tokens | Seeded 32-step autoregressive-style decode loop. |
| `retrieval` | `retrieval.topk` | queries | Seeded 64-doc × 24-dim cosine scan + top-5 sort. |

### Configuration

`BenchmarkConfig` exposes:

- `iterations` (measured iterations, minimum), `warmup` (untimed warmup runs);
- `target_seconds` (`--target`): when > 0, repeats measured iterations until the
  target measured wall time is reached, capped by `max_iterations`;
- `seed` (deterministic per-case seeds via BLAKE2b), suite/case filters,
  `measure_memory`, optional `target_p95_ms` / `target_throughput` SLO checks
  (`TargetCheck` results, `targets_passed` on case/run).

### Harness and callable runners

- `Workload` carries a callable runner `(WorkloadContext) -> Any`; plain
  callables and objects with `.run(ctx)`/`.invoke(ctx)` are accepted.
- `WorkloadContext.rng()` gives deterministic per-iteration RNG; warmup and
  memory probe reuse deterministic iteration indices with distinct phases.
- `MeasurementHarness(clock_ns=...)` defaults to `time.perf_counter_ns`.
  `SteppingClock`/`SequenceClock` supply deterministic synthetic clocks and are
  recorded in case metadata (`clock`, `synthetic_clock`).
- Latency samples are collected per measured iteration. Throughput is
  `iterations / sum(latency)` and `units_per_second = iterations_per_second *
  units_per_iteration`.
- Memory is measured with a dedicated probe invocation under `tracemalloc`
  after timing (so tracing overhead never pollutes latency), plus best-effort
  process RSS readings. Memory probing can be disabled with `--no-memory`.
- `run_callable_benchmark(...)` benchmarks a user callable and marks it
  non-synthetic (`custom-callable`).

### Results

- `LatencyStats`: `count`, `min_ms`, `max_ms`, `mean_ms`, `median_ms`,
  `p50_ms`, `p90_ms`, `p95_ms`, `p99_ms`, `stdev_ms`, `total_ms` (linear
  interpolation percentiles, no NumPy dependency).
- `CaseResult`: identifiers/titles, synthetic/backend labels, units, latency
  stats, throughput, memory stats, timing durations, target checks and raw
  latency samples.
- `RunResult`: schema version, run id/label/timestamps/duration, config,
  backend/synthetic flags, case results, environment/selection metadata.

### Comparison

`compare_runs(baseline, candidate, thresholds)` matches cases by `case_id` and
emits `MetricDelta` rows for p50/p95/p99/mean latency, iteration/unit
throughput, traced peak memory and RSS delta. Default thresholds: regression
and improvement both 5%; configurable via API and CLI
(`--regression-pct`, `--improvement-pct`). Case verdicts are
`improved`/`regressed`/`unchanged`/`new`/`removed`; `RunComparison.is_regression`
drives `--fail-on-regression`. `run --baseline` renders a diff after a run;
`bench compare` compares stored runs; `bench export --baseline` exports a
comparison.

### History

Default path: `<cwd>/.qwan/bench/history.json` (override `--history`).
`HistoryStore` uses atomic temp-file + `os.replace` persistence, prunes to
`max_runs` (default 100), resolves `latest`, `previous` (chronologically before
the excluded candidate), exact run ids and unique prefixes. Corrupt/ambiguous
history raises `HistoryError` with a clear message.

### Exports

- JSON: full structured run/comparison/history (`to_json`, `format_run`,
  `format_comparison`).
- CSV: one row per case for runs; one row per case/metric for comparisons;
  combined history CSV (`to_csv`, `runs_to_csv`, `comparison_to_csv`).
- Markdown: self-contained report with config, results table, latency
  sparkline/graph, target checks, environment, synthetic warning
  (`to_markdown`, `comparison_to_markdown`, `runs_to_markdown`).
- `export_run`/`export_comparison` write files (creating parent dirs) and infer
  format from `.json`/`.csv`/`.md` when not given.

### Renderers and TUI

- `render_run`, `render_comparison`, `render_history_*`, `render_suites_*`
  prefer Rich tables/panels and fall back to plain aligned tables when Rich is
  unavailable. Status is text-based (`improved`, `regressed`, `PASS`, `MISS`)
  with no hardcoded colors.
- `sparkline(values, width=...)` renders Unicode block sparklines; `render_graph`
  renders a labelled point/line graph; per-case latency sample sparklines appear
  in plain, Rich and Markdown outputs and in the TUI.
- `BenchTUIApp` is a Textual `App` with a `DataTable` of pending→done cases,
  banner/config summary, background worker thread and `q`/`Ctrl+C` quit.
  `run_tui` falls back to synchronous run + Rich/plain when Textual is missing
  or `QWAN_BENCH_PLAIN` is set.

## CLI surface

Standalone: `python -m ...`/`qwan bench` integration via:

```python
from commands.bench import register
register(subparsers)          # adds `bench` with nested subcommands
# or standalone:
from commands.bench import build_parser, handle_args
parser = build_parser("qwan bench")
args = parser.parse_args(argv)
exit_code = handle_args(args)
```

Subcommands:

- `bench run [--suite SUITE]... [--case CASE_ID]... [--iterations N]
  [--warmup N] [--target SECONDS] [--max-iterations N] [--seed N]
  [--no-memory] [--target-p95-ms MS] [--target-throughput UNITS_PER_S]
  [--label LABEL] [--history PATH] [--no-history] [--tui]
  [--format table|plain|json|csv|markdown|md] [--baseline REF]
  [--regression-pct P] [--improvement-pct P]`
- `bench compare [--baseline previous] [--candidate latest]
  [--regression-pct P] [--improvement-pct P]
  [--format table|plain|json|csv|markdown|md] [--fail-on-regression]`
- `bench history [--limit N] [--format ...] [--clear] [--prune KEEP]`
- `bench export [--run REF] [--baseline REF] [--format json|csv|md]
  [--output PATH]`
- `bench suites [--format table|plain|json|md]`

## Requirements mapping

- Suite definitions (compile, load, tokenize, matmul, generate, retrieval):
  `suites.py` (`SUITES`, `WORKLOADS`, `select_workloads`).
- Configurable iterations/warmup/target: `BenchmarkConfig` + harness loop +
  CLI flags + SLO target checks.
- Deterministic harness abstraction (callable runner; clearly labelled demo/
  local synthetic timing): `harness.py`, `Workload` callables,
  `SteppingClock`/`SequenceClock`, `SYNTHETIC_NOTICE`, `demo-local-synthetic`.
- Latency percentiles p50/p95/p99, throughput, memory: `models.py` +
  `harness.py`.
- Comparison across runs with baseline/diff: `compare.py` + `bench compare` +
  history resolution.
- JSON/CSV/Markdown export: `export.py` + `bench export`.
- Live results table TUI + Rich renderer: `tui.py` + `render.py`.
- Sparkline/graph: `sparkline`, `render_graph`, per-case trends.
- History storage: `history.py`.
- Report: this file.

## Verification notes / open items

- **No runtime verification by swarm rule.** Syntax, imports and behaviour were
  checked by manual source reading only. Human/CI should run `pytest`/ruff/mypy
  and a smoke invocation (`bench suites`, `bench run --iterations 2 --warmup 0`,
  `bench compare`, `bench export`, `bench run --tui`) once dependencies/textual
  are installed.
- **Stack/import integration:** `docs/spec/cli-stack.md` was not present at time
  of writing; the package uses package-relative imports and assumes it is
  imported from the `cli/src` root as `commands.bench`. Integrator should wire
  `register(subparsers)` or `build_parser()` into the `qwan` dispatcher in
  `cli/src/qwan_cli/main.py` and reconcile import layout with the final A01
  stack spec.
- **Synthetic labels:** built-in suite results are synthetic demo/local
  timings only; the harness does not execute compiled model artifacts. Custom
  callable runners via `run_callable_benchmark`/`Workload(... synthetic=False)`
  are labelled `custom-callable`.
- **Textual API:** implemented against current Textual `App`/`DataTable` APIs
  with lazy import and synchronous fallback; needs a live smoke test in the
  integrator environment.
- **Memory probe:** `tracemalloc` probe adds one extra workload invocation per
  case and is excluded from latency/throughput; RSS readings are best-effort
  and platform dependent.
