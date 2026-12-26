# QWAN CLI — Output Contract

Status: **normative** for Run 2. Owner: A01. Applies to every built-in command
and to plugin commands. Command-specific payload fields are in
`cli-commands.md`; renderer selection and tiers are locked in `cli-stack.md`.

---

## 1. Three first-class modes

Every command produces one typed result (or event stream) that can be rendered
in exactly three modes:

| Mode | Selector | Audience | stdout | stderr |
|---|---|---|---|---|
| **human** | default on TTY | Person at a terminal | Styled report / table / stream | Progress, logs, prompts, diagnostics, errors |
| **plain** | `--plain`, `QWAN_PLAIN=1`, `output.mode="plain"` | Grep, CI logs, screen readers, fallback terminals | Stable unstyled text | Errors/diagnostics and minimal line-oriented progress (only if stderr is TTY and not `--quiet`) |
| **json** | `--json`, `QWAN_JSON=1`, `output.mode="json"` | Programs | One envelope, or documented NDJSON stream | Nothing except `--debug` tracebacks / fatal pre-dispatch failures |
| **NDJSON stream** | `--json` on streamable commands (`train`, `run --stream`, `chat`, some `--watch` modes) | Programs | `start`/progress/`token`/…/terminal result events | Same as JSON |

- `--json` and `--plain` are mutually exclusive (exit 2, `E_FLAG_CONFLICT`).
- `--json` implies `--no-input`; no prompt, spinner, cursor movement, or
  interactive TUI occurs.
- Mode selection is deterministic and identical for built-ins and plugins.
  Commands never inspect `isatty` themselves; they ask `ctx.output`.
- A non-TTY stdout in human mode automatically degrades to a linear,
  no-ANSI, no-box, no-spinner human layout (still human, not the plain
  contract). Scripts that parse output must use `--json` or `--plain`.
- `--plain` is not merely "human without color": its formatting algorithm is
  stable and documented below, independent of terminal width, theme, or tier.
- TUI is a separate surface: it consumes the same typed results/events and is
  never selected when `--json`/`--plain` is active.

Exception surfaces defined by their command: `qwan completions` prints the
completion script alone to stdout (no banner); `qwan run` prints generated text
alone to stdout in human/plain streaming; `qwan chat` line mode prints
assistant text to stdout and prompts/status to stderr.

---

## 2. Process streams

### 2.1 stdout

- Only the command's primary payload. Never logs, prompts, progress, warnings,
  or debug text.
- Human mode: headline/summary/tables/boxes as described in Sections 6–8.
- Plain mode: stable `key: value` and TSV blocks (Section 4.3), no ANSI, no
  `\r` cursor returns, no Unicode box-drawing characters; structural text is
  ASCII. User data values are emitted as UTF-8 unchanged in plain and JSON;
  `--ascii`/ASCII tier changes structural glyphs, icons, and expansion
  indicators only, never transcoding user content. Invalid Unicode code
  points are replaced with U+FFFD and may add a warning diagnostic.
- JSON mode: UTF-8, `ensure_ascii=false`, one trailing `\n`; no BOM. NDJSON
  events are one compact JSON object per line + `\n`.
- Encoding: stdout/stderr use `PYTHONIOENCODING` if set, else UTF-8 with
  `errors="replace"` for human mode and strict UTF-8 for JSON. If a JSON
  payload cannot be encoded (e.g., lone surrogate), replace invalid code
  points with U+FFFD and attach a warning diagnostic; never emit invalid JSON.
- Line endings: logical `\n`. Windows console text output may be translated
  by the runtime; JSON/NDJSON writes use binary/newline-controlled output so
  consumers always see `\n`.
- Broken pipe (`EPIPE`): the CLI closes resources, cancels any in-flight
  generation/read, and exits 0 without a traceback or stderr noise (standard
  Unix pipeline behavior). This applies even when cancellation cannot be
  completed cleanly because no error envelope can be delivered to the closed
  consumer.

### 2.2 stderr

- Progress bars/spinners, logs, prompts, interactive confirmations, human-mode
  diagnostics, human error boxes, and `--debug` tracebacks.
- Plain mode: diagnostics/errors are single-line plain text; progress is off
  by default when stderr is not a TTY, otherwise milestone lines only (never
  ANSI animation).
