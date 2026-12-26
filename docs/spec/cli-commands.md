# QWAN CLI — Command Taxonomy and Contracts

Status: **normative** for Run 2. Owner: A01. Depends on `cli-stack.md`
(locked Python 3.10+ / Textual / Rich stack), `cli-output.md`,
`cli-precedence.md`, `cli-theme.md`, `cli-keybinds.md`, `cli-plugins.md`, and
`cli-layout.md`.

All commands share one parser, one runtime context, one error/exit-code model,
and three renderings of typed results: human, plain, JSON. No command may
implement a private flag parser or print directly from a service.

---

## 1. Grammar and invocation

```text
qwan [GLOBAL FLAGS] <command> [COMMAND FLAGS] [ARGS...]
qwan <command> [ARGS...] [GLOBAL FLAGS]
qwan                     # TTY: open studio home; non-TTY: print help
qwan --help | -h
qwan --version | -V
```

- Global flags are accepted before or after the command and its flags, up to
  `--`. For repeated scalar flags the **last occurrence wins**; repeatable
  flags accumulate; mutually exclusive flags are a usage error (exit 2), not
  "last wins".
- `--` ends flag parsing; remaining tokens are positional even if they start
  with `-`.
- Command names are case-sensitive lowercase ASCII and may be abbreviated
  **only** by declared aliases (Section 2), never by prefix guessing.
- `qwan help [COMMAND]` and `qwan COMMAND --help` render the same page.
- Unknown command, unknown flag, missing value, bad enum, or extra positional
  → exit 2 with `E_USAGE` and a hint pointing at `qwan COMMAND --help`.
- An empty positional string is allowed only where stated; paths are expanded
  for `~` and env vars only on explicit user-supplied path values, never in
  machine-readable output (which always reports normalized absolute paths).

### Target resolution (`MODEL`, `TARGET`)

Commands accepting a model/artifact target resolve in this order and stop at
the first hit:

1. An existing file/dir path (explicit separator, `.qbin`, `.qms`, `.qwanpack`,
   or `./`, `../`, `~`).
2. Exact artifact ID in the project registry (`.qwan/artifacts.json`).
3. Unique name match in the project registry (including `name.qbin`, stem, or
   model name recorded in the registry).
4. Same lookup in the user/global QWAN artifact catalog.
5. Not found → exit 4 (`E_TARGET_NOT_FOUND`). Multiple name matches in the
   same scope → exit 2 (`E_TARGET_AMBIGUOUS`) listing candidates; never pick
   arbitrarily.

Registry entries record absolute path at creation time; `info`/`ls` report
whether the file still exists. Reading a target never requires write access to
the project.

---

## 2. Global flags

| Flag | Values / repeat | Meaning |
|---|---|---|
| `-h, --help` | flag | Show help for the current command; if before a command, root help. |
| `-V, --version` | flag | Same as `qwan version` (root only; not valid after a subcommand). |
| `--json` | flag | Machine mode: stdout is one JSON envelope (NDJSON for documented stream commands). Implies `--no-input` and no prompts/TUI. |
| `--plain` | flag | Plain mode: no ANSI, no Unicode boxes, no spinners; stable text for humans/grep. |
| `--color MODE` | `auto` (default), `always`, `never` | Color policy; overrides env/config. |
| `--no-color` | flag | Alias for `--color never`; conflicts with `--color`. |
| `--ascii` | flag | Force ASCII glyphs (still colored if color is enabled). |
| `--no-motion` | flag | Disable animation/spinners/gradients; static progress. |
| `--theme NAME` | theme id | Select TUI/human palette (`qwan-dark`, `qwan-light`, `qwan-high-contrast`, or installed plugin theme). |
| `--width N` | `20..1000` | Override detected terminal width for wrapping/tables. |
| `--tui` | flag | Request the full-screen mode where a command offers one. Conflicts with `--json`, `--plain`, `--no-tui`, or non-TTY streams. |
| `--no-tui` | flag | Never enter a TUI; use line/human mode. |
| `--yes`, `-y` | flag | Confirm prompts/destructive actions, implies `--no-input` for confirmation only. |
| `--no-input` | flag | Never read stdin for prompts; missing required input → exit 2. |
| `-q, --quiet` | flag | Suppress progress, hints, and non-error logs; keeps the command's primary result. Conflicts with `-v/--verbose`. |
| `-v, --verbose` | repeatable | `-v` info logs, `-vv` debug, `-vvv` trace; conflicts with `--quiet`. |
| `--debug` | flag | Debug/trace logging, full tracebacks and timing on stderr (or JSON `error.debug` in `--json`); implies `-vvv`. |
| `--log-file PATH` | path | Append structured log lines to file (never stdout). Creates parent dirs; failure → exit 6. |
| `--timing` | flag | Include `meta.elapsed_ms`/phase timings (always present in JSON `meta.elapsed_ms`; flag adds human timing footer and verbose breakdown). |
| `--cwd PATH` | dir | Change working directory before project discovery; must exist → else exit 4. |
| `--project PATH` | dir | Explicit project root; must exist and be a directory → else exit 4. Disables upward discovery. |
| `--config PATH` | file | Use only this config file (replaces project/user/system layers; env and flags still win). Must exist → exit 4. |
| `--no-config` | flag | Disable all config files (defaults + env + flags only). Conflicts with `--config`. |
| `--profile NAME` | name `[a-z0-9][a-z0-9_-]*` | Select profile override for this invocation; for `config set/unset`, target that profile block instead. |
| `--no-profile` | flag | Ignore `defaults.profile`/`QWAN_PROFILE`; no profile overlay. Conflicts with `--profile`. |
| `--offline` | flag | Forbid any outbound network for the invocation; network-requiring plugin/provider paths return `E_OFFLINE` (exit 10). Built-ins are offline anyway. |
| `--plugin-dir PATH` | repeatable | Add a highest-priority local plugin directory for this invocation (read-only discover; trust still applies). |
| `--no-plugins` | flag | Skip all non-built-in plugins, including trusted ones. |

Global flag conflicts (`--json`+`--plain`, `--tui`+`--json`, `--tui`+`--plain`,
`--tui`+`--no-tui`, `--config`+`--no-config`, `--profile`+`--no-profile`,
`--color`+`--no-color`, `--quiet`+`--verbose`) are exit 2
(`E_FLAG_CONFLICT`). Command-local `--tui` has the same semantics as the
global flag.

Environment equivalences, config keys, and precedence are specified in
`cli-precedence.md`; rendering details in `cli-output.md`.

---

## 3. Command catalog

24 top-level commands. "TUI" is the full-screen mode; every other command is
non-interactive and has human, plain, and JSON renderings.

| Command | Aliases | Group | Default output kind | TUI mode |
|---|---|---|---|---|
| `init` | — | Project | record | no |
| `new` | — | Project | record | no |
| `compile` | `build`, `c` | Build | record + diagnostics | `--tui` build monitor |
| `train` | `fit` | Train | streaming events / record | `--tui` run dashboard |
| `run` | `infer`, `predict` | Run | stream or record | `--tui` playground |
| `chat` | `repl` | Run | interactive transcript / NDJSON | default on TTY; `--tui` explicit |
| `inspect` | `i` | Inspect | record (area-dependent) | `--tui` explorer |
| `doctor` | `diag` | Inspect | checks list | `--watch` dashboard / `--tui` |
| `install` | `add` | Toolchain | record | no |
| `update` | `upgrade` | Toolchain | record | no |
| `uninstall` | — | Toolchain | record | no |
| `serve` | `server` | Run | record + logs | no |
| `bench` | `benchmark` | Inspect | table + record | no (live table is human mode) |
| `config` | `cfg` | Config | record / value | no |
| `ls` | `list` | Artifacts | list/table | no |
| `info` | — | Artifacts | record | no |
| `rm` | `remove`, `del` | Artifacts | list/record | no |
| `pack` | `bundle` | Artifacts | record | no |
| `unpack` | `extract` | Artifacts | record | no |
| `studio` | `ui`, `tui` | Studio | record (`--plain`) or TUI | always (or `--plain` summary) |
| `plugins` | `plugin` | Extend | list/record | no |
| `help` | `?` (as first arg) | Meta | prose / record | help overlay in TUI |
| `completions` | `completion` | Meta | script / record | no |
| `version` | `-V`, `--version` | Meta | record | no |

