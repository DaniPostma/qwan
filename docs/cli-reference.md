# CLI Reference

QWAN ships one user-facing command, **`qwan`**, plus two native executables
built from the C++ core, **`qwan-compile`** and **`qwan-run`**.

> **Status and authority.** This manual documents the Run 2 `qwan` command
> surface as commissioned in `ROADMAP.md` and `docs/swarm/claims.md`. The
> Python CLI packages under `cli/src/` are landing in Run 2 waves and the
> command contracts in `docs/spec/cli-*.md` are authoritative once published;
> the swarm did not build, run, or test the CLI. Flags marked *(native)*
> belong to the C++ executables whose entry points are part of Run 1/2
> integration. Where an implementation detail differs, trust
> `qwan <command> --help` from your installed version and update this page.

## Contents

- [Conventions](#conventions)
- [Global options](#global-options)
- [Environment variables](#environment-variables)
- [Exit codes](#exit-codes)
- [Commands](#commands)
  - [Project and model lifecycle](#project-and-model-lifecycle)
  - [Runtime and workbench](#runtime-and-workbench)
  - [Maintenance and installation](#maintenance-and-installation)
- [Engine executables (native)](#engine-executables-native)
- [How this reference is maintained](#how-this-reference-is-maintained)

---

## Conventions

```text
qwan [GLOBAL OPTIONS] <command> [COMMAND OPTIONS] [ARGUMENTS]
```

- **Command aliases** are shown in parentheses, e.g. `init (new)`.
- **Short flags** may be combined when they take no value (`-vq`, `-fy`).
- **`--flag=VALUE`** and **`--flag VALUE`** are equivalent; values containing
  spaces should be quoted.
- **Boolean defaults** are shown in the option descriptions. `--no-<flag>`
  negates a default-on switch where listed.
- **Paths** are resolved relative to the current directory unless stated
  otherwise; project commands resolve relative to the project root when
  `--project` is given.
- **Machine-readable output:** most commands accept `--json`. When `--json` is
  set, progress/diagnostics are suppressed on stdout and a single JSON document
  is written to stdout; human logs go to stderr. Errors use the shape
  `{"ok": false, "error": {"code": "...", "message": "...", "diagnostics": [...]}}`.
- **TUI vs plain output:** interactive commands use Textual on a TTY unless
  `--plain`, `--no-tui`, `QWAN_NO_TUI=1`, or `NO_COLOR`/non-TTY output selects
  Rich/plain fallback. No command requires the TUI.
- **No network by default:** commands operate on local files and local
  processes. `--offline` forbids any network access (the default for engine
  and model operations); no command downloads third-party AI models.

## Global options

Accepted before or after the subcommand unless the subcommand reserves the
short form (subcommand help always wins for `-h`).

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | – | off | Show top-level or command help and exit. |
| `-V`, `--version` | – | off | Print `qwan` version, Python version, and detected engine versions. |
| `-v`, `--verbose` | repeatable | off | Increase log verbosity (`-v` info, `-vv` debug, `-vvv` trace). |
| `-q`, `--quiet` | – | off | Suppress non-error output; results go to stderr on failure only. |
| `--json` | – | off | Emit machine-readable JSON instead of human text. |
| `--plain` | – | off | Force plain text output; disables Textual/Rich decoration. |
| `--no-tui` | – | off | Disable interactive TUI screens; use non-interactive/plain paths. |
| `--color` | `auto\|always\|never` | `auto` | Color policy; `auto` disables on non-TTY or when `NO_COLOR` is set. |
| `--no-color` | – | off | Same as `--color=never`. |
| `--theme` | NAME | config | UI color theme for TUI/studio views. |
| `--glyph-mode` | `auto\|ascii\|unicode\|nerd` | `auto` | Glyph set for TUI/terminal output (overrides `QWAN_GLYPH_MODE`). |
| `--config` | PATH | XDG default | Use an explicit user config file instead of the default. |
| `--project` | PATH | detected | Operate on the project rooted at PATH. |
| `--profile` | NAME | `default` | Select a named configuration profile. |
| `--offline` | – | on for local ops | Prohibit network access. |
| `--non-interactive` | – | off | Never prompt; fail instead of asking (implies `--no-tui`). |
| `-y`, `--yes` | – | off | Assume “yes” for confirmations. |
| `--log-file` | PATH | none | Append structured logs to PATH. |
| `--debug` | – | off | Show tracebacks and internal diagnostics on errors. |

## Environment variables

| Variable | Purpose |
| --- | --- |
| `QWAN_CONFIG` | User config file path (overridden by `--config`). |
| `QWAN_PROJECT` | Default project root (overridden by `--project`). |
| `QWAN_HOME` | Base directory for user data/state if not using XDG paths. |
| `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_STATE_HOME` | Standard XDG base directories for config, models, cache, and session state. |
| `QWAN_COMPILER` | Path to `qwan-compile` when it is not on `PATH`. |
| `QWAN_RUNTIME` | Path to `qwan-run` when it is not on `PATH`. |
| `QWAN_DEFAULT_MODEL` | Model path/name used when a command omits `--model`. |
| `QWAN_NO_TUI` | If truthy, disable Textual screens. |
| `NO_COLOR` | Standard no-color convention. |
| `TERM`, `COLORTERM` | Terminal capability detection for glyphs/colors. |
| `QWAN_GLYPH_MODE` | `ascii`, `unicode`, or `nerd` (legacy `QWAN_GLYPHS` accepted). |
| `QWAN_NERD_FONT` | `1` to opt into Nerd Font glyphs; never auto-enabled. |
| `QWAN_LOG_LEVEL` | `debug`, `info`, `warning`, `error`. |
| `QWAN_SEED` | Default deterministic seed for training/bench where supported. |

Config file keys and precedence are documented in the
[Configuration guide](guides/config.md).

## Exit codes

| Code | Meaning |
| ---: | --- |
| `0` | Success (warnings may have been emitted). |
| `1` | General runtime failure (I/O, unexpected error, operation failed). |
| `2` | Usage error: unknown command/option, missing required argument. |
| `3` | Not found: model, project, spec, template, session, config key, or binary missing. |
| `4` | Validation/compile/training diagnostic error (spec invalid, QMS error, config invalid). |
| `5` | Incompatible or unsupported qbin version/format (including legacy v1 files). |
| `6` | Permission/environment/install failure. |
| `7` | Cancelled by the user or via signal/cancel request. |
| `8` | Unavailable: required capability missing (e.g. plugin disabled, offline request) or server failed to bind. |

---

## Commands

### Project and model lifecycle

#### `qwan init` (alias: `new`)

Create a new QWAN project scaffold.

```text
qwan init [NAME] [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--template`, `-t` | `language-model\|classifier\|embedding\|blank` | `language-model` | Template to scaffold. Aliases (`lm`, `llm`, `text`, `classify`, `embed`, `minimal`, …) are accepted. |
| `--dir`, `-d` | PATH | `./NAME` | Target directory. Defaults to a slug of NAME in the current directory. |
| `--description` | TEXT | template default | Model/project description recorded in `model.qms` meta. |
| `--vocab-size` | INT | template value | Tokenizer vocabulary size for templates that train a tokenizer (`>= 268`). |
| `--seed` | INT | config/none | Deterministic seed written into the project config. |
| `--list-templates` | – | off | List templates with titles, descriptions, and dataset hints; exit. |
| `--force` | – | off | Overwrite an existing project scaffold in the target directory. |
| `--dry-run` | – | off | Print the files that would be created without writing. |
| `--no-input` | – | off | Do not prompt for missing values (also implied by `--non-interactive`/`--yes`). |
| `--bare` | – | off | Skip `.qwan/` state or optional sample files. |

Notes: refuses to overwrite a non-empty directory unless `--force` is given.
The generated project includes `model.qms`, `qwan.toml`, `data/`, `out/`, and
`.qwan/` (ignored). No network access is performed.

```sh
qwan init hello-qwan --template language-model --description "Local LM demo"
qwan init --list-templates --json
```

See [Projects](guides/projects.md).

#### `qwan compile`

Compile a `.qms` model spec into a qbin v2 bank by invoking `qwan-compile`.

```text
qwan compile [SPEC] [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `SPEC` | PATH | project `model.qms` | Declarative model spec to compile. |
| `--out`, `-o` | PATH | config / `out/<model>.qbin` | Output `.qbin` path. |
| `--dataset` | DIR | project `data/` | Local dataset directory used for tokenizer/index inputs. |
| `--tokenizer` | PATH | from spec/dataset | Tokenizer source or trained tokenizer tables. |
| `--model-name`, `--name` | NAME | spec model name | Model name recorded in options/manifest. |
| `--quantization` | `fp32\|int8\|int4` | `fp32` | Weight storage/quantization mode requested from the backend. |
| `--alignment` | `64\|128\|256\|512` | `64` | Section alignment. |
| `--no-tokenizer` | – | off | Omit tokenizer sections from the bank. |
| `--no-index` | – | off | Omit retrieval index sections. |
| `--no-patterns` | – | off | Omit pattern/alias/pin/cue tables. |
| `--manifest` | PATH | none | Write a build manifest JSON alongside the bank. |
| `--check`, `--dry-run` | – | off | Parse/validate and report diagnostics without writing. |
| `--force` | – | off | Overwrite an existing output file. |
| `--threads`, `-j` | INT | config/1 | Worker thread hint. |
| `--strict` | – | off | Treat warnings as errors. |
| `--keep-going` | – | off | Report all diagnostics where supported. |
| `--pedantic` | – | off | Enable extra validation warnings. |

Diagnostics use the model-spec format `file:line:col: severity[QMSxxxx]: message`
or JSONL when `--json`/JSON diagnostics are requested. Output is written
atomically only after validation succeeds. Exit code `4` on diagnostics with
errors; `5` if an existing output is an incompatible qbin version and `--force`
is not used.

```sh
qwan compile model.qms --out out/model.qbin
qwan compile model.qms --quantization int8 --alignment 64 --manifest out/model.manifest.json
qwan compile --check model.qms
```

See [Compiling](guides/compiling.md) and
[model-spec-language](spec/model-spec-language.md).

#### `qwan train`

Run the local training loop, optionally with the Textual training TUI.

```text
qwan train [SPEC] [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `SPEC` | PATH | project `model.qms` | Model spec containing a `train` block (or supplied training plan). |
| `--dataset` | PATH | from spec/project | Dataset file or directory. Must be local. |
| `--epochs` | INT | spec value (`1`) | Number of epochs (`>= 1`). |
| `--batch-size` | INT | spec value (`1`) | Batch size per microbatch. |
| `--micro-batch-size` | INT | `batch-size` | Microbatch size for gradient accumulation. |
| `--grad-accum` | INT | `1` | Gradient accumulation steps. |
| `--lr` | FLOAT | spec value | Learning rate override (`> 0`). |
| `--optimizer` | `sgd\|adamw` | spec value | Optimizer override. |
| `--momentum` | FLOAT | `0.0` | SGD momentum in `[0,1)`. |
| `--weight-decay` | FLOAT | spec value | Weight decay. |
| `--seed` | INT | spec/`0` | Deterministic seed for shuffling/masking. |
| `--max-steps` | INT | `0` (unlimited) | Stop after this many optimizer steps. |
| `--max-seq-len` | INT | `0` (dataset) | Truncate sequences to this length. |
| `--shuffle` / `--no-shuffle` | – | spec value | Enable/disable data shuffling. |
| `--drop-last` | – | off | Drop incomplete final batch. |
| `--eval` | PATH | project `val` | Evaluation dataset path. |
| `--eval-every` | INT | `1` | Evaluate every N epochs. |
| `--early-stop-patience` | INT | `0` (off) | Early stopping patience in epochs. |
| `--early-stop-min-delta` | FLOAT | `0.0` | Minimum improvement for early stopping. |
| `--checkpoint` | PATH | spec value | Checkpoint output path. |
| `--resume` | PATH | none | Resume from a checkpoint. |
| `--checkpoint-every-steps` | INT | `0` (off) | Save periodically by optimizer steps. |
| `--checkpoint-every-epochs` | INT | `0` (off) | Save periodically by epochs. |
| `--tui` / `--no-tui` | – | TTY auto | Force Textual training TUI or non-TUI mode. |
| `--out` | PATH | none | Write trained/compiled model artifact after training. |
| `--json-logs` | – | off | Emit structured training log records. |
| `--dry-run` | – | off | Validate configuration and print the plan; do not train. |

Training never mutates a loaded `.qbin`; it writes checkpoints/tensor data and
a resulting model through the normal compile/writer path. Quantized tensors are
not trainable in v2.0.

```sh
qwan train model.qms --epochs 3 --batch-size 8 --lr 0.001 --seed 42
qwan train model.qms --tui
qwan train model.qms --resume out/run.ckpt --max-steps 100
```

See [Training](guides/training.md).

#### `qwan chat`

Interactive or one-shot chat against a local qbin v2 model.

```text
qwan chat [MODEL] [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `MODEL` | PATH | project output / `QWAN_DEFAULT_MODEL` | Compiled `.qbin` bank to run. |
| `--model`, `-m` | PATH | same as positional | Explicit model path. |
| `--mode` | `chat\|code\|explain\|concise` | `chat` | Conversation mode/persona preset. |
| `--system` | TEXT | `DEFAULT_SYSTEM` | System prompt framing. |
| `--prompt`, `-p` | TEXT | none | One-shot prompt; prints response and exits. |
| `--session` | NAME\|PATH | new timestamped | Named/pathed local session file. |
| `--resume` | [NAME] | none | Resume a saved session (default newest). |
| `--list-sessions` | – | off | List local sessions and exit. |
| `--clear-sessions` | – | off | Delete local sessions (asks unless `--yes`). |
| `--max-context` | INT | `4096` | Context window limit in tokens. |
| `--max-tokens` | INT | `512` | Maximum generated tokens per turn. |
| `--temperature` | FLOAT | `0.7` | Sampling temperature (`>= 0`). |
| `--top-p` | FLOAT | `0.95` | Nucleus sampling threshold in `(0,1]`. |
| `--seed` | INT | none | Deterministic sampling seed. |
| `--tui` / `--plain` | – | TTY auto | Force Textual chat TUI or plain Rich/plain REPL. |
| `--no-stream` | – | off | Disable token streaming. |
| `--save-transcript` | PATH | none | Write the transcript to a file. |
| `--json` | – | off | One-shot JSON result (requires `--prompt`). |

Chat never calls a hosted service; all generation is driven by the local
runtime (`qwan-run`/libqwan) and the selected bank.

```sh
qwan chat out/model.qbin
qwan chat out/model.qbin --prompt "Hello" --json
qwan chat out/model.qbin --mode code --session work --resume
```

See [Chat](guides/chat.md).

#### `qwan inspect`

Validate and inspect a qbin v2 bank. `qwan inspect` has subcommands; a bare
`qwan inspect FILE` defaults to `model`.

```text
qwan inspect [COMMAND] [TARGET] [OPTIONS]
```

| Subcommand | Description |
| --- | --- |
| `model` (alias `summary`, `header`) | Overview: format version, flags, feature bits, checksums, section table, counts, metadata. |
| `tensors` | Tensor directory listing: names, dtype, shapes, quant scheme, data offsets/sizes. |
| `sections` | Full section directory with offsets, sizes, counts, checksums. |
| `graph` | Graph nodes, op codes/names, edges, inputs/outputs, attributes. |
| `tokenizer` | Tokenizer config summary, vocab/merge/score counts, special IDs, fingerprint. |
| `index` | Retrieval index config (BM25 params, doc/term/posting counts), doc map summary. |
| `meta` | Metadata key/value table and string pool summary. |

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--section` | INT\|NAME | none | Restrict to one section ID/name. |
| `--tensor` | NAME\|ID | none | Show one tensor in detail (with `tensors`). |
| `--node` | ID\|NAME | none | Show one graph node in detail (with `graph`). |
| `--limit` | INT | all/100 | Limit list rows. |
| `--offset` | INT | `0` | Skip rows for pagination. |
| `--verify` | – | on | Verify header/footer/directory/section/whole-file checksums. |
| `--no-verify` | – | off | Skip checksum verification (fast structural parse only). |
| `--strict` | – | off | Reject unknown minor versions/sections per strict mode. |
| `--checksums` | – | off | Include computed/stored checksum values in output. |
| `--json` | – | off | Machine-readable output. |

```sh
qwan inspect model out/model.qbin
qwan inspect tensors out/model.qbin --tensor embed
qwan inspect graph out/model.qbin --json
qwan inspect sections out/model.qbin --verify
```

See [Inspecting](guides/inspecting.md).

---

### Runtime and workbench

#### `qwan serve`

Serve the local runtime over a loopback HTTP API.

```text
qwan serve [OPTIONS]
```

The actual command parser is `cli/src/commands/serve/cli.py` (`build_parser`),
resolving configuration through `ServeConfig` (`config.py`): config file
(`--config`), then `QWAN_SERVE_*` environment variables, then explicit
arguments.

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--config` | PATH | none | JSON (or Python 3.11+ TOML) serve config file. |
| `--host` | ADDR | `127.0.0.1` | Bind address. |
| `--port` | INT | `8080` | TCP port (`0..65535`); `0` selects a free port and reports it. |
| `--model`, `--bank` | PATH | none | Local `.qbin` v2 artifact. Both map to `model`. |
| `--model-name` | TEXT | path stem or `qwan` | Served model id/alias. |
| `--workers` | INT | `4` | Maximum concurrent HTTP request workers (`1..512`). |
| `--cors-origin` | ORIGIN | `*` | Allowed CORS origin (repeatable; replaces the default list). |
| `--no-cors` | – | off | Disable all CORS response headers. |
| `--cors-methods` | LIST | `GET,POST,OPTIONS` | Comma-separated CORS allowed methods. |
| `--cors-headers` | LIST | `Authorization,Content-Type,X-API-Key,X-Request-Id` | Comma-separated allowed request headers. |
| `--token`, `--api-token` | TOKEN | none | Require `Authorization: Bearer` or `X-API-Key`; env `QWAN_SERVE_TOKEN` (or `QWAN_SERVE_AUTH_TOKEN`). |
| `--no-auth` | – | off | Disable configured token auth. |
| `--rate-limit` | INT | `120` | Requests allowed per rate-limit window. |
| `--rate-window` | SECONDS | `60` | Window length. |
| `--rate-burst` | INT | same as limit | Token-bucket burst capacity. |
| `--no-rate-limit` | – | off | Disable rate limiting. |
| `--adapter` | SPEC | `local` | `local`, `command[:CMD]`, or `module:factory`. |
| `--adapter-command` | CMD | none | Local executable for generate/tokenize/compile (JSON on stdin/stdout; `{operation}`/`{model}` placeholders; operation appended otherwise). |
| `--compile-command` | CMD | none | Separate local executable for compile operations. |
| `--adapter-timeout` | SECONDS | `60` | Adapter command timeout. |
| `--max-body-bytes` | INT | `1048576` | Maximum request body size. |
| `--max-input-chars` | INT | `65536` | Maximum query/text length. |
| `--shutdown-timeout` | SECONDS | `10` | Graceful drain timeout for in-flight requests. |
| `--log-store-size` | INT | `2000` | Recent requests kept in the in-memory log store. |
| `--log-format` | `plain\|json` | `plain` | Console event/request log format. |
| `--json`, `--plain` | – | – | Shorthands for `--log-format json` / `plain`. |
| `--log-file` | PATH | none | Append JSONL request/event records to this local file. |
| `--tui` / `--no-tui` | – | off | Attach/disable the live Textual request-log TUI (TTY only). |
| `--allow-local-paths` | – | off | Allow `/v1/compile` to read a client-supplied local `path`. |
| `--openapi`, `--export-openapi` | PATH | – | Write the OpenAPI JSON document to PATH and exit (`-` prints to stdout). |
| `--version` | – | – | Print version. |

The server routes are `GET /health`, `GET /v1/models`, `GET /v1/info`,
`GET /metrics`, `GET /openapi.json`, `POST /v1/generate`, `POST /v1/compile`,
`POST /v1/tokenize` (plus `OPTIONS` preflight). The bundled `local` adapter
abstains from `/v1/generate` and returns `status: "stub"` for `/v1/compile`;
configure an adapter command/module to run a real local runtime/compiler.
Full schemas and policies are in the
[API reference](api-reference.md#http-api). No external AI or telemetry is
involved; the server talks only to the local runtime/adapter.

```sh
qwan serve out/model.qbin --host 127.0.0.1 --port 8080
qwan serve out/model.qbin --port 0 --log-format json
```

Exit codes: `0` normal shutdown, `1` startup/export failure, `2` configuration
error, `130` keyboard interrupt before the server loop. On startup it logs a
`serve_started` event with the actual URL/port.

> **Status.** `serve` config/app/adapters/tokenizer/log/metrics/rate-limit/
> OpenAPI/server/CLI modules exist under `cli/src/commands/serve/`, but the
> swarm did not run the server. The top-level `qwan_cli` entry package is
> still pending, so invoke through your packaged entry point once installed.

See [Serving](guides/serving.md).

#### `qwan bench`

Run local benchmarks and record measured results. QWAN makes no unmeasured
performance claims; benchmarking is how you obtain numbers for your host.

```text
qwan bench [MODEL] [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `MODEL` | PATH | config/default | Compiled `.qbin` bank. |
| `--suite` | `latency\|throughput\|compile\|retrieval\|all` | `latency` | Benchmark group. |
| `--iterations` | INT | `10` | Measured iterations per workload. |
| `--warmup` | INT | `2` | Unmeasured warmup iterations. |
| `--batch-size` | INT[,INT…] | `1` | Batch size(s) to sweep. |
| `--seq-len` | INT[,INT…] | `128` | Sequence length(s) to sweep. |
| `--context-len` | INT[,INT…] | model default | Context lengths for retrieval/inference. |
| `--threads` | INT[,INT…] | `1` | Thread counts to sweep. |
| `--quantization` | auto | model | Label/report quantization if compiling in the compile suite. |
| `--spec` | PATH | project `model.qms` | Spec for compile benchmarks. |
| `--out` | PATH | none | Write JSON report. |
| `--format` | `json\|md\|html\|text` | `text` | Report format. |
| `--baseline` | PATH | none | Compare against a previous report. |
| `--compare` | PATH | none | Alias/companion to baseline comparison. |
| `--record` | – | off | Append result to project benchmark history under `.qwan/bench/`. |
| `--json` | – | off | Shortcut for `--format json` to stdout. |

Each report records host/CPU/OS, build identifiers/checksums, sample counts,
and dispersion (min/mean/median/p95) so numbers are reproducible. Do not
publish numbers without the report that produced them.

```sh
qwan bench out/model.qbin --suite throughput --batch-size 1,4 --seq-len 64,128 --out bench.json
qwan bench out/model.qbin --suite retrieval --iterations 50 --compare prev.json
```

See [Benchmarking](guides/benchmarking.md).

#### `qwan studio`

Launch the rebuilt studio workbench (static TypeScript/HTML views with local
graph/explorer/train/settings views and the compiler bridge), or serve it in
headless/bridge mode.

```text
qwan studio [MODEL] [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `MODEL` | PATH | project output | Optional `.qbin` to open. |
| `--model`, `-m` | PATH | same | Explicit model path. |
| `--project`, `-p` | PATH | cwd/project | Project root. |
| `--view` | `home\|graph\|explorer\|train\|settings` | `home` | Initial studio view. |
| `--host` | ADDR | `127.0.0.1` | Bind address for the local workbench server. |
| `--port` | INT | `8765` | Port for studio/bridge (`0` = ephemeral). |
| `--bridge` | `http\|stdio\|preview` | `http` | Compiler bridge transport. `preview` never runs the native compiler and marks output `preview: true`. |
| `--read-only` | – | off | Disable editing/compile actions in the studio. |
| `--no-open` | – | off | Do not open a browser. |
| `--theme` | NAME | config | Studio theme. |
| `--log-level` | LEVEL | `info` | Log verbosity. |
| `--headless` | – | off | Serve assets/bridge without opening UI; print URL. |

```sh
qwan studio out/model.qbin --view graph
qwan studio --project . --port 8765 --no-open
```

See [Projects](guides/projects.md#studio) and the
[API reference](api-reference.md#studio-compiler-bridge-protocol).

#### `qwan models`

Manage the local model registry and model files. **No command downloads
external AI models or contacts a model hub.**

```text
qwan models <subcommand> [OPTIONS]
```

| Subcommand | Description |
| --- | --- |
| `list` (alias `ls`) | List registered/local models with path, size, version, and validity. |
| `show NAME` | Show metadata and inspection summary for one model. |
| `register PATH [NAME]` (alias `add`) | Add an existing local `.qbin` to the local registry. |
| `import PATH` | Validate and copy/register a local `.qbin` into the managed models directory. |
| `remove NAME` (alias `rm`) | Remove a registry entry (and optionally the file). |
| `path [NAME]` | Print the resolved path of a registered model or the models directory. |
| `verify [NAME]` | Run checksum/format validation on one or all registered models. |
| `prune` | Remove stale registry entries and unreferenced temporary files. |

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--root` | PATH | XDG data `qwan/models` | Override managed models directory. |
| `--json` | – | off | JSON output. |
| `--verify` | – | on for list/import | Verify checksums while listing/importing. |
| `--force` | – | off | Overwrite existing registry entry/file. |
| `--delete-files` | – | off | With `remove`, delete the model file. |
| `--dry-run` | – | off | Show actions without changing files/registry. |

```sh
qwan models list --json
qwan models import ./out/model.qbin demo
qwan models verify --json
qwan models path demo
```

#### `qwan config`

Read and write CLI/project configuration.

```text
qwan config <subcommand> [KEY] [VALUE] [OPTIONS]
```

| Subcommand | Description |
| --- | --- |
| `list` (alias `ls`) | List effective configuration with origins. |
| `get KEY` | Print a value (dotted key, e.g. `runtime.threads`). |
| `set KEY VALUE` | Set a value in the selected scope. |
| `unset KEY` | Remove a key from the selected scope. |
| `edit` | Open the config file in `$EDITOR`. |
| `path` | Print the active config file path(s). |
| `reset` | Restore selected scope to defaults (prompts unless `--yes`). |
| `validate` | Validate config files and report unknown/invalid keys. |

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--global`, `-g` | – | default for read | Operate on the user config (`~/.config/qwan/config.toml`). |
| `--project`, `-p` | PATH | detected | Operate on project `qwan.toml`. |
| `--local` | – | off | Operate on local overlay `.qwan/local.toml`. |
| `--json` | – | off | JSON output (list/get). |
| `--show-origin` | – | on for list | Include source of each effective value. |
| `--dry-run` | – | off | Print change without writing. |
| `--force` | – | off | Write even if file has parse warnings. |

```sh
qwan config get runtime.threads
qwan config set compiler.alignment 128 --project .
qwan config list --show-origin --json
```

See [Configuration](guides/config.md).

#### `qwan pack`

Create a self-contained redistribution bundle (model + manifest + docs/
licenses) for offline sharing or publishing.

```text
qwan pack [MODEL] [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `MODEL` | PATH | project output | `.qbin` to package. |
| `--out`, `-o` | PATH | `dist/<name>.qwanpack` | Output bundle path. |
| `--name` | NAME | model name | Package name recorded in manifest. |
| `--version` | TEXT | model/config version | Package version. |
| `--include` | PATH (repeatable) | none | Additional local files (card, license, notes). |
| `--manifest` | PATH | generated | Supply an existing manifest JSON to include/validate. |
| `--checksum` | `crc32c\|sha256` | `crc32c` | Additional checksum recorded in manifest. |
| `--zip` | – | on | Produce a compressed archive (otherwise a directory bundle). |
| `--no-zip` | – | off | Directory bundle only. |
| `--sign` | none | – | Reserved; local detached checksum file only (`--checksum-file`). |
| `--checksum-file` | PATH | `<out>.crc32c` | Write a detached checksum file. |
| `--force` | – | off | Overwrite existing output. |
| `--dry-run` | – | off | List what would be packaged. |

```sh
qwan pack out/model.qbin --name demo --version 1.0.0 --include README.md,LICENSE
qwan pack out/model.qbin --out dist/demo.qwanpack --checksum crc32c
```

See [Publishing](guides/publishing.md).

---

### Maintenance and installation

#### `qwan doctor`

Diagnose the local environment and project setup.

```text
qwan doctor [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--model` | PATH | none | Also validate/inspect this `.qbin`. |
| `--project` | PATH | detected | Check project files/config. |
| `--deep` | – | off | Run extended checks (write permissions, full checksum verify, bridge round-trip dry checks). |
| `--fix` | – | off | Attempt safe local fixes (create missing dirs, remove stale lock files); never touches user data without confirmation. |
| `--json` | – | off | JSON report. |
| `--strict` | – | off | Exit non-zero on warnings as well as failures. |

Checks include Python version, importability of optional UI packages, presence
of `qwan-compile`/`qwan-run`, config syntax, project state, model format
version, and writable output directories. Doctor never sends data over the
network.

```sh
qwan doctor
qwan doctor --model out/model.qbin --deep --json
```

See [Troubleshooting](guides/troubleshooting.md).

#### `qwan install`

Install or wire QWAN components into a prefix (`--methods`: pip/pipx/script/
core). Intended as a local, reviewable wrapper around the repository's install
assets.

```text
qwan install [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--method` | `auto\|pip\|pipx\|script\|core` | `auto` | Installation strategy. |
| `--prefix` | PATH | user prefix (`~/.local`) | Install prefix for core/scripts. |
| `--user` | – | on for pip/script | User-scoped install. |
| `--system` | – | off | System-wide install (requires permissions). |
| `--core-only` | – | off | Install only native binaries/headers/library. |
| `--cli-only` | – | off | Install only the Python CLI. |
| `--from` | PATH | current repo | Local source/wheel/bundle to install from. |
| `--version` | TEXT | current | Version label/selection from local artifacts. |
| `--dry-run` | – | off | Print planned commands/files without executing. |
| `--force` | – | off | Reinstall/overwrite existing install. |
| `--no-path` | – | off | Do not modify shell PATH hints. |
| `--yes`, `-y` | – | off | Skip confirmation. |

```sh
qwan install --method core --prefix "$HOME/.local" --dry-run
qwan install --method pip --user
```

See [Installation](installation.md).

#### `qwan update`

Verify or update a local installation from local artifacts. There is no
remote model download and no telemetry.

```text
qwan update [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--check` | – | off | Report detected versions and whether local artifacts differ; makes no changes. |
| `--from` | PATH | none | Local checkout, wheel/sdist, or core bundle to install/rebuild from. |
| `--core` | – | off | Update/rebuild native core only. |
| `--cli` | – | off | Update Python CLI only. |
| `--prefix` | PATH | detected | Prefix for core install. |
| `--dry-run` | – | off | Show planned actions. |
| `--rebuild` | – | off | Force rebuild from the local source tree. |
| `--yes`, `-y` | – | off | Skip confirmation. |
| `--json` | – | off | Machine-readable result. |

If no local source/bundle is supplied, `--check` only compares recorded
versions; `qwan update` does not fetch arbitrary code from the network.

```sh
qwan update --check
qwan update --from . --core --cli --dry-run
```

#### `qwan uninstall`

Remove QWAN components installed by `qwan install`/install scripts, with an
explicit preview.

```text
qwan uninstall [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--method` | `auto\|pip\|pipx\|script\|core` | `auto` | Uninstall strategy matching the install. |
| `--prefix` | PATH | detected/`~/.local` | Core install prefix. |
| `--user` / `--system` | – | user | Scope selection. |
| `--core-only` / `--cli-only` | – | off | Limit removal to one layer. |
| `--purge` | – | off | Also remove user config, caches, managed models, and state. |
| `--keep-config` | – | on | Preserve config even if purge-like flags are used. |
| `--dry-run` | – | off | List files/packages that would be removed. |
| `--yes`, `-y` | – | off | Skip confirmation. |
| `--force` | – | off | Continue past missing components. |

```sh
qwan uninstall --dry-run
qwan uninstall --cli-only --yes
```

#### `qwan completion`

Generate shell completion scripts.

```text
qwan completion [SHELL] [OPTIONS]
```

| Argument/Option | Value | Default | Description |
| --- | --- | --- | --- |
| `SHELL` | `bash\|zsh\|fish\|powershell` | `$SHELL` basename | Target shell. |
| `--install` | – | off | Print install instructions/snippet; with `--write` installs to the user completion path. |
| `--write` | – | off | Write completion file to the detected user directory. |
| `--json` | – | off | List available commands/options as JSON (for completion engines). |

```sh
qwan completion bash
eval "$(qwan completion bash)"
qwan completion zsh --write
```

#### `qwan version`

Alias for `--version`; also available as a subcommand.

```text
qwan version [--json]
```

Prints CLI version (`2.0.0` line from `VERSION`), Python version, and detected
`qwan-compile`/`qwan-run` versions when available.

#### `qwan help`

```text
qwan help [COMMAND]
```

Shows top-level help or detailed help for `COMMAND` (equivalent to
`qwan COMMAND --help`).

#### `qwan` (no arguments)

On an interactive TTY, prints a concise welcome/help summary and available
commands (or opens the Textual home only when configured). On a non-TTY it
prints help and exits `0`. It never prompts for network access.

#### `qwan plugins` *(not a Run 2 command)*

Plugin discovery/configuration is handled through
[`qwan config`](guides/config.md#plugins) and the local plugin directory
described in the [Plugins guide](guides/plugins.md). No hosted plugin
marketplace exists.

---

## Engine executables (native)

The C++17 core builds two executables with standard library + pthreads only.
Their sources are part of the Run 1 engine tree and Run 2 integration; the
swarm did not compile them. The confirmed build contract (from `Makefile`) is:

| Target | Output | Notes |
| --- | --- | --- |
| `make lib` | `build/libqwan.a` | Static runtime/format/compiler/trainer library |
| `make compiler` | `build/qwan-compile` | Compiler frontend → IR → qbin v2 writer |
| `make run` | `build/qwan-run` | Runtime loader/executor bridge/CLI |
| `make qbin` | `compiled/qwan.qbin` | Runs `qwan-compile --dataset dataset --out compiled/qwan.qbin` |
| `make install-sys PREFIX=…` | `$PREFIX/bin/...` | Installs binaries, library, headers, pkg-config/CMake files |

### `qwan-compile` *(native)*

```text
qwan-compile [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--dataset` | DIR | `dataset` (Makefile call) | **Confirmed by the build recipe.** Local dataset directory used for tokenizer/index inputs. |
| `--out` | PATH | `compiled/qwan.qbin` | **Confirmed by the build recipe.** Output qbin v2 path. |
| `--spec`, `-s` | PATH | project/default spec | Model spec (`.qms`) to compile. *(entry-point contract; confirm with `--help` after integration)* |
| `--tokenizer` | PATH | derived | Tokenizer source/tables. |
| `--model-name` | NAME | spec value | Model name metadata. |
| `--quantization` | `fp32\|int8\|int4` | `fp32` | Weight quantization. |
| `--alignment` | `64\|128\|256\|512` | `64` | Section alignment. |
| `--manifest` | PATH | none | Build manifest JSON output. |
| `--check` | – | off | Validate without writing. |
| `--force` | – | off | Overwrite output. |
| `--threads` | INT | `1` | Worker hint. |
| `--json` | – | off | JSON diagnostics/summary. |
| `--version`, `--help` | – | – | Version/help. |

The Makefile's `qbin` target establishes the minimal invocation contract:
`./build/qwan-compile --dataset dataset --out compiled/qwan.qbin`. The
compiler backend emits a manifest and deterministic bytes; see
[Compiling](guides/compiling.md) and [`spec/qbin-v2.md`](spec/qbin-v2.md).

### `qwan-run` *(native)*

`qwan-run` is the runtime/bridge executable around `libqwan` and the loader /
scheduler / kernels. Run 1 landed the library components; the executable
entry point is expected under `src/runtime/` (`main.cpp`, `*_main.cpp`,
`cli/`, or `bridge/`) per `Makefile`. Until the entry point lands, embed
`libqwan` directly using the [API reference](api-reference.md).

Intended invocation contract:

```text
qwan-run --model PATH [--validate | --inspect | --run] [OPTIONS]
```

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `--model`, `-m` | PATH | required | qbin v2 bank to open/map read-only. |
| `--validate` | – | off | Full container/section validation, print report, exit. |
| `--inspect` | – | off | Print metadata/section/tensor/graph summary. |
| `--run` | – | default | Execute graph with supplied inputs. |
| `--input` | NAME=PATH or JSON | none | Bind graph input tensor data/shape. |
| `--output` | PATH | stdout | Write graph outputs (JSON/binary). |
| `--json` | – | off | JSON output mode. |
| `--threads` | INT | `1` | Compute threads. |
| `--strict` | – | on | Strict qbin version/checksum validation. |
| `--bridge` | `stdio` | none | NDJSON bridge mode for the studio/CLI. |
| `--version`, `--help` | – | – | Version/help. |

### `libqwan` (embedding)

Link `libqwan.a` with `-pthread`, include `include/qbin/`, and use
`qwan::runtime::Loader` / `GraphExecutor` (container headers in `include/qbin/`
use `namespace qbin`). See
[DEPENDENCY.md](DEPENDENCY.md), [API reference](api-reference.md), and the
[qbin v2 overview](qbin-v2-overview.md).

---

## How this reference is maintained

This page is currently **hand-authored** for Run 2 (agent A42) from the command
roster in `docs/swarm/claims.md`, `ROADMAP.md`, the studio bridge protocol,
and the engine specs. It is intentionally written in an auto-generated-manual
style so it can be checked against the CLI automatically.

When the CLI entry point (`cli/src/qwan_cli/main.py`) and per-command modules
land, this reference should be regenerated/validated from the real help text
rather than edited ad hoc:

```text
# Target maintenance flow (once the CLI is runnable and verified):
qwan --help
qwan <command> --help            # for every command/subcommand
qwan completion --json           # machine-readable command/option tree
```

A generator script that walks the command registry (or parses the
`completion --json` output) and emits `docs/cli-reference.md` should live
alongside docs tooling; it is **not** checked in by this pass because the CLI
is not yet runnable in the swarm environment and a generator would otherwise
be an unverified stub. Until then, `docs/spec/cli-*.md` and
`qwan <command> --help` are the source of truth; record any mismatch in
`docs/swarm/coordination.md` so the docs owner can reconcile this page.

See also the [API reference](api-reference.md) for the Python adapter
interfaces behind these commands and the [Configuration guide](guides/config.md)
for config keys referenced by options above.