- JSON mode: silent on success. Diagnostics live in the envelope/stream. On
  `--debug`, a crash traceback may be written to stderr in addition to the JSON
  error (never in place of it).
- Fatal errors before dispatch (interpreter import failure, invalid
  `PYTHONIOENCODING` fatal port) may write a plain single line to stderr and
  exit 3/14.

### 2.3 Prompts and confirmation

- Only when stdin is a TTY and neither `--json`, `--plain`, `--no-input`, nor
  `--quiet` is set. Written to stderr as `? <question> [y/N] ` or a numbered
  selection list; flush before read.
- Default destructive answer is always No. EOF counts as No/abort.
- `--yes` skips confirmation prompts but does not provide required input
  values (`--no-input` semantics for missing input).
- In non-interactive invocations missing confirmation is exit 2
  (`E_CONFIRMATION_REQUIRED`), never an indefinite wait.

### 2.4 Buffering and flush

- Payload lines flush at newline; stream tokens/events flush per event or per
  coalesced batch (≤ 33 ms). Progress refreshes ≤ 10 Hz.
- stdout and stderr are independent: stdout may be block-buffered when piped;
  stderr is line-buffered/unbuffered for progress visibility.
- Results are written completely before exit; exit code is set only after
  streams are flushed. A failure to flush stdout is exit 1
  (`E_OUTPUT_FLUSH`), except EPIPE (exit 0).

---

## 3. JSON envelope

### 3.1 Single-result envelope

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

- `schema_version` is a string `"1.0"`; additive optional fields are allowed
  within 1.x, removals/renames require 2.0.
- `ok` is boolean; `status` ∈ `"ok" | "partial" | "error"`. `ok` is true only
  for `"ok"` (exit 0).
- `command` is the canonical command name (or `"<plugin-id>:<command>"` for a
  plugin command), never the alias or user spelling.
- `data`: object per command. On a failed command it is `null` unless partial
  results exist (then the command's schema defines fields, e.g. batch
  `removed`/`failed` arrays). On partial success (`status:"partial"`, exit 11)
  `data` is populated and `error` may carry an aggregate error.
- `diagnostics`: always an array (possibly empty). Each diagnostic:
  `{severity:"error"|"warning"|"info", code, message, source?, file?, line?,
  column?, end_line?, end_column?, hint?, detail?}` where line/column are
  1-based positive integers; `source` is `"cli"`, `"compiler"`, `"runtime"`,
  `"trainer"`, `"plugin:<id>"`, etc.; backend codes (e.g. `QMSxxxx`) are kept
  verbatim in `code`.
- `error`: `null` on `ok`; otherwise:
  `{code, message, detail?, hint?, exit_code, retryable?, causes?:[{code,
  message}], context?:{...}}`. `code` matches `^E_[A-Z0-9_]+$` for CLI errors.
  Plugin errors use `E_PLUGIN_HANDLER` or `E_PLUGIN_PERMISSION` with
  `context.plugin_id`; other backend details go in `diagnostics`. `exit_code`
  equals the process exit code. `message` is a single-line human sentence
  without a trailing period or ANSI. `detail` may be multi-line. `hint` is
  actionable and contains no secrets.
- `meta`: `qwan_version` (CLI version), `elapsed_ms` (non-negative integer,
  monotonic wall time from runtime context creation to result finalization),
  `mode:"json"`, `profile` (string or null), optional `timing` map when
  `--timing`, optional `stream` info in stream terminal events.
  No wall-clock timestamps unless a command's `data` defines them.
- Envelope fields are emitted in the order shown; `data` object fields follow
  the command schema order; free-form objects (maps with user-defined keys) are
  emitted with keys sorted by Unicode code point. Arrays keep their schema
  order (lists sorted per command rules).
- In JSON shape notation throughout the CLI specs, a trailing `?` on a field
  name marks an optional field that is omitted when absent; it is never part of
  the emitted key name.

### 3.2 Error envelope

```json
{
  "schema_version": "1.0",
  "ok": false,
  "status": "error",
  "command": "run",
  "data": null,
  "diagnostics": [],
  "error": {
    "code": "E_TARGET_NOT_FOUND",
    "message": "Model 'qwen-local' was not found in this project or the global catalog",
    "hint": "Run 'qwan ls' or pass a path to a .qbin file",
    "exit_code": 4,
    "retryable": false
  },
  "meta": {"qwan_version": "2.0.0", "elapsed_ms": 3, "mode": "json", "profile": null}
}
```