### 3.1 Invocation precedence for selecting a mode

1. `--json` → JSON mode (even on non-TTY). `--plain` → plain mode.
2. Explicit `--tui` → TUI if the command supports it; otherwise exit 2
   `E_TUI_UNSUPPORTED`.
3. `--no-tui` (or non-TTY stdin/stdout) → line/non-interactive behavior; TUI is
   never entered without both stdin and stdout TTYs.
4. TTY + command has a default TUI behavior (`studio`, `chat`, bare `qwan`) →
   TUI if the stack is available; otherwise plain/line fallback (see
   `cli-stack.md` §9).
5. Otherwise human mode.

`--json` and `--plain` are available on every command. `--plain` on a TUI-first
command prints the documented non-interactive summary and exits 0 rather than
complaining.

---

## 4. Exit codes

| Code | Name | Meaning |
|---|---|---|
| 0 | `OK` | Command completed successfully (including healthy doctor with warnings, empty `ls`, up-to-date `update --check`). |
| 1 | `FAILED` | Command ran but operation failed: compiler/runtime/training error, unhealthy doctor, failed bench case, plugin handler error, editor exited nonzero. |
| 2 | `USAGE` | Bad command/flag/argument/value, missing required input, ambiguous target, flag conflict, confirmation required in non-interactive mode, unsupported `--tui` for command. |
| 3 | `CONFIG` | Missing/invalid config file, unknown config key, missing/invalid profile, no initialized project where required, no update source configured. |
| 4 | `NOT_FOUND` | Target, path, dataset, session, plugin, or artifact not found. |
| 5 | `CONFLICT` | Already exists without `--force`, active lock/busy resource, duplicate name, attempted downgrade without opt-in. |
| 6 | `PERMISSION` | Filesystem/OS permission denied, read-only location, cannot create log/config. |
| 7 | `BACKEND` | Native tool/backend missing, incompatible, or lacks a required capability (`E_BACKEND_UNAVAILABLE`, `E_BACKEND_UNSUPPORTED`, `E_BACKEND_VERSION`). |
| 8 | `INTEGRITY` | Checksum/signature/manifest mismatch, corrupt qbin/archive, invalid format, failed verification. |
| 9 | `CANCELLED` | User cancellation (Ctrl-C) or operation timeout honored cleanly. |
| 10 | `TRANSPORT` | Local bind/network/transport failure, `serve` error, offline-forbidden network attempt. |
| 11 | `PARTIAL` | Batch operation completed with at least one item failed/skipped; per-item results in output. |
| 12 | `TUI_UNAVAILABLE` | TUI requested/required but Textual/Rich missing, TTY absent, or terminal unsupported; use `--plain` or `--no-tui`. |
| 13 | — | Reserved. Do not use. |
| 14 | `PLATFORM` | Unsupported platform/architecture, ANSI/VT enablement impossible where mandatory, invalid platform path. |
| 128+N | `SIGNAL` | Process terminated by unhandled signal N (e.g. 130 for SIGINT externally killed); graceful Ctrl-C normally returns 9. |

Rules:

- Exit code is the single automation authority; JSON `ok`/`error.code` must
  agree with it. `ok: true` iff exit 0; `status: "partial"` and `ok: false`
  for exit 11.
- Diagnostics of severity `error` from a backend cause exit 1 even if the
  backend process exits nonzero without a mapped code. Exit 7 is only for
  missing/incompatible backend invocation.
- A failure to load config before a command can run exits 3. `doctor` reports
  config-load failure as a failed check but preserves exit 3 so scripts can
  distinguish config from health failures.
- No command calls `sys.exit` internally; handlers return results or raise
  typed `QwanError` subclasses mapped centrally (see `cli-layout.md`).

---

## 5. Shared output contract (summary)

Full rules live in `cli-output.md`. Each command's `data` shape below is
normative for the JSON envelope:

```json
{
  "schema_version": "1.0",
  "ok": true,
  "status": "ok",
  "command": "compile",
  "data": {},
  "diagnostics": [],
  "error": null,
  "meta": {
    "qwan_version": "2.0.0",
    "elapsed_ms": 12,
    "mode": "json",
    "profile": null
  }
}
```

- Human mode: headline, key/value summary, tables/cards, diagnostics, next-step
  hints. Color/icons depend on terminal tier and theme.
- Plain mode: stable UTF-8 (ASCII when `--ascii`/ascii tier) `key: value` lines
  and TSV tables, no ANSI, no spinners, no box drawing, no terminal-width
  truncation. One trailing newline.
- JSON mode: single envelope to stdout, UTF-8, trailing newline, sorted schema
  key order, `ensure_ascii=false`; no progress/spinner on stdout. Streamable
  commands are documented below and in `cli-output.md`.
- Every command writes human/plain/JSON **payload** to stdout and diagnostics,
  progress, logs, prompts, spinners to stderr (prompts only when interactive;
  never with `--json`/`--plain`/`--no-input`).
- Output fields below are mandatory unless marked optional. Backend-dependent
  values (section tables, tensor stats) are omitted or `null` when the backend
  cannot report them; they are never invented.

---

## 6. Project commands

### 6.1 `qwan init [PATH]`

Scaffold a QWAN project without running the compiler or network.

- **Arguments:** `PATH` optional target directory; default cwd. Must be empty
  or contain only QWAN project files (`qwan.toml`, `model.qms`, `models/`,
  `data/`, `compiled/`, `.qwan/`, `.gitignore`), or already a QWAN project.
- **Flags:**

| Flag | Default | Meaning |
|---|---|---|
| `--name NAME` | directory basename, slugified | Project/model base name (`[a-z0-9][a-z0-9_-]{0,63}` after slugify; invalid → 2). |
| `--template minimal\|chat\|retrieval` | `minimal` | Starter `model.qms` and example notes. Generated specs must parse per `model-spec-language.md` or fail honestly at compile. |
| `--force` | off | Allow initializing an existing non-empty directory that is not yet a QWAN project; existing files are never overwritten (already-present starter files are skipped). |
| `--no-gitignore` | off | Do not create/update `.gitignore`. |

- **Creates/updates:** `qwan.toml` (project name, default profile, spec path
  `model.qms`, default output `compiled/<name>.qbin`), `model.qms`,
  `.qwan/` state directory, empty `models/` and `data/` directories (no fake
  data files), and `.gitignore` entries `.qwan/` and `compiled/` (existing
  `.gitignore` gets a single marked block; entries are never duplicated).
  `compiled/` is omitted until compile creates it.
- **Behavior:** never writes outside `PATH`; refuses symlinked target paths
  escaping `PATH`. If the target already has `qwan.toml` → exit 5
  (`E_ALREADY_INITIALIZED`) even with `--force`. An existing non-empty
  directory without `qwan.toml` requires `--force` (otherwise exit 5). With
  `--force`, existing files are preserved and reported in `data.skipped`; only
  missing starter files are created atomically. Exit remains 0 if files were
  skipped.
- **`data`:** `{root, name, template, created:[relpath...], updated:[...],
  skipped:[...], next_steps:[...]}`.
- **Exit:** 0; 2 invalid name/template; 5 already initialized or existing
  non-empty directory without `--force`; 6 permission or uncreatable path;
  8 template checksum invalid; 14 unsupported platform path.

### 6.2 `qwan new KIND NAME`

Create a new model spec or dataset directory inside the current project.

- **Arguments:** `KIND` ∈ `model`, `dataset`; `NAME` slug
  `[a-z0-9][a-z0-9_-]{0,63}` (no path separators, no leading `-`).
- **Flags:**

| Flag | Applies | Meaning |
|---|---|---|
| `--template minimal\|chat\|retrieval` | model | Starter content; default `minimal`. |
| `--from FILE` | model | Copy an existing `.qms` file instead of a template (validated readable UTF-8, ≤1 MiB); conflicts with `--template`. |
| `--set-default` | model | Update project config `project.spec` to the new relative path (atomic config edit). |
| `--force` | both | Overwrite existing files, preserving any unrelated files in dataset dirs. |

