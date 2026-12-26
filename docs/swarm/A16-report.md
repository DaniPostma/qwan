# A16 — `qwan compile` Command (Run 2)

## Scope

Delivered the `qwan compile` command package under `cli/src/commands/compile/`:

| File | Responsibility |
| --- | --- |
| `__init__.py` | Public package surface and integration aliases (`main`, `cli_main`, `run_from_namespace`, `register`, `add_parser`, `run`, models, runner exports). |
| `cli.py` | Argparse parser, flag/env/config resolution, TUI vs non-TUI dispatch, plain/JSON/watch loops, exit-code conversion. |
| `config.py` | Environment helpers, optional config-file loading, precedence (`CLI > env > config > defaults`). |
| `models.py` | Shared types: `CompileOptions`, `CompileResult`, `Diagnostic`, `SectionSummary`, `Stage`, `StageState`, `StageUpdate`, `LogEntry`, `CancelToken`, `TransportOutcome`, `TransportCallbacks`, `ExitCode`, quant/alignment constants, stage normalization. |
| `diagnostics.py` | Parsing of compiler text/JSON diagnostics and canonical formatting/deduplication. |
| `manifest.py` | Sidecar manifest discovery/loading, manifest/checksum/section normalization, summary rows and manifest JSON. |
| `transport.py` | Native `qwan-compile` subprocess transport and Studio HTTP bridge transport (protocol v1), timeout/cancel handling. |
| `runner.py` | Single-compile orchestration, pipeline `StageTracker`, synthetic failure results, result normalization. |
| `watch.py` | Polling watcher with debounce, watch path collection (spec, `import` paths, dataset, tokenizer), output/sidecar exclusion. |
| `render.py` | JSON, plain/Rich terminal renderers with optional Rich progress and manifest tables. |
| `tui.py` | Textual live compile app (`CompileTuiApp`) and `run_tui` entry point. |

The Python package never compiles or lowers a model itself. Compilation is always delegated to a configurable native `qwan-compile` executable or the Studio compiler bridge HTTP endpoint.

## Public API

- `qwan compile` standalone entry: `main(argv=None, stdout=None, stderr=None) -> int` (alias `cli_main`).
- Argparse integration:
  - `build_parser(prog="qwan compile") -> CompileArgumentParser`
  - `add_arguments(parser) -> parser`
  - `register(subparsers, name="compile") -> parser` (sets `handler` and `compile_handler` defaults to `run_from_namespace`; alias `add_parser`).
  - `run_from_namespace(args, stdout=None, stderr=None) -> int` / `run_namespace` / `run`.
- Library runner surface: `CompileOptions`, `CompileResult`, `Diagnostic`, `SectionSummary`, `CancelToken`, `TransportOutcome`, `RunnerCallbacks`, `StageTracker`, `run_once(...)`, `error_result(...)`, `ExitCode`.
- `CompileOptions.bridge_options()` emits the exact Studio bridge v1 `CompileOptions` shape (`modelName`, `quantization`, `alignment`, `includeTokenizer`, `includeIndex`, `includePatterns`, `outputPath`, optional `datasetPath`, `tokenizerPath`, `threads`); it does not include a non-protocol `inputPath` field. Input source travels in `specSource` of the `compile-request` frame.

## CLI flags

- Input: positional `INPUT` (or `-i/--input/--spec`; `-` reads stdin; `--watch` rejects stdin).
- Output: `-o/--out PATH` (file or directory; default `compiled/<model>.qbin`).
- Compiler options: `--quant fp32|int8|int4` (default `fp32`), `--align BYTES` (power of two 64..65536, default 64), `-j/--jobs N` (1..1024, default 1), `--dataset DIR`, `--tokenizer PATH`, `--model-name NAME`, `--no-tokenizer`, `--no-index`, `--no-patterns`.
- Execution: `--transport auto|command|http` (default `auto`), `--compile-cmd/--command CMD`, `--endpoint URL`, `--timeout SECONDS`, `--transport-arg ARG` (repeatable), `--manifest PATH`.
- Output modes: `--json`, `--tui` / `--no-tui` (auto-enabled on a TTY unless JSON/config/env disables it or `--json --tui` conflict is rejected), `-v/--verbose` (repeatable).
- Watch: `-w/--watch`, `--debounce SECONDS` (default 0.35), `--poll-interval SECONDS` (default 0.2).