- With `--json`, a command recognized by the parser emits a JSON error
  envelope on **stdout** even for operational errors, config errors, missing
  targets, backend failures, and confirmation errors. Stderr stays empty
  (except `--debug`). Exit code still conveys the class.
- If parsing fails before `--json` is known, or the error is an unhandled
  interpreter crash, output is human/plain on stderr. If `--json` appears
  anywhere before `--` in argv and the command name is recognized, errors
  from flag parsing onward are rendered as JSON envelopes where structurally
  possible.
- Validation errors list each problem in `diagnostics` and put a concise
  aggregate in `error`; usage errors may include `context.usage` (one-line
  synopsis).
- No JSON output ever contains `NaN`, `Infinity`, or `-Infinity`; non-finite
  numbers become `null` plus a warning diagnostic.

### 3.3 NDJSON streams

- Every line is a complete JSON object with `"type"` and `"schema_version":
  "1.0"` (first event may carry it; every line carries it for robustness).
- First event is `{"type":"start", "schema_version":"1.0", "command":...,
  "data":{...}, "meta":{...}}`.
- Middle events have `"type"` ∈ `progress`, `log`, `diagnostic`, `token`,
  `turn`, `checkpoint`, `snapshot`, `event` as defined by the command.
- Exactly one terminal event is emitted: `{"type":"result", ...}` with the
  same fields as the single-result envelope plus `"type":"result"`, or
  `{"type":"error", ...}` with the error-envelope fields plus
  `"type":"error"`. A terminal event always has `ok` and `status`.
- A consumer can process line-by-line; no event exceeds 1 MiB (large text
  tokens are chunked by the emitter at ≤ 64 KiB per token event).
- Streams are forward-only; events are never edited after emission. Progress
  and log events are not silently dropped; if the consumer stops reading,
  standard pipe backpressure applies.

---

## 4. Plain mode format

### 4.1 Scalar values

- Strings as-is (no surrounding quotes) with embedded `\n`/`\t` escaped as
  `\\n`/`\\t`; empty string renders as `` (key followed by `: ` then nothing).
- Booleans `true`/`false`; numbers decimal (integers no grouping, floats
  shortest round-trip; timing floats fixed by command schema e.g. 2 decimals).
- Enums as lower_snake_case; timestamps ISO-8601 UTC with `Z`; absent/null
  optional fields are omitted entirely, not printed as `null`.
- Paths absolute; display-only `~` shortening is human-only.

### 4.2 Records

A record maps are rendered as `key: value` in schema order, nested objects as
dotted keys (`usage.prompt_tokens: 12`), lists of scalars comma-separated
(`tags: a, b`), and lists of objects as TSV blocks:

```text
name\tsize_bytes\tstatus
tiny\t128\tok
```

- Header row present unless `--no-header` is supported by the command. Column
  order = union of keys in first-seen schema order. Missing values are empty
  cells; tabs/newlines/backslashes escaped as `\\t`, `\\n`, `\\\\`.
- Multiple tables/blocks are separated by one blank line. Records with no
  table-shaped list still print one block of `key: value` lines.
- No wrapping, no truncation, no alignment padding. `--width` is ignored for
  plain data (it affects only `help`/`completions` documentation wrapping).
- Plain output is valid UTF-8 for user content; structural glyphs are ASCII.
  Terminal tier never changes plain bytes; explicit `--ascii` leaves user data
  UTF-8 in plain/JSON and only affects generated labels, glyphs, and box art
  (none of which appear in plain).

### 4.3 Special plain surfaces

- `qwan help`: plain Markdown-like text with `#` headings and ASCII; wraps at
  `min(width, 100)` columns (80 by default) because it is documentation, not
  data.
- `qwan completions`: script only.
- `qwan run`/`chat`: response text only on stdout; stats/diagnostics on stderr.
- Plain never contains ANSI escapes, `\r`, Unicode box-drawing, spinner
  frames, or progress bars. Errors are `error: E_CODE: message` plus indented
  `hint: ...` on stderr; diagnostics are `warning: CODE: message (file:line:col)`.

---

## 5. Color, environment, and terminal capability resolution

Full config/env precedence is in `cli-precedence.md`. Color-specific decision
order (first match wins):

1. `--color always` / `--color never` / `--no-color` (flags; mutually
   exclusive with each other).