- **Creates:** model → `models/<slug>.qms`; dataset → `data/<slug>/` with
  `README.md` and `corpus.txt` sample seed (clearly marked sample). Requires
  an initialized project root (discovered upward); otherwise exit 3
  (`E_NO_PROJECT`, hint `qwan init`).
- **`data`:** `{kind, name, path, template, created:[...], default_updated:bool}`.
- **Exit:** 0; 2 invalid kind/name or conflicting flags; 3 no project/outside
  project root; 4 `--from` file missing; 5 target exists without `--force`;
  6 permission.

---

## 7. Build and train commands

### 7.1 `qwan compile [SPEC]`

Compile a declarative `.qms` model spec and optional dataset/tokenizer into a
qbin v2 artifact via the native compiler backend.

- **Arguments:** `SPEC` optional path (default: positional if given, else
  resolved `project.spec`, else `model.qms` in project/cwd). Must exist → 4.
- **Flags:**

| Flag | Default | Meaning |
|---|---|---|
| `-o, --out PATH` | config `compile.out` or `compiled/<spec-stem>.qbin` | Output artifact path; relative to project root (or cwd if no project). |
| `--dataset DIR` | config `compile.dataset` or none | Dataset directory passed to the compiler; must exist → 4. |
| `--tokenizer PATH` | config `compile.tokenizer` or none | Tokenizer source/artifact passed to compiler; must exist → 4. |
| `--quantization fp32\|int8\|int4` | config or `fp32` | Output tensor quantization mode. |
| `--threads N` | config or `0` (auto) | `0` lets native compiler decide; `1..4096` explicit. |
| `--alignment N` | config or `64` | Power-of-two section alignment `64..65536` (validated like studio options). |
| `--index / --no-index` | config or enabled | Include/exclude BM25 retrieval index. |
| `--patterns / --no-patterns` | config or enabled | Include/exclude pattern tables. |
| `--with-tokenizer / --without-tokenizer` | config or enabled | Include tokenizer tables (without-tokenizer is passed to backend and rejected by it if the model requires tokenizer). |
| `--check` | off | Parse/validate only: no output write, no artifact registry entry; requires compiler `--check` capability. |
| `--emit-ir PATH` | none | Ask backend to write a textual/JSON IR dump to PATH; allowed with or without `--check`, requires backend capability (`E_BACKEND_UNSUPPORTED` otherwise). |
| `--no-overwrite` | off | Fail with exit 5 if output path already exists. Default: atomic replace after success. |
| `--tui` | off | Live build monitor (progress stages, logs, diagnostics); requires TTY + Textual/Rich. |

- **Behavior:** acquires an exclusive lock on the output path (exit 5 if held
  by a live process). Writes to a sibling temp path `<out>.tmp-<pid>-<rand>`
  and atomically renames only after the backend reports success and output
  exists with non-zero size. On failure/cancel the temp file is removed and
  any prior output remains untouched. Registers/replaces the artifact entry in
  `.qwan/artifacts.json` only on success (unless `--check`). Diagnostics from
  the compiler (`QMSxxxx` etc.) are preserved verbatim with `source:"compiler"`.
  Ctrl-C forwards cancellation; exit 9.
- **`data` (normal):** `{spec, out, bytes, quantization, alignment, includes:
  {tokenizer,index,patterns}, sections?: [{id,kind,name,offset,size,count,
  alignment,crc32c,crc32,payload_version}], checksums?: {file_crc32c,
  file_crc32}, diagnostics_count:{error,warning,info}, artifact_id?,
  artifact_registered:bool, checked:false}`. With `--check`: `{spec, checked:
  true, diagnostics_count, ir_path?}` (no `out`/`bytes`).
- **`--json` + `--tui`:** conflict (exit 2). Without `--tui`, `--json` emits
  one envelope on completion; progress is suppressed. `--json` diagnostics are
  included in the envelope (not printed to stderr).
- **Exit:** 0; 1 compile errors/generation failure; 2 flags/values; 3 config;
  4 spec/dataset/tokenizer missing; 5 lock or `--no-overwrite`; 6 permission;
  7 backend missing/unsupported capability/version; 8 backend success but
  output missing/empty/checksum verification fails; 9 cancel; 12 `--tui`
  unavailable; 14 platform.

### 7.2 `qwan train [SPEC]`

Run the native local training loop and emit a trained qbin v2 artifact. Long
running; progress is first-class.

- **Arguments:** `SPEC` optional (same defaulting as `compile`).
- **Flags:**

| Flag | Default | Meaning |
|---|---|---|
| `--dataset DIR` | config `train.dataset` | Required training dataset directory (flag or config); missing → 3/4; flag precedence. |
| `-o, --out PATH` | config or `compiled/<name>.trained.qbin` | Final artifact path; atomic replace unless `--no-overwrite`. |
| `--run-id ID` | generated `tr-<yymmdd-hhmmss>-<4 hex>` | Run identifier matching `[a-z0-9][a-z0-9_-]{2,47}`; must not exist. |
| `--epochs N` | 1 | Positive integer epochs. |
| `--steps N` | config/backend default | Optional positive max-step cap. `--steps` and `--epochs` may both be set; training stops at whichever limit is reached first, and the backend interprets `--steps` as the hard optimizer-step cap. |
| `--batch-size N` | config/backend default | Positive integer. |
| `--seed N` | config or `0` | Non-negative integer seed. |
| `--lr FLOAT` | config/backend default | Positive learning rate; finite, `>0`, `<=1`. |
| `--quantization fp32\|int8\|int4` | `fp32` | Output artifact quantization. |
| `--threads N` | config or auto | `0` auto or `1..4096`. |
| `--checkpoint-dir DIR` | `.qwan/checkpoints/<run-id>` | Checkpoint directory. |
| `--checkpoint-every N` | backend default (positive) | Steps between checkpoints. |
| `--max-checkpoints N` | config or keep all | Rotate oldest checkpoints beyond N (never delete the newest). |
| `--resume PATH\|ID\|latest` | none | Resume from a checkpoint path, checkpoint ID, or latest in `--checkpoint-dir`. Missing → 4; incompatible → 8/7. |
| `--no-overwrite` | off | Fail if final out exists. |
| `--tui` | off | Full-screen training dashboard (loss curve, throughput, LR, checkpoint feed). |

- **Behavior:** creates run record `.qwan/runs/<run-id>.json` (status
  `running` → `completed|failed|cancelled`) and appends events to
  `.qwan/runs/<run-id>.jsonl`. Acquires the run lock and output lock. Ctrl-C
  once requests a graceful stop: backend checkpoints (if capable), run record
  becomes `cancelled`, exit 9, no final artifact rename. Ctrl-C twice sends
  termination and still leaves a consistent `cancelled`/`failed` record.
  Final artifact is written through the native compiler/writer path into a
  temp path and renamed on success only. Native checkpoints are never mutated
  in place.
- **`data`:** `{run_id, spec, dataset, out?, bytes?, status, epochs, steps,
  seed, quantization, final_metrics:{loss?, ...}, best_metrics?, checkpoints:
  [{id, path, step, created_at?}], resume_from?, elapsed_ms}`. `out`/`bytes`
  omitted on failure/cancel.
- **Streaming:** under `--json`, `train` always emits NDJSON: `start`
  (`run_id`, resolved config), zero or more `progress` (`step`, `epoch`,
  `loss`, `lr`, `tokens_per_s`, `elapsed_ms`), `checkpoint`, `log`
  (`level`,`message`), and exactly one terminal `result` or `error` envelope
  (same `schema_version`/`ok`/`error` structure as non-stream JSON). Empty
  stdout is never a valid completed train invocation. With `--tui` the same
  events update widgets; raw logs go to the logs pane, not stdout.
- **Exit:** 0; 1 training failure/backend error; 2 bad values/flags; 3 config
  or missing dataset setting; 4 dataset/spec/resume missing; 5 run ID/lock/
  output exists conflict; 6 permission; 7 backend missing/unsupported; 8
  checkpoint/model integrity; 9 cancelled; 12 `--tui` unavailable.

---

## 8. Run commands

### 8.1 `qwan run [MODEL]`

One-shot inference against a resolved model artifact (or the project's default
model/current trained output).