## Transports

### Native command (`command`)

- Configured by `--compile-cmd`/`--command`, else `QWAN_COMPILE_CMD`, `QWAN_COMPILE_BIN`, else `qwan-compile` discovery in `PATH` or repository/current-directory `build/qwan-compile` candidates.
- Command templates may use placeholders `{input}`, `{spec}`, `{out}`, `{quant}`, `{align}`, `{jobs}`, `{threads}`, `{model}`, `{dataset}`, `{tokenizer}`, `{verbose}`. Unknown placeholders produce a transport error.
- Without placeholders, canonical flags are appended: `--spec <input> --out <path> --quant <q> --align <bytes> --jobs <n>`, plus optional `--dataset`, `--tokenizer`, inclusion exclusions and `--verbose`, and repeatable `--transport-arg` values.
- Runs as a child process with pipes; stdout/stderr are consumed by reader threads. NDJSON/JSON frames, progress lines, text diagnostics, and logs are normalized. Cancellation terminates/kills the child; timeout returns exit code 3. On zero exit with no result frame, success is accepted only when the output file exists (synthesized minimal result otherwise).

### Studio HTTP bridge (`http`)

- Endpoint precedence: `--endpoint`, `QWAN_COMPILE_ENDPOINT`, config `endpoint`, default `http://127.0.0.1:8000/api/compile` (path defaults to `/api/compile` when missing).
- Sends a `compile-request` JSON body (`type`, `protocolVersion: 1`, `jobId`, `specSource`, `options`, `submittedUnix`) with `Accept: application/x-ndjson, text/event-stream, application/json`.
- Parses NDJSON, SSE (`data:`/blank-line delimited), plain JSON objects/lists, and line-oriented fallback frames. Handles progress, diagnostic, log, result, error, and cancelled/canceled frames.
- Cancellation closes the response and best-effort POSTs a `cancel` message to the sibling `/api/compile` → `/api/cancel` endpoint. HTTP error bodies are converted into diagnostics; unreachable bridge/timeout map to exit code 3.

### Selection (`auto`)

Uses native command when a command is configured, HTTP when an endpoint is configured, else `QWAN_COMPILE_BIN`/`QWAN_COMPILE_CMD`, else discovered `qwan-compile`; if none is available, returns transport error exit code 3 with a diagnostic.

## Configuration

- Precedence: explicit CLI flag > environment variable > optional config file > built-in default.
- Config lookup: `.qwan/config.json` and `qwan.config.json` in cwd (or input spec directory if cwd has none), then `~/.config/qwan/config.json`; `compile` section or top-level keys are accepted.
- Recognized environment variables: `QWAN_COMPILE_TRANSPORT`, `QWAN_COMPILE_CMD`, `QWAN_COMPILE_BIN`, `QWAN_COMPILE_ENDPOINT`, `QWAN_COMPILE_JOBS`, `QWAN_COMPILE_ALIGN`, `QWAN_COMPILE_QUANT`, `QWAN_COMPILE_TIMEOUT`, `QWAN_COMPILE_DATASET`, `QWAN_COMPILE_TOKENIZER`, `QWAN_COMPILE_MODEL`, `QWAN_COMPILE_DEBOUNCE`, `QWAN_COMPILE_POLL_INTERVAL`, `QWAN_COMPILE_TRANSPORT_ARGS`, `QWAN_COMPILE_INCLUDE_TOKENIZER`, `QWAN_COMPILE_INCLUDE_INDEX`, `QWAN_COMPILE_INCLUDE_PATTERNS`, `QWAN_NO_TUI`, `QWAN_COMPILE_NO_TUI`.
- Config keys: `transport`, `command`/`compile_cmd`, `endpoint`, `timeout`, `jobs`/`threads`, `align`, `quant`/`quantization`, `dataset`, `tokenizer`, `debounce`, `poll_interval`, `transport_args`, `tui`, `model_name`, `include_tokenizer`, `include_index`, `include_patterns`.