2. `NO_COLOR` set and non-empty → **never** (takes precedence over
   `FORCE_COLOR` if both are present; safest accessibility behavior).
3. `FORCE_COLOR` set to a value not in `{"", "0", "false", "no", "off"}`
   (case-insensitive) → **always**.
4. `TERM=dumb` → **never** (capability constraint; explicit flag/`FORCE_COLOR`
   override it).
5. Config resolved `output.color` ∈ `"auto" | "always" | "never"`.
6. Automatic: color **on** only when the target stream is a TTY, `TERM` is
   set and not `dumb`, and `CI` is not truthy (`1`, `true`, `yes`); otherwise
   **off**. An explicit config `"always"` at step 5 overrides TTY/CI but not
   `TERM=dumb`.

Color depth (only when color is enabled): `truecolor` when `COLORTERM` is
`truecolor` or `24bit`, or on Windows Terminal (`WT_SESSION` set) without
conflicting `TERM`; otherwise `256` when `TERM` contains `256color`; otherwise
`16` (including forced color on `TERM=dumb`). See `cli-stack.md` §7 for tiers.

Glyph tier is independent of color:

- **ASCII** when `--ascii`, `QWAN_ASCII=1`, config `ui.ascii=true`,
  `TERM=dumb`, stdout is not a TTY in human mode, or the legacy Windows console
  cannot render Unicode box drawing. ASCII uses `+ - | > = # .` and word
  labels instead of icons.
- **Unicode** otherwise. Unicode box drawing requires a UTF-8-capable
  encoding; if `sys.stdout.encoding` is not UTF-8-like (e.g. `ascii`, `cp1252`)
  the CLI forces ASCII glyphs automatically. Non-UTF-8 locales with UTF-8
  terminal (`LC_ALL=C.UTF-8`) still count as Unicode-capable.
- Exact SGR emission is centralized in `output/style.py`; no command or plugin
  emits raw escape codes. Colors are always reset before newline and before
  leaving the renderer. Human output with `--color never` contains zero ANSI
  escape bytes.

`CI` also disables interactive TUI defaults and animated progress unless
`--tui` is explicitly requested on a TTY.

---

## 6. Progress, spinners, and streaming

- **Never on stdout.** Progress UI is written to stderr only in human mode
  when stderr is a TTY, color/Unicode allow it, `--quiet` is off, and
  `--no-motion`/reduced-motion is off. `--json` never emits terminal progress.
- **No fake determinism.** Determinate percentages/bars only when the backend
  reports completed/total or a normalized `0..1` progress value. Indeterminate
  stages use a spinner + stage label (`Parsing` → `Lowering` → `Writing`),
  never a fake percentage. If total is unknown, progress remains
  indeterminate.
- **TTY human rendering:** single-line update on stderr: `⠋ compile · lower
  3/7 · 42%`, truncated to width with ellipsis. Long stages add elapsed time
  only when > 2 s (`12s`), never a countdown.
- **Non-TTY stderr:** no spinner, no carriage returns; milestone lines at
  stage transitions only (at most one per stage):
  `[1/4] parse model.qms`, `[2/4] lower IR`, `[3/4] layout tensors`, `[4/4] write qbin`.
  Quiet mode suppresses these and prints only final errors.
- **Reduced motion / `--no-motion` / `TERM=dumb`:** no spinner animation, no
  gradient/sweep; print stage lines as plain milestones (even on TTY) and
  static percent updates only at stage completion or every 2 seconds.
- **Completion:** erase the progress line before printing the final human
  summary; always erase on error/cancel/interrupt so stderr text is readable.
  In dumb/plain mode no erase is needed.