- **Arguments:** `MODEL` optional target; default: project config
  `run.model`, else most recent successfully compiled artifact in project
  registry, else if exactly one `.qbin` exists in `compiled/` use it; none →
  exit 4 with hint `qwan compile`.
- **Flags:**

| Flag | Default | Meaning |
|---|---|---|
| `-p, --prompt TEXT` | none | Prompt text. |
| `--prompt-file PATH` | none | Read prompt from UTF-8 file; `-` reads stdin until EOF. Conflicts with `--prompt`. |
| `--system TEXT` | config or none | System instruction. |
| `--max-tokens N` | config or 256 | `1..131072`. |
| `--temperature F` | config or `0.8` | `0.0..2.0`; `0.0` is greedy. |
| `--top-p F` | config or `0.95` | `(0.0, 1.0]`. |
| `--seed N` | config or none (backend default) | Non-negative integer. |
| `--stream / --no-stream` | stream if stdout TTY and human mode | Mutually exclusive if both given (exit 2); stream generated tokens as they arrive. Context length is governed by the model/backend; no max-context flag exists in v1. |
| `--threads N` | config or auto | `0` auto or `1..4096`. |
| `--tui` | off | Open the run/playground screen (prompt may be prefilled from `--prompt`). Missing prompt with `--tui` opens an empty composer. |

- **Prompt requirement:** without `--prompt`/`--prompt-file`, `--tui` opens
  the playground; otherwise exit 2 (`E_PROMPT_REQUIRED`). `--prompt ""` is a
  valid explicit empty prompt only if backend accepts it; otherwise backend
  error 1.
- **Output:** human stream writes generated text to stdout as it arrives, then
  a newline; a final compact stats line and warnings go to stderr (never mixed
  into piped response text). Human non-stream prints response text + a summary
  block on stdout. Plain mode prints exactly the response text to stdout and
  one stderr stats line unless `--quiet`; plain mode never rewrites lines with
  cursor controls and may write chunks in order without partial-line
  redisplay. JSON non-stream emits one envelope. `--json --stream` emits
  NDJSON events: `start` (`model`, `seed`, resolved params), `token` (`text`,
  `index`), and one terminal `result` envelope with full `text`,
  `finish_reason`, and usage, or a terminal `error` envelope. `--no-stream`
  produces one envelope containing the full text.
- **`data`:** `{model, path?, text, finish_reason, usage:{prompt_tokens?,
  completion_tokens?, total_tokens?}, seed?, temperature, top_p, max_tokens,
  elapsed_ms}`. `usage` subfields omitted if backend doesn't report them.
- **Exit:** 0; 1 generation failure (context too long, backend error); 2 bad
  flags/no prompt; 3 config; 4 model not found; 6 permission; 7 runtime
  backend missing/unsupported; 8 corrupt/incompatible model; 9 cancel; 12
  `--tui` unavailable.

### 8.2 `qwan chat [MODEL]`

Multi-turn local chat over a resolved model.

- **Arguments:** `MODEL` optional (same default as `run`; `--resume` may carry
  the model if omitted).
- **Flags:** generation flags from `run` (`--system`, `--max-tokens`,
  `--temperature`, `--top-p`, `--seed`, `--threads`), plus:

| Flag | Default | Meaning |
|---|---|---|
| `--session ID` | generated `chat-<compact-utc>-<4 hex>` | Session id `[a-z0-9][a-z0-9_-]{2,63}` stored at `.qwan/sessions/<id>.jsonl`. |
| `--resume ID\|latest` | none | Continue an existing session; conflicts with `--new-session` (exit 2); missing → 4. If `MODEL` is omitted, use the model recorded in the session. If both `MODEL` and a resumed session are given and the models differ, exit 5 (`E_SESSION_MODEL_MISMATCH`) with a hint to omit the model or start `--new-session`; never mix models silently. |
| `--new-session` | off | Explicitly start fresh even if config `chat.resume = "latest"`. |
| `--save-transcript PATH` | none | Write a readable Markdown/plain transcript after session ends (atomic); prompt/response text only, no ANSI. |
| `--tui / --no-tui` | TUI on TTY if available; line mode otherwise | Force full-screen chat/line REPL. |
| `--stream / --no-stream` | stream on | Stream assistant tokens. |

- **Modes:**
  - **TUI (default on TTY when available):** full-screen chat screen;
    transcript scroll, streaming assistant bubble, composer, session/model
    header, slash-command palette, token/usage status. `Ctrl-C` cancels the
    active generation and keeps the screen open; at idle, `Esc`, `Ctrl-D`,
    `Ctrl-Q`, or `/quit` exits 0 (with running-job confirmation semantics from
    `cli-keybinds.md`).
  - **Line REPL (`--no-tui`, `--plain`, `--json`, or fallback):** prompt
    `you> ` is written to stderr so stdout stays clean; assistant text goes to
    stdout. Supports `/help`, `/clear`, `/system TEXT`, `/theme NAME`,
    `/model TARGET`, `/save PATH`, `/quit`, `/exit`. Ctrl-D/EOF exits 0.
  - **Piped stdin:** each non-empty line is a user turn; assistant responses
    go to stdout; no prompts. With `--json`, stdin lines are user turns and
    stdout is NDJSON.
- **Slash commands** in TUI and line mode share the same handlers. An unknown
  slash command prints a usage error in interactive modes without exiting; in
  `--json` mode a malformed slash command is a terminal `E_USAGE` error
  (exit 2).
- **Sessions:** append-only JSONL with one `session` header (`schema_version`,
  id, model, created_at, system, params) and `turn` records (`role`, `text`,
  `finish_reason?`, `usage?`, `created_at`). Writes are append+flush per turn;
  a corrupted trailing partial line is truncated on resume with a warning.
- **JSON contract:** `--json` always emits NDJSON on stdout with `start`,
  per user turn `turn`, zero or more `token` events when streaming is enabled,
  `turn_result` for each assistant turn, and a final `result` envelope on
  exit. `--no-stream` emits no `token` events. `--json` with `--tui` is a flag
  conflict (exit 2).
- **Exit:** 0 normal exit/EOF; 1 unrecoverable generation/backend error; 2 bad
  flags or malformed slash command in JSON mode; 3 config; 4 model/session
  missing; 5 model/session mismatch; 6 permission; 7 backend; 8 corrupt
  session/model; 9 cancelled invocation in non-interactive/piped/JSON mode or
  when cancelled before the first turn. In interactive line/TUI mode a
  cancelled turn does not exit the session; the final exit remains 0 unless a
  fatal error occurs. 12 explicit TUI unavailable.

---

## 9. Inspect and diagnostic commands

### 9.1 `qwan inspect [TARGET]`

Read-only deep inspection of a qbin v2 artifact. Spec files are validated by
`compile --check`, not by `inspect`.

- **Arguments:** `TARGET` optional; default current project artifact.
- **Flags:**

| Flag | Default | Meaning |
|---|---|---|
| `--area AREA` | `overview` | `overview`, `meta`, `sections`, `tensors`, `graph`, `tokenizer`, `index`, `patterns`, `strings`. Unknown value → 2. |
| `--section ID\|NAME` | none | Narrow to a section by numeric id or exact name (case-insensitive unique). Valid only with `--area overview` or `--area sections`; otherwise exit 2. Sets output focus to that section. |
| `--tensor NAME` | none | Select a tensor summary by exact name; implies `--area tensors`; with `--tui` focuses the tensor. |
| `--node ID` | none | Select graph node by id; implies `--area graph`. Conflicts with `--tensor`/`--section`. |
| `--offset N` | 0 | Non-negative row offset for table areas. |
| `--limit N` | config or 100 (max 10000) | Row limit; 0 means all rows (`--tui` virtualizes pages). |
| `--tui` | off | Full-screen inspect explorer on TARGET, initial area from `--area`. |

- **Behavior:** all parsing/validation is delegated to the inspector/native
  backend; if it reports a corrupt or unsupported bank → exit 8. No raw tensor
  dumps in stdout; tensor payload values are available only in the TUI
  inspector (paged, capped preview) or via future explicit flags. `--json`
  summary includes `{target, path, format:"qbin-v2", version?, bytes,
  area, summary, items?, page?:{offset,limit,total}, selected?:{...}}`;
  area-specific item shapes are defined in `cli-layout.md` reusable models.
  Overview works even when backend lacks richer area capabilities; requesting
  an unsupported area returns exit 7 (`E_BACKEND_UNSUPPORTED`), not fabricated
  data.