## Output schemas and exit codes

- JSON result schema: `qwan.compile.result.v1` with fields `ok`, `exitCode`, `input`, `output`, `model`, `quantization`, `alignment`, `durationMs`, `preview`, `backend`, `size`, `sections`, `checksums`, `manifest`, `diagnostics`, `error`, plus optional `buildId`, `watch` (`{iteration, changed}`), and `logs`.
- Manifest schema for the TUI/verbose manifest JSON view: `qwan.compile.manifest.v1` containing `manifest`, `sections`, `checksums`.
- Plain output shows per-stage progress lines, diagnostics, completion/failure summary, and the manifest summary/sections; verbose adds manifest JSON. Rich output adds a live progress display and manifest/section tables on a TTY. JSON mode emits one result object per run (compact NDJSON per iteration in watch mode).
- Exit codes (`ExitCode`): `0` OK, `1` compile error, `2` usage/configuration error, `3` transport/unavailable/timeout, `4` cancelled, `5` internal error, `130` interrupted (Ctrl-C).

## Live TUI (`--tui`)

- `CompileTuiApp(App[int])` built with Textual and Rich.
- Six canonical pipeline stages with individual `ProgressBar`s and status/message labels: `parse`, `lower`, `fold`, `fuse`, `layout`, `emit`. Transport/native stage aliases are normalized and mapped into these stages; overall percent is tracked across them.
- Detail tabs: **Diagnostics** (`DataTable`), **Manifest** (summary), **Sections** (table), **JSON** (manifest JSON log), **Logs**.
- Compilation runs in a background worker thread; UI updates use `call_from_thread`.
- Bindings: `q` quit, `c` cancel (cancels active compile via `CancelToken`, or updates status while watching), `r` rerun (non-watch mode).
- Watch mode in TUI recompiles on change using the same debounced `WatchSession`, extending watched import paths after each reload.

## Watch mode

- Polling snapshot of `(mtime_ns, size)` for spec file, extracted `import "..."` / `import ['...']` paths relative to the spec directory, dataset directory tree, and tokenizer path.
- Output artifact and sidecar manifest candidate paths are ignored to avoid self-triggered rebuild loops.
- Changes are debounced (default 0.35 s) and coalesced; changes made while a compile is running are detected on the next poll because the baseline predates the run.
- Watch mode requires a file input, recompiles with iteration metadata and changed file list, and stops cleanly on Ctrl-C/quit.

## Verification note

Per task rules, no build, test, run, lint, check, or git commands were executed. Verification consisted of manual source review and in-place edits only; syntax/runtime behavior remains to be exercised by the integrating harness.

## Integration notes / open items

- No shared `qwan_cli` dispatcher was present in this checkout; the package exposes `register(subparsers)` and `run_from_namespace` for a parent CLI to wire in. `cli/src/commands/__init__.py` or a top-level console entry point should import/register `compile` when available.
- Native `qwan-compile` invocation flag names (`--spec`, `--out`, `--quant`, `--align`, `--jobs`, `--dataset`, `--tokenizer`, inclusion flags) are the documented contract for this command; if the native CLI differs, use `--compile-cmd` placeholders or config `transport_args` to adapt.
- Studio bridge `ALIGNMENTS` UI constant lists 64..512, but bridge protocol validation accepts power-of-two alignments 64..65536 matching this CLI; threads CLI accepts 1..1024 while protocol validation allows up to 4096.
- Rich/Textual are optional at import time for non-TUI/JSON paths; if Textual fails to import at dispatch time the CLI warns and falls back to non-TUI output.