- **Spinner sets:** Unicode braille `⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏` at 100 ms; ASCII `|/-\` at
  120 ms; static `...` in reduced motion/dumb. TUI spinner uses theme glyphs.
- **Streaming data** (`run`, `chat`, `train`, long `bench`): tokens/rows are
  payload, not progress; write each chunk to stdout immediately. Never insert
  progress banners between streamed tokens. Coalesce paint updates to ≤ 30 Hz
  in TUI; stdout writes may be chunked by the backend event boundaries.
- **Cancellation:** first Ctrl-C requests graceful cancel through the adapter,
  progress line switches to `cancelling…` (static in reduced motion), command
  exits 9 if cancelled. A second Ctrl-C forces termination (exit 130 / 128+2
  as observed by the shell). Read-only commands may exit immediately on Ctrl-C.
- **TUI progress widgets:** linear bar with percentage label and stage text;
  no looping glow animation in reduced motion; `progress` events coalesced
  to ≤ 10 updates/s.

---

## 7. Tables, boxes, and layout (human mode)

- **Width:** from `--width`, else terminal columns (`shutil.get_terminal_size`
  on stdout, fallback 80), clamped `20..1000`. Height is not used to truncate
  data; long output scrolls/pages naturally (TUI uses real viewport
  virtualization).
- **Breakpoints:** `< 60` narrow → vertical key/value cards or two-column
  compact tables; `60–99` standard; `100+` comfortable; caps content width at
  120 columns for prose/boxes unless `--width` is larger. Tables may use full
  width up to 160.
- **Table style:** rounded corners optional; headers bold accent-muted; no
  vertical borders in dense tables (spacing aligned), optional light row
  separators in boxes. Right-align numeric columns, left-align text, center
  status glyph columns.
- **Column policy (narrow):** drop or merge columns in documented priority
  order per command (lowest priority first: path, updated, then id); never
  truncate the primary name column below 12 cells; long cells truncate with
  `…` (Unicode) or `...` (ASCII) and remain available in TUI detail/JSON/plain.
  No cell content is lost in plain/JSON.
- **Unicode box glyphs:** `╭ ╮ ╰ ╯ ─ │ ├ ┤ ┬ ┴ ┼`; heavy/soft emphasis via
  color, not double-line characters. ASCII fallback: `+ + + + - | = #`.
  Box titles inset with one space: `╭─ Title ─────╮`.
- **Boxes:** max width ≤ 100 unless `--width`; padding 1 cell horizontal, 0–1
  vertical; sections separated by blank line, not nested boxes deeper than 2.
  Never nest boxes inside tables.
- **Table empty state:** one centered muted line (`No results`) plus a hint on
  stderr or below in the box; JSON/plain emit empty arrays/rows.
- **Human scalar emphasis:** values bold; units and labels muted; identifiers
  (IDs, hashes, paths) in the mono/cyan accent; never color-only status.
- **Rich controls:** tables are Rich `Table` or equivalent plain rendering;
  boxes are Rich `Panel`/custom rounded box; no cursor addressing or raw
  terminal escapes outside Rich/Textual. In plain/ascii tiers, all structural
  characters are ASCII.

---

## 8. Diagnostics and error rendering

### 8.1 Diagnostic model

```text
Diagnostic {
  severity: "error" | "warning" | "info"
  code: str            # CLI E_* or backend verbatim (e.g. QMS0001)
  message: str         # single line, no trailing period
  source?: str         # cli | compiler | runtime | trainer | plugin:<id>
  file?: str           # project-relative if under project, else absolute
  line?: int           # 1-based
  column?: int         # 1-based
  end_line?: int
  end_column?: int
  hint?: str
  detail?: str
}
```

- Warnings/info never change exit code unless a command documents it
  (`doctor --strict`) or a backend emits an `error` diagnostic.
- Diagnostics are ordered: backend emission order for backend diagnostics;
  CLI-generated diagnostics in stable check/key order; warnings about flags/
  config precede operation diagnostics; hints follow their diagnostic.
- Duplicate diagnostics (same source+code+file+line+column+message) are
  deduplicated preserving first occurrence.

### 8.2 Human rendering

- Inline warning: `⚠ warning[CODE] message` (ASCII `! warning[CODE] ...`),
  with location appended ` (file:line:col)` and an indented `hint: ...`.
- Error at top level (stderr), with a blank line before it if progress/table
  output preceded:

```text
✕ error[E_BACKEND_UNAVAILABLE]: qwan-compile was not found

  The native compiler is not on PATH and no managed toolchain is installed.
  hint: run 'qwan doctor' or 'qwan install --from <bundle-dir>'
  see: qwan help compile
```

- ASCII fallback uses `x error[...]` and no decorative glyph.
- Error boxes are used only when stderr is a TTY, width ≥ 60, no
  `--no-motion`, and color tier ≥ 16; otherwise plain lines. Boxes use danger
  border + bold headline; detail/hint indented 2 spaces; never wrap inside
  code/hash tokens (break at whitespace; hard-break only if token > width).