- **Exit:** 0; 2 flags/unknown area; 4 target; 6 permission; 7 inspector
  backend missing/unsupported; 8 corrupt/incompatible format; 12 TUI
  unavailable.

### 9.2 `qwan doctor`

Health check of the environment, project, toolchain, terminal, and plugins.

- **Flags:**

| Flag | Default | Meaning |
|---|---|---|
| `--fix` | off | Apply only safe automatic fixes: create missing QWAN state/cache dirs, remove stale temp files older than 24h and locks whose PID is dead. Never edits config, specs, models, artifacts, or plugins. Reports each fix. |
| `--watch` | off | Re-check every `--interval` seconds. TTY + Textual/Rich → dashboard TUI; otherwise line snapshots (NDJSON snapshots in `--json`). |
| `--interval SECONDS` | 2.0 | `0.5..60.0`; only valid with `--watch` (otherwise 2). |
| `--strict` | off | Warnings count as failure: exit 1 if any check is `warn` or `fail`. |
| `--check ID` | all | Repeatable filter to specific check id(s) or prefixes (`toolchain`, `config`, `terminal`); unknown id → 2. Dependencies needed by selected checks still run. |
| `--tui` | off | One-shot dashboard view (no auto-refresh; `r` refreshes). Cannot combine with `--json`/`--plain`. |

- **Checks (stable ids):** `config.load`, `config.values`, `paths.home`,
  `paths.write`, `paths.project`, `python.version`, `deps.textual`,
  `deps.rich`, `terminal.tty`, `terminal.color`, `terminal.unicode`,
  `toolchain.compiler`, `toolchain.runtime`, `toolchain.studio`,
  `toolchain.version`, `artifact.current`, `backend.capabilities`,
  `locks.stale`, `serve.port` (only if configured/requested), `plugins.load`,
  `plugins.trust`. Each result: `{id, group, status:"ok"|"warn"|"fail"|"skip",
  summary, detail?, hint?, fixable, fixed?:bool}`.
- **Output:** data `{checked_at, summary:{ok,warn,fail,skip}, checks:[...],
  fixes?:[...], filtered_by?:[...]}`. Human groups checks with status glyphs,
  prints failing details + hints, then a summary line. Warnings allow exit 0
  unless `--strict`.
- **Exit:** 0 healthy or warnings with `--strict` off; 1 any `fail`, or any
  `warn` with `--strict`; 2 usage; 3 config load failure; 6 only when a
  permission failure prevents output/log writes, otherwise a permission-based
  failed check yields exit 1; 12 explicit `--tui` unavailable.

---

## 10. Toolchain lifecycle commands

All three operate only on the **QWAN-managed toolchain** under the platform
data directory; they never modify the Python package installation or project
files. Source bundles are local (offline-first).

Bundle layout accepted by `--from DIR`: either a directory containing
`qwan-compile` and/or `qwan-run` at its root or under `bin/`, optional
`studio/` static assets, optional `lib/`, and an optional `SHA256SUMS` file
(one `hex  relative/path` per line). A directory without a version manifest is
labeled with a content digest `sha256-<first 12 hex>`; executable version is
probed only when executing `install` (never on `version` hot path).

### 10.1 `qwan install`

| Flag | Default | Meaning |
|---|---|---|
| `--from PATH` | config `toolchain.source`, else error 3 (`E_NO_TOOLCHAIN_SOURCE`) | Local directory or `.tar.gz` containing a QWAN toolchain bundle. Missing → 4. |
| `--component NAME` | `all` | `all`, `compiler`, `runtime`, `studio`, `library`; repeatable. |
| `--id LABEL` | manifest version or content digest | Install identifier `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`. |
| `--force` | off | Replace an existing install with the same id (verify first). |
| `--dry-run` | off | Verify, print plan, write nothing. |
| `--verify-only` | off | Verify `--from` and installed toolchain; no copy. |

- Copies verified files into `<data>/qwan/toolchain/<id>/`, writes a
  `manifest.json` (component, file hashes, source label, installed_at,
  qwan_cli_version), then atomically updates `<data>/qwan/toolchain/current`
  pointer last. Never partially promotes: failure leaves previous `current`.
  When `SHA256SUMS` is present, every listed file is verified and all payload
  files must be listed; unlisted files are rejected with an integrity
  diagnostic and not copied. Archive extraction rejects absolute paths, `..`,
  symlinks, and devices → exit 8.
- **`data`:** `{id, components, source, target, files:[{path,bytes,sha256}],
  digest, previous_current, current, dry_run, verified:true}`.
- **Exit:** 0; 2 bad flags; 3 no source configured; 4 source missing; 5 id
  exists without `--force`; 6 permission; 7 missing expected component
  executable/incompatible; 8 checksum/manifest/archive integrity fail; 14
  unsupported platform.

### 10.2 `qwan update`

| Flag | Default | Meaning |
|---|---|---|
| `--from PATH` | config `toolchain.source`, else exit 3 with hint | Local bundle to compare/install from. |
| `--check` | off | Report current vs available; never write. Always exit 0 when comparison succeeds (even if update available). |
| `--component NAME` | `all` | As `install`. |
| `--rollback` | off | Atomically point `current` at the previous successful install recorded in state; no `--from` needed. Fails 4 if no previous. |
| `--allow-downgrade` | off | Permit installing an older version than current (compare semver from `<data>` when available; otherwise digest equality only). |
| `--force` | off | Reinstall identical version/digest. |

- Default update installs from `--from` if its version/digest differs and is
  not older (without `--allow-downgrade`), using the same verification and
  atomic promotion as `install`; `current` moves only after success. Running
  `serve`/TUI processes are not restarted automatically; output `restart_hint`.
- **`data`:** `{current, available, update_available:bool, downgrade:bool,
  action:"none"|"installed"|"rolled_back", id?, previous_current, restart_hint?}`.
- **Exit:** 0 up-to-date/check success/updated; 3 no source; 4 source or
  previous missing; 5 version is older and no `--allow-downgrade`; 6
  permission; 7/8 install verification or backend failures inherited from
  `install`.

### 10.3 `qwan uninstall`

| Flag | Default | Meaning |
|---|---|---|
| `--component NAME` | all managed components when no `--all-toolchain`/`--purge` given | Remove selected component files from the current managed install (or whole install dirs when all components of an id removed). |
| `--all-toolchain` | off | Remove every managed toolchain id and `current`. |
| `--purge` | off | Also remove QWAN user config, data, state, cache, logs for this platform (including toolchain and trust state). Never removes the current project, project files, or the Python package. |
| `--dry-run` | off | Print removal plan without deleting. |

- **Confirmation:** destructive; if stdin is not a TTY or `--no-input`/`--json`
  is set, `--yes` is required → else exit 2 (`E_CONFIRMATION_REQUIRED`). On a
  TTY the prompt shows what is removed, defaults to No, and lists the project
  path as preserved.
- **Safety:** refuses to remove paths outside the resolved QWAN home unless
  they are managed symlinks recorded in state; symlinked directories are
  unlinked, not followed. Removes `current` first, then component files, then
  empty dirs. Always prints a hint for removing the Python package via the
  user's installer (does not execute pip).
- **`data`:** `{removed:[{path,kind,bytes?}], components, purged_scopes:[...],
  kept:["python-package","project-files"], dry_run, package_hint}`.
- **Exit:** 0; 2 confirmation/usage; 4 nothing installed; 6 permission; 5 a
  file is in use/locked on Windows (report path).

---

## 11. Serving, benchmark, and utilities

### 11.1 `qwan serve`

Local HTTP bridge + studio asset server for browser studio and local tools.

- **Flags:**