- Backend diagnostics rendered as `file:line:col: error[QMSxxxx]: message` in
  human mode when source locations exist (compiler style), matching
  `model-spec-language.md` conventions where applicable; context line/source
  excerpt is optional and only if the backend supplied it (CLI does not read
  source files to guess).
- Exit code is never the only signal: the final error line always includes
  the symbolic code and message.
- Debug tracebacks appear after the error heading at `--debug` (stderr, human/
  plain), prefixed `traceback:`; never shown by default.

### 8.3 Plain rendering

- `error: E_CODE: message` (one line) on stderr; indented `detail:` lines if
  present (each line prefixed two spaces); `hint: ...`; `see: qwan help <cmd>`;
  backend diagnostics as `file:line:col: severity[CODE]: message`.
- No boxes, no icons, no ANSI, no blank decorative lines. Final newline.

### 8.4 JSON rendering

- Error envelope (Section 3.2); diagnostics in the `diagnostics` array and
  human-readable error message in `error.message`. No duplicate diagnostic
  printed on stderr. `--debug` may add traceback to stderr but never replaces
  the JSON envelope.
- In `status:"partial"` the envelope has `ok:false`, populated `data`, an
  aggregate `error` (`E_PARTIAL` unless a more specific code applies), and
  per-item diagnostics.

---

## 9. Logs and verbosity

- **Levels:** `ERROR < WARNING < INFO < DEBUG < TRACE`. Default threshold:
  `WARNING` (only warnings/errors from services). `-v` → INFO, `-vv` →
  DEBUG, `-vvv` / `--debug` → TRACE. `--quiet` → ERROR and suppresses
  progress/hints. `-q` conflicts with `-v` (exit 2).
- **Destination:** logs go to stderr in human/plain/debug modes, or to
  `--log-file PATH` (append, UTF-8, 0600, created with parent dirs; created
  lazily only when the first log line is emitted). With `--log-file`, logs are
  not also duplicated to stderr unless `--debug` is set; the file is the full
  record. JSON single-envelope mode suppresses logs on stderr unless
  `--debug`; `--log-file` still works. NDJSON streams include `log` events
  only at `-v` and above; warnings and errors are emitted as `diagnostic`
  events, never duplicated as log events.
- **Stderr log line (no timestamp):** `[info] component: message` (plain
  ASCII labels: `[warning]`/`[error]`). Timestamps are omitted on terminal
  for deterministic text; `--timing`/debug may include elapsed `+123ms`.
- **Log file line (JSON Lines):** `{"ts":"2026-12-26T12:34:56.789Z","level":
  "info","component":"compiler","message":"...","fields":{...}}` in UTF-8,
  one object per line, append-only. Fields sorted; no ANSI; newlines escaped.
- **Components:** `cli`, `config`, `backend`, `compiler`, `runtime`,
  `trainer`, `serve`, `plugin:<id>`, `tui`, `output`.
- **Redaction:** field names matching `token|secret|password|passwd|auth|
  authorization|cookie|api[_-]?key|private[_-]?key` (case-insensitive) are
  replaced with `"[REDACTED]"` in logs and human/plain diagnostics. JSON
  payloads never include tokens unless the command explicitly returns one
  (none do; `serve` never echoes tokens). Environment dumps are not logged.
- **Tracebacks:** only `--debug` (or `QWAN_DEBUG=1`); include full Python
  traceback on stderr for human/plain. Plugins get tracebacks of their own
  frames, not secrets. TUI shows a compact error plus "details in log".
- **No telemetry:** no network log sinks, crash reporters, or usage counters.

---

## 10. Deterministic ordering and data hygiene

- Sort lists by the command's documented keys with an explicit tiebreaker
  (usually id or path); never rely on filesystem `readdir`, set iteration, or
  hash order. Maps with user-defined keys are sorted lexicographically by
  Unicode code point in JSON and plain; schema-defined objects use schema
  order.
- Directory scans (plugins, datasets, artifacts) sort by normalized relative
  path using byte/code-point order, not locale collation.
- No localized dates/numbers in plain/JSON; human mode uses the same UTC
  ISO-8601 formats unless a duration is rendered compactly. Relative times
  (`2m ago`) are not used in tables or machine output.
- Plain/JSON contain no ANSI, no timestamps from the renderer, no random
  session/request IDs except identifiers explicitly defined by the command.