| Flag | Default | Meaning |
|---|---|---|
| `--host ADDR` | `127.0.0.1` | Bind address. Non-loopback (`127.0.0.0/8`, `::1`, `localhost`) requires auth and `--allow-remote`; otherwise exit 2 (`E_REMOTE_BIND_REFUSED`). |
| `-p, --port N` | `8787` | `0..65535`; `0` chooses an ephemeral port and reports it. |
| `--mode bridge\|studio\|both` | `both` | `bridge`: `/api/*` only; `studio`: static site only; `both`: both. |
| `--assets DIR` | managed studio assets, else repo `studio/` if present | Static studio directory; missing when mode needs studio → 4. |
| `--token TOKEN` / `--token-file PATH` | none | Bearer token required for all `/api/*` requests (including `/api/health`) when configured. Required when `--host` is non-loopback; on loopback it is optional and auth is then disabled. Conflicts if both flags are given. |
| `--allow-remote` | off | Explicitly permit non-loopback bind; must accompany auth. |
| `--cors-origin ORIGIN` | same-origin only | Repeatable exact origin allowlist for browser studio served separately; wildcard `*` rejected 2. |
| `--max-workers N` | `min(4, cpu_count)` | `1..64`. |
| `--max-body-bytes N` | `4194304` (4 MiB) | Request body cap (1 KiB..64 MiB). |
| `--open` | off | Open the studio URL in the default browser after bind; with `--json` this still launches the browser (when mode serves studio) and records `opened` in the start event; no extra stdout is printed. |
| `--check` | off | Validate config/assets/auth/bind syntax, then exit 0 without listening. |

- **Endpoints:** `GET /api/health` → `{ok, qwan_version, protocol_version:1,
  mode}`; `POST /api/compile` → A19 bridge protocol v1 NDJSON/SSE;
  `POST /api/run` → NDJSON token/result stream; `GET /api/inspect?target=...`
  → inspect overview; `GET /api/jobs`, `POST /api/jobs/<id>/cancel`;
  `POST /api/run` accepts only registered/project paths when loopback, and
  with auth remote may only use project root paths configured at startup (no
  arbitrary filesystem paths). Static routes serve only `--assets` with path
  traversal rejection. No outbound network. Logs to stderr; no per-request
  logging unless `-v`.
- **Startup output:** human prints URL, mode, auth required yes/no (the token
  is never printed and is never auto-generated; remote bind without a token is
  exit 2); JSON emits one start envelope (`schema_version`, `ok`,
  `command:"serve"`, `data:{url, host, port, mode, auth_required,
  opened, protocol_version}`) then NDJSON lifecycle events (`log`, `request`
  when verbose, final `result` on clean shutdown). Ctrl-C performs graceful
  shutdown: stop accepting, cancel/await active requests up to 5 s, and return
  exit 0 (server performed its job); cancellation of in-flight jobs records
  cancelled jobs. Forced termination follows 128+N.
- **Exit:** 0 normal shutdown or `--check` success; 2 usage/remote without
  auth; 4 assets missing; 6 privileged port permission; 7 bridge backend
  unavailable; 10 bind/transport error (port in use, address unavailable).

### 11.2 `qwan bench`

Deterministic-in-shape benchmark harness; timings are measurements, never
estimates.

- **Flags:**

| Flag | Default | Meaning |
|---|---|---|
| `--suite runtime\|compile\|retrieval\|all` | `runtime` | Benchmark suite; repeatable. |
| `--iterations N` | 20 | Measured iterations per case `1..10000`. |
| `--warmup N` | 3 | Warmup iterations excluded from stats `0..1000`. |
| `--threads N` | config or `0` | `0` auto or `1..4096`. |
| `--seed N` | `0` | Non-negative seed for deterministic benchmark inputs. |
| `--max-tokens N` | 32 | Output token cap for runtime generation cases. |
| `--spec PATH` | project spec | Spec for `compile` suite. |
| `--timeout SECONDS` | 300 | Per-case timeout (`>0..3600`); timeout marks case failed. |
| `--save` | off | Persist result JSON under `.qwan/bench/<id>.json` and register a `bench` run. |
| `--baseline PATH` | none | Compare against a saved JSON result; prints/returns deltas. Missing/invalid → 4/8. |

- **Arguments:** `MODEL` optional (required for runtime/retrieval; default
  project model).
- **Behavior:** runs warmup then measured iterations via backend bench
  capability, collecting per-case `n`, `min`, `mean`, `p50`, `p95`, `p99`,
  `max`, `unit` (`ms`, `tokens/s`, `bytes/s`), `ops`, and environment metadata
  (`cpu_count`, `threads`, `platform`, `qwan_version`, `backend_version?`,
  `seed`). Percentiles use the nearest-rank method on sorted samples and the
  output states that method. Human mode prints a final table + summary box on
  stdout and only a compact progress line on stderr (no alternate screen, no
  interim table rows in payload). JSON mode emits a single envelope; `bench`
  has no streaming flag. Timeout or failed case → exit 1 with all completed
  results and a diagnostic.
- **`data`:** `{suites, model?, spec?, iterations, warmup, seed, results:[{id,
  suite, status:"ok"|"failed", error?, stats?}], environment:{...},
  baseline?:{path, deltas:[...]}, saved_to?}`.
- **Exit:** 0 all cases ok; 1 one or more cases failed/timeout; 2 bad flags;
  4 model/spec/baseline missing; 6 permission (`--save`); 7 backend/bench
  unsupported; 8 corrupt model/baseline.

### 11.3 `qwan config`

Subcommands manage layered configuration (see `cli-precedence.md` for file
locations, merge rules, and sources).

```text
qwan config list [--scope effective|user|project|system] [--json|--plain]
qwan config get KEY
qwan config set KEY VALUE [--scope user|project|system] [--profile NAME]
qwan config unset KEY [--scope user|project|system] [--profile NAME]
qwan config explain KEY
qwan config validate [FILE]
qwan config path [--scope user|project|system]
qwan config edit [--scope user|project|system]
qwan config profile use NAME [--scope user|project]
qwan config profile list
```

- **Keys:** dot paths into the schema (`output.mode`, `compile.threads`,
  `backend.compiler.path`); each segment is `[a-z0-9_]+`. Any unknown key in
  `set`, `unset`, `get`, or `explain` is exit 3 (`E_CONFIG_KEY`), because
  accepting it would create or address invalid config. Values on `set` are
  parsed as a TOML literal when valid (bool/int/float/array/inline table/
  quoted string); otherwise the raw text is accepted as a string only for
  keys whose schema type is string (so `qwan config set output.color always`
  writes `"always"`). `--scope` defaults to `user` for `set/unset/edit/
  profile use`; `path` defaults to `user`; `list`, `get`, and `explain`
  default to effective resolution across all layers.
- **`list`:** prints effective merged config (redacted), or a single layer
  when `--scope user|project|system` is given without merging profiles; JSON
  data `{scope, values, sources?}`.
- **`get`:** prints the resolved raw value only (JSON: envelope
  `{key, value, source, scope}`). A key with no value in any layer and no
  default → exit 4 (`E_CONFIG_KEY_MISSING`). `explain` always shows defaults
  and unset state; its JSON data is `{key, value, source:{type:"flag"|"env"|
  "project-local"|"project"|"user"|"system"|"default", path?, env_name?,
  profile?}, candidates:[{source, value, present, effective}]}`.
- **`set`/`unset`:** the target layer file must be valid before editing; a
  target layer that does not exist yet is created (parent directories made
  only inside QWAN/platform paths or an initialized project). `--scope
  project` without an initialized project → 3 (`E_NO_PROJECT`). Writes are
  atomic: new files use mode 0600 on POSIX (user-only ACL on Windows);
  existing files preserve their mode. `config set/unset --profile NAME`
  writes `[profiles.<name>.<section>]`; without `--profile`, it edits the base
  section even when an ambient profile is active. An active profile from
  `defaults.profile` or `QWAN_PROFILE` never redirects writes. The global
  `--profile` on `config set/unset` is the write target, not only a read
  selector. Profiles are validated like base sections.
- **`validate [FILE]`:** validates the given file, or the merged stack when
  omitted; emits key-path diagnostics; exit 0 or 3; JSON data `{valid, file?,
  diagnostics}`.
- **`edit`:** requires an interactive TTY and not `--no-input` (otherwise
  exit 2). Selects `$VISUAL`, else `$EDITOR`, else a platform default editor
  command; splits the editor command using POSIX `shlex`/Windows command-line
  rules into an argument array (no shell). The editor writes the file
  directly; after it exits nonzero → exit 1. On success the file is
  re-validated and diagnostics are reported; invalid config → exit 3.
- **`profile use NAME`:** sets `defaults.profile` in the target layer (default
  user) after verifying the profile exists in the merged layers or target
  layer (missing → 4). **`profile list`:** lists profiles with their origin
  layer.
- **Exit:** 0; 1 editor exited nonzero; 2 usage; 3 invalid/unknown key,
  invalid config, or no project; 4 missing key/profile/file; 6 permission.

### 11.4 `qwan ls`

List registered artifacts/runs/sessions/cache entries.

- **Flags:** `--kind model|run|bench|session|checkpoint|cache|all` (repeatable;
  default `model`); `--scope project|global|all` (default `project`); `--sort
  name|modified|size|kind` (default `name`); `--reverse`; `--limit N` (default
  0 = all); `--no-header` (plain only); `--json`.
- **Ordering:** default ascending natural sort on `(kind, name, id)`; `--sort
  modified` uses timestamp then name/id; stable and deterministic.
- **Output:** human table columns `KIND NAME ID SIZE UPDATED STATUS PATH` with
  responsive column dropping; plain TSV `kind\tname\tid\tsize_bytes\tupdated
  \tstatus\tpath`; JSON `data.items:[{kind,name,id,size_bytes?,updated_at?,
  status,path?,scope,source}]` plus `count`. Empty is success with a hint on
  stderr (`no artifacts yet; run qwan compile`). UPDATED omitted/`-` when
  unknown; machine JSON omits unknown optional fields.
- **Exit:** 0 (including empty); 2 bad flags; 3 invalid project config; 6
  registry unreadable due to permission.

### 11.5 `qwan info [TARGET]`

Fast summary without full validation.

- **Flags:** `--verify` (ask inspector to verify checksums/sections; can turn a
  summary into exit 8); `--json`; no `--tui` (use `inspect --tui`).
- **Behavior:** with `TARGET`: resolved artifact summary from registry + file
  stat; if qbin and inspector backend available, include lightweight
  header/model metadata without full scan; otherwise show registry/stat only
  with `verified:false`. With no `TARGET`: initialized project summary
  (`root`, `config_path`, `name`, `spec`, `default_out`, current artifact,
  active profile, backend availability); uninitialized → environment summary
  (`qwan_version`, Python, OS, terminal tier, Textual/Rich availability).
- **`data`:** `{target?:{…}, project?:{…}, environment:{…}, verified:bool}`;
  fields optional by mode, never fabricated.
- **Exit:** 0; 3 malformed config; 4 explicit target missing/file gone; 7 only
  when `--verify` requested and backend unavailable; 8 `--verify` failed.

### 11.6 `qwan rm [TARGETS...]`

Remove registered artifacts/runs/sessions/checkpoints/cache entries.

- **Flags:** `--kind model|run|bench|session|checkpoint|cache|plugin-data`
  (used to disambiguate when a bare ID matches multiple kinds; default
  `model`); `--path FILE` deletes an explicit `.qbin`/`.qwanpack` file; it
  conflicts with positional `TARGETS` and `--all`. The file must resolve
  inside the project root or QWAN data root, be a regular file, and be
  registered or explicitly confirmed; `--all` with `--kind` removes every
  entry of that kind in project scope; `--older-than DURATION` (`30m`, `12h`,
  `7d`) filters by recorded age; `--dry-run`; `-y, --yes`.
- **Confirmation:** unless `--dry-run` or `--yes`, TTY prompt lists exact
  paths and bytes; non-interactive/no-input/`--json` without `--yes` → exit 2
  (`E_CONFIRMATION_REQUIRED`).
- **Safety:** refuses active lock holders (exit 5) and symlinked targets;
  deletes only registered paths or validated explicit file; never follows
  directories outside `.qwan/runs`, `.qwan/sessions`, `.qwan/checkpoints`,
  `.qwan/bench`, caches, or the model file itself. Project source specs and
  datasets are never removed by `rm`. Removes registry entry after file
  deletion; if registry write fails, reports partial with removed file. Batch
  result: all removed → 0; some missing/failed → 11 with per-item results;
  none removed due to missing → 4; any lock/permission without any removal →
  5/6.
- **`data`:** `{dry_run, removed:[{target,kind,path,bytes}], skipped:[{target,
  reason}], failed:[{target,error:{code,message}}], bytes_freed}`.
- **Exit:** 0, 2, 4, 5, 6, 11.

### 11.7 `qwan pack [PATH]`

Create a deterministic portable `.qwanpack` archive of a project or model
bundle.

- **Arguments:** `PATH` optional project root or artifact path; default
  project root.
- **Flags:** `-o, --out FILE` default `<name>.qwanpack` in the current working
  directory; `--include model,source,config,dataset` repeatable, default
  `model,source,config`; `--include-all` adds dataset; `--exclude GLOB`
  repeatable; `--force`; `--json`.
- **Archive format:** gzip-compressed POSIX tar (`.qwanpack`), containing
  `qwanpack.json` manifest at root plus regular files only (no symlinks,
  devices, sockets, hardlinks). Manifest schema `qwanpack/1`:
  `{schema, name, created_by:{qwan_cli}, files:[{path,size,sha256,mode}],
  includes:[...], entrypoint?:{spec?, model?}, source:{kind,root?}}`.
  Deterministic bytes: entries sorted by UTF-8 path, mtime = 0, uid/gid = 0,
  uname/gname = "", normalized modes (0644 files, 0755 executables), gzip
  header mtime = 0 and OS byte fixed, manifest serialized with sorted keys
  and no timestamps. Same inputs → identical archive digest.
- **Safety/privacy:** excludes `.qwan/`, `.git/`, caches/logs, and secret-like
  files by default (`*.env`, token files `serve-token*` are omitted with a
  diagnostic); user exclusions apply before manifest build. A selected file
  that is unreadable → exit 6; a symlink or path escaping the root → exit 8.
  Output is written to a temp file and renamed; `--force` allows replacing
  only a regular `.qwanpack` file.
- **`data`:** `{out, bytes, sha256, archive_manifest:{schema,name,files_count,
  includes, entrypoint?}, excluded_count}`.
- **Exit:** 0; 2 flags; 3 no project/config; 4 PATH/model missing; 5 out
  exists without `--force`; 6 permission; 8 integrity/path-safety violation.

### 11.8 `qwan unpack ARCHIVE [DIR]` / `--into DIR`

Verify and extract a `.qwanpack`.

- **Arguments:** `ARCHIVE` required; `DIR` optional target directory (default
  basename without `.qwanpack` in cwd; may also use `--into DIR`; both given
  with same path allowed, different → 2).
- **Flags:** `--list` (print manifest contents only, no extraction),
  `--verify-only` (verify all hashes without writing), `--only GLOB`
  (repeatable, extract matching files only; manifest verified for all),
  `--force` (allow existing non-empty target: overwrite only files listed in
  manifest, never delete extras), `--no-register` (do not register extracted
  model/spec in current project registry if target is a project), `--json`.
- **Behavior:** reads archive into a temp staging dir inside target parent
  (same filesystem), rejects absolute/`..`/NUL/backslash-escaped paths, links,
  special files, duplicate names, case-collision on case-insensitive
  filesystems, and declared sizes > limits (per-file 8 GiB, total 32 GiB,
  100k files). Verifies every file sha256 + size against `qwanpack.json`
  before promoting any file. Rejects unsupported manifest schema (exit 8).
  Target directory must not exist or be empty unless `--force`; extraction
  builds staging then renames for new target; for `--force` existing target,
  writes each verified file atomically (temp+rename) and never deletes
  unrelated files. `qwanpack.json` is never extracted into the target; the
  manifest is returned in command output.
- **`data`:** `{archive, manifest, target?, files:[{path,bytes,sha256,
  extracted}], verified:true, entrypoint?, registered?:bool}`.
- **Exit:** 0; 2 flags; 4 archive missing; 5 target exists/non-empty without
  `--force`; 6 permission; 8 corrupt/checksum/path violation/unsupported
  schema.

---

## 12. Studio, extensions, and meta commands