- Floating-point formatting: JSON via shortest round-trip, finite only;
  plain timings 2 decimal places when unit is ms; byte counts decimal
  integers (no locale grouping).
- Paths in plain/JSON are normalized absolute paths, using native separators
  for absolute paths on Windows and forward slashes for project-relative
  paths on all platforms; human output may shorten home to `~`. Project-relative
  paths are used for `file` in diagnostics when under the project root.
- Byte sizes are integer bytes in machine modes; human uses IEC units
  (`KiB`, `MiB`, `GiB`, formatted with one decimal, e.g. `1.2 MiB`) with exact
  bytes available in JSON/plain.
- Environment-dependent values (terminal tier, TTY status, Python version,
  timing) are confined to `meta`, `environment`, or command fields explicitly
  named; they never alter sort order or structural output.

---

## 11. Accessibility and reduced motion

- **No color-only meaning:** every status carries an icon/shape + text
  (`✓ success`, `! warning`, `✕ error`, `● running`, `○ idle`); selected rows
  have a `>` marker in plain/ASCII and in low-color tiers; focus is a visible
  outline/background plus bold/reverse, not hue alone.
- **Screen-reader mode:** `QWAN_SCREEN_READER=1`, config `ui.screen_reader =
  true`, or `--plain` gives linear text without boxes/tables requiring spatial
  reading; table rows are `key: value` or TSV records; TUI is not auto-opened
  (line-mode `chat` instead). Explicit `--tui` remains available but all
  widgets expose text labels. `--json` is unaffected.
- **Reduced motion:** `--no-motion`, `QWAN_NO_MOTION=1`, config
  `ui.motion=false`, `TERM=dumb`, `CI`, or screen-reader mode. Disables spinner
  animation, progress sweeps/gradients, TUI fades/slides/springs/typewriter
  effects, blinking cursors, and auto-scrolling animations. State changes are
  instant; progress uses static labels/percent updates (Section 6). Text
  streaming still displays content as it arrives (not animation).
- **High contrast:** `--theme qwan-high-contrast` or config; avoids subtle
  grays, uses bold + distinct luminance, no dim-only text. NO_COLOR users get
  bold/reverse/labels.
- **Width/zoom:** `--width` adjusts wrap/tables; ≥ 200% zoom users with narrow
  terminals get the < 60-column linear layout, never clipped horizontal
  scroll for essential data. TUI supports minimum 80×24 and single-pane mode
  below 72 columns.
- **Keyboard equity:** every TUI action is in the command palette; no
  mouse-only action; focus visible; help overlay `?`; key hints in footer.
- **Unicode safety:** ASCII mode replaces every decorative glyph; user data
  containing emoji/combining marks is not split mid-grapheme when truncating
  (use grapheme-aware truncation or fall back to ellipsis at code-point
  boundaries with wide-character width calculation).
- **Motion timing ceiling:** see `cli-theme.md` for durations; all motion
  tokens become 0 ms in reduced mode.
- **Flashing:** no full-screen flashing or rapid contrast inversions; frame
  changes are limited to content areas; error toasts do not strobe.

---

## 12. Renderer API obligations (for implementers)

`output/` exposes (names indicative but contracts binding):

- `resolve_mode(flag_json, flag_plain, env, config, streams) -> OutputMode`
- `resolve_capabilities(env, streams, flags, config) -> TerminalProfile`
  (`tier`, `color_depth`, `unicode`, `tty_in/out/err`, `width`, `motion`,
  `screen_reader`, `theme_name`)
- `render_human(result_or_event, caps, theme) -> None` (writes stdout/stderr)
- `render_plain(result_or_event, stream) -> None`
- `render_json(result_or_event, stream)` / `render_ndjson(event, stream)`
- `emit_diagnostic(diag, caps, mode)` — never prints raw stack traces unless
  debug.
- `ProgressReporter`/`Spinner` — no-ops in JSON/quiet/non-TTY/reduced motion,
  stage-line mode otherwise.
- `FallbackRenderer` — stdlib only; implements plain + non-TTY human linear
  output without importing Rich/Textual.

Services and commands must not write to `sys.stdout`/`sys.stderr`; they accept
`OutputSink`/`Logger` from the runtime context. Plugin code receives the same
sinks and is prevented from bypassing them for command payload (direct writes
are captured as plugin log lines; see `cli-plugins.md`).