### 12.1 `qwan studio [TARGET]`

Launch the full-screen Textual studio.

- **Flags:** `--route home|compiler|train|inspect|run|chat|plugins` (default
  `home`); `--model TARGET`; `--spec PATH`; `--no-restore` (ignore persisted
  layout/route from last session); `--tui` implicit; `--plain`/`--no-tui`
  prints a non-interactive project/environment summary (same data as
  `info`) with hints and exits 0. `--json` conflicts with studio (exit 2).
- **Behavior:** requires stdin+stdout TTY; missing Textual/Rich → if
  `--no-tui`/`--plain` summary else exit 12; non-TTY without those → exit 12.
  Loads project context, trusted plugins, themes; enters alternate screen;
  restores terminal on normal exit, exception, SIGINT (Textual), and
  `SIGTERM` (best-effort). `TARGET` populates active model; `--route` selects
  initial screen. No auto-compile/train on open; no network. Persists only
  non-sensitive UI state under platform state dir (`studio.json`: route, focus
  pane sizes, theme override, last target id) unless `--no-restore`.
- **Exit:** 0 normal quit; 3 config load failure (shown in-app error screen
  before exit; non-interactive mode exits 3); 4 explicit `--model`/`--spec`
  missing; 6 permission; 12 no TTY/TUI stack; 14 unsupported terminal if ANSI
  unavailable and `--plain` not given.

### 12.2 `qwan plugins`

Manage local plugins (full architecture in `cli-plugins.md`).

```text
qwan plugins list
qwan plugins info ID
qwan plugins validate PATH
qwan plugins scaffold NAME [--dir DIR]
qwan plugins install PATH [--scope user|project] [--force]
qwan plugins uninstall ID [--scope user|project] [-y|--yes]
qwan plugins enable ID [-y|--yes]
qwan plugins disable ID
qwan plugins doctor [ID]
```

- **Flags:** `--json`, `--plain`; `--dir DIR` on scaffold (default
  `<project>/plugins/<name>` when initialized, else `./plugins/<name>`);
  `--scope user|project` on install/uninstall (default `user`); `-y/--yes`
  for non-interactive confirmation; `--force` on install/scaffold; `--status
  STATUS` repeatable filter on list. Full manifest schema, trust-store format,
  permission gating, and behavior are in `cli-plugins.md`.
- **Behavior:** no network registry and no code execution during
  install/enable/validate. `validate` performs static validation only
  (manifest schema, fields, entry file exists/UTF-8/`ast.parse` syntax check,
  permission/contribution consistency, compatibility, size/path safety,
  digest); it never imports the plugin. `doctor` runs guarded registration in
  an isolated child process (`python -m qwan_cli.plugins.doctor_child ...`)
  with rollback and captured output, reporting per-plugin results. `install`
  copies a local directory or `.tar.gz` into the chosen plugin directory after
  static validation, never overwrites without `--force` (which removes any
  existing trust record), and rejects symlinks/`..`. `enable` requires a valid
  manifest and user confirmation showing version, digest, and permissions;
  it records the exact digest/permissions with `enabled=true` in the user
  trust store (atomic, 0600); non-interactive use requires `--yes`. A changed
  digest/version/permission set makes the plugin `changed` and blocks loading
  with `E_PLUGIN_UNTRUSTED` until re-enabled. `disable` sets `enabled=false`
  in the trust store without deleting files. `uninstall` removes files and
  the trust record; it requires `--yes` non-interactively. Core ids and
  built-in plugin ids cannot be installed/uninstalled/disabled (exit 2).
- **Exit:** 0; 1 `plugins doctor` when any selected plugin fails; 2
  usage/confirmation; 3 `--scope project` without an initialized project; 4
  unknown id or missing path; 5 existing target without `--force`, locked
  file, or built-in id conflict; 6 permission; 8 invalid manifest/archive/
  schema/trust store; invalid `validate` → 8; changed/untrusted/disabled
  explicit plugin invocation → 8.

### 12.3 `qwan help [COMMAND]`

- **Flags:** `--all` (append flags/exit codes/aliases quick reference),
  `--json`. Unknown COMMAND → exit 2.
- **Output:** prose sections (usage, description, arguments, flags, examples,
  exit codes, see-also) from the same `CommandSpec` metadata used by parsing
  and completions; no drift between help and parser. Plain help is
  Markdown-like ASCII wrapped at 80 columns unless `--width` is given (never
  beyond 100 columns); JSON data `{command?, summary, usage, arguments, flags,
  aliases, examples, exit_codes, subcommands?, related}`.
- **Exit:** 0; 2 unknown command.

### 12.4 `qwan completions SHELL`

- **Arguments:** `SHELL` ∈ `bash`, `zsh`, `fish`, `powershell`.
- **Flags:** `--install` (write to QWAN-managed completions dir under data
  home: `completions/<shell>/...`, print the installed path to stdout and a
  sourcing hint to stderr), `--json` (returns `{shell, installed, path,
  script}`; may be combined with `--install` and still includes the script).
  Without `--install`, the completion script is the only stdout content, with
  no banners.
- **Behavior:** scripts are generated from registry metadata without loading
  plugin code. Enabled trusted plugins whose manifest digest still matches
  contribute their declared command names/aliases from manifests (untrusted,
  disabled, changed, or invalid plugins are omitted); aliases and global flags
  are included. Fish uses `complete`; bash uses `complete -F`; zsh uses
  `compdef`; PowerShell uses `Register-ArgumentCompleter`. Scripts must not
  execute commands or contact the network and must degrade gracefully in
  POSIX sh (the bash script requires bash). `--install` writes atomically and
  refuses to overwrite a non-QWAN file.
- **Exit:** 0; 2 bad shell/flags; 6 permission.

### 12.5 `qwan version`

- **Flags:** `--native` (probe native toolchain versions; slow path allowed),
  `--json`, `--plain`.
- **Behavior:** reports `qwan_cli`, `schema_version`, Python implementation and
  version, platform/OS release/machine, terminal tier + mode, Textual/Rich
  availability and versions (obtained via `importlib.metadata` without
  importing the UI libraries), and plugin API version. `--native` adds
  `native.{compiler,runtime,studio,source}` versions or `unavailable`/error
  per tool; missing tools do not fail the command (exit remains 0, availability
  fields false). No network.
- **`data`:** `{qwan_cli, schema_version, python:{version,implementation},
  os:{system,release,machine}, terminal:{tier,color,unicode,tty},
  ui:{textual,rich,available}, plugin_api, native?}`.
- **Exit:** 0.

---

## 13. Interactive TUI modes (summary)

| Entry | Screen(s) | Default | Exit / cancellation |
|---|---|---|---|
| `qwan` (TTY) | Studio home (`studio`) | auto | normal quit 0; config error shown then 3. |
| `qwan studio` | Home, Compiler, Train, Inspect, Run/Playground, Chat, Plugins manager | `--route home` | normal quit 0; fatal startup 12/3/4. |
| `qwan doctor --watch` | Doctor dashboard | TUI on TTY, line snapshots otherwise | `q`/Ctrl-C exits 0; a running watch does not retroactively change exit code due to failures shown in an intermediate/last snapshot (startup failure still exits its class). Use one-shot `qwan doctor` (without `--watch`) for CI gating. |
| `qwan train --tui` | Training dashboard | only with `--tui` | Ctrl-C once graceful cancel → exit 9; second force. |
| `qwan inspect --tui` | Inspect explorer | only with `--tui` | read-only; quit 0. |
| `qwan run --tui` | Run/playground screen | only with `--tui` | quit 0; cancel generation keeps screen open. |
| `qwan chat` | Chat screen | TUI on TTY when available | `/quit`, Esc at idle, Ctrl-D → 0; Ctrl-C cancels generation and stays. |
| `qwan help` / `?` | Help overlay in any TUI | in-app only | Esc closes, restores focus. |
| `qwan compile --tui` | Build monitor (modal-less screen) | only with `--tui` | cancel build → 9 if cancelled; success 0. |

Keybindings, focus, mouse, and palette behavior: `cli-keybinds.md`.
Screen visuals and mockups: `cli-theme.md`. Rendering fallbacks:
`cli-output.md` and `cli-stack.md`.
