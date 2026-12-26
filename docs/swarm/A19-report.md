# A19 Report — `qwan run` / `qwan chat` REPL

Owner: A19 (Run 2, Command: Chat). Paths written: `cli/src/commands/chat/**`
and this report only. No build, compile, run, test, check, lint, or git command
was executed (swarm rules); verification was by inspection and manual review.

All code is Python 3.10+ stdlib. Rich and Textual are optional imports: when
either is missing, or when `--plain`/non-TTY output is used, the REPL falls back
to plain text with no ANSI escapes. No network, hosted API, or external
AI/inference dependency is used.

## Files shipped

| File | Purpose |
|------|---------|
| `__init__.py` | Public package surface and version (`__version__ = "1.0.0"`): `run_main`, `run_once`, `chat_main`, `chat_command`, `add_run_parser`, `add_chat_parser`, `build_parser`, `ChatEngine`, `ChatConfig`, `SessionStore`, `Session`, backend classes, renderer, slash helpers. |
| `__main__.py` | `python -m commands.chat [run\|chat] ...` convenience entry. |
| `types.py` | `Message`, `GenerationStats`, `ToolbarState`, `ChatConfig`, `CHAT_MODES`, timestamp helper, deterministic `estimate_tokens`. |
| `backend.py` | `BackendAdapter` ABC + `BackendChunk`; `StdioJsonlBackend` (spawns a local runtime argv without a shell and exchanges JSONL over stdin/stdout with timeout, statistics frames, error frames and cancellation); `LocalEchoBackend` (deterministic local demo fallback); `resolve_backend`, runtime env parsing, native runtime PATH detection. |
| `sessions.py` | `Session` (id/title/model/mode/system/temperature/messages/state/stats) and `SessionStore`: atomic JSON per-session persistence, list/load/save/delete, prefix/title resolution, current-session pointer, JSONL input history, and Markdown/JSON transcript export (`export_markdown`, `export_json`, `export_transcript`). |
| `slash.py` | Slash command table, aliases, parsing, quote-aware argument splitting, and `SlashCompleter` (command + `/model`, `/load`, `/temp`, `/export`, `/help` argument completion). |
| `render.py` | `Renderer` and `StreamResult`: prompt toolbar, banner, help/session tables, stats line, and streaming responses. With Rich + TTY: live spinner while waiting, live Markdown + blinking cursor while tokens stream, final Markdown with fenced-code syntax highlighting. Plain fallback: ASCII spinner/cursor on TTY, progressive plain chunks when piped. |
| `engine.py` | `ChatEngine`: session lifecycle, user/assistant message recording, turn timing/token stats, tok/s computation, autosave, slash command dispatch (`/help`, `/model`, `/clear`, `/save`, `/load`, `/sessions`, `/system`, `/temp`, `/stats`, `/export`, `/quit`). |
| `input_editor.py` | `InputEditor`: readline history load/add, Tab completion, multiline editing (trailing `\` or unclosed triple-backtick fence), persistent JSONL history, clean non-TTY line reading. |
| `plain_repl.py` | Blocking plain REPL with toolbar, prompt loop, Ctrl-C handling (cancel input/generation; second consecutive Ctrl-C exits), Ctrl-D exit, `/quit`, and crash isolation per turn. |
| `app.py` | Optional Textual app (`ChatTextualApp`): header/footer, toolbar (`model · ctx tokens · mode · session · backend [DEMO]`), RichLog transcript, live markdown stream pane, Input with slash suggestion strip and Tab completion, slash commands, Ctrl-C cancel generation, Ctrl-Q quit. `launch_textual()` returns `None` when Textual is unavailable so the caller falls back to the plain REPL. |
| `cli.py` | Argument parsing and entry points: `run_once`, `run_main`, `chat_main`, `run_command`, `chat_command`, `build_parser`, `add_run_parser`, `add_chat_parser`. |

## CLI modes

### `qwan run` (one-shot, `run_main` / `run_once`)

- Prompt from positional args or piped stdin; empty prompt exits `2`.
- Prints the prompt toolbar (model, context tokens, mode, session, backend +
  `[DEMO]` when applicable) and a demo/fallback notice.
- Streams the response, prints token stats (`tokens in/out · duration · tok/s ·
  model · backend`), returns `0`, `1` on backend/export error, `130` on cancel.
- `--save` persists the conversation; `--export PATH` writes `.md`/`.json`;
  `--quiet-stats` suppresses the stats line. Without `--save`/`--session` the
  one-shot session is ephemeral.

### `qwan chat` (interactive, `chat_main` / `run_plain_chat` / `ChatTextualApp`)

- Uses the Textual app when `textual` is importable, stdin/stdout are TTYs, and
  `--plain`/`--no-tui` is not set (or `--textual` forces preference). Any
  Textual startup failure falls back to the plain REPL with a notice.
- `--continue` resumes the most recently updated session; `--session ID` loads
  or creates that id. Sessions autosave after each turn when persistence is on
  (`--no-save` disables).
- Prompt toolbar is reprinted after every turn and shows model, context tokens
  (`estimate_tokens(system + messages)`), mode, session title/id, backend label
  and demo marker.
- Input: multiline via trailing `\` or unclosed ``` fence; readline history and
  Tab completion of slash commands/arguments; Ctrl-C during generation cancels
  via `backend.cancel()` and keeps the partial response; Ctrl-C at the prompt
  clears input (second consecutive Ctrl-C exits); Ctrl-D exits.
- `--export PATH` exports the transcript on exit (`.md` by extension default,
  `.json` for JSON).

## Slash commands

| Command | Aliases | Behavior |
|---------|---------|----------|
| `/help [command]` | `/?` | List commands or show one command. |
| `/model [name]` | | Show or change model (updates session and backend model). |
| `/clear` | | Clear messages; keeps session id, title and system prompt. |
| `/save [title]` | | Save and optionally retitle current session. |
| `/load <id\|title>` | `/open` | Resolve exact id, unique prefix or title substring; load session and adopt its settings. |
| `/sessions` | `/list` | List saved sessions (current marked `*`). |
| `/system [text]` | | Show or set system prompt. |
| `/temp [0.0-2.0]` | | Show or set temperature with validation. |
| `/stats` | | Session token totals, context tokens, last-turn tokens/tok-s, model/backend. |
| `/export <path> [md\|json]` | | Export transcript (extra command supporting the export requirement interactively). |
| `/quit` | `/exit` | Exit REPL. |

Unknown commands print an error with a `/help` hint; a bare `/` is ignored.

## Backend adapter contract

`BackendAdapter.stream(messages, *, system, model, mode, temperature, max_tokens)`
yields `BackendChunk` objects (`text`, `done`, `error`, `stats`) so alternate
local runtimes can plug in. `cancel()` and `close()` are best-effort.

### `StdioJsonlBackend` protocol (`qwan-chat-jsonl/1`)

Selected with `--backend stdio --runtime "<argv>"` (quoted/argv string or JSON
argv list) or `QWAN_CHAT_RUNTIME` / `QWAN_CHAT_BACKEND_CMD`. The command is
resolved on PATH or as an executable path; missing commands do not crash — the
CLI falls back to the labelled demo backend with an explicit notice.

Request (one JSON line on child stdin, stdin then closed):

```json
{"protocol":"qwan-chat-jsonl/1","type":"chat","model":"...","system":"...",
 "mode":"chat","temperature":0.7,"max_tokens":1024,
 "messages":[{"role":"user","content":"..."}]}
```

Response frames (one JSON object per stdout line unless noted):
`{"type":"delta","text":"..."}` (also accepts `token`/`content`/`text`/`chunk`
with `text`/`content`/`delta` fields), `{"type":"stats","prompt_tokens":...,
"completion_tokens":...,"duration_s":...,"model":"..."}`,
`{"type":"done"}`, `{"type":"error","message":"..."}`. Plain non-JSON stdout
lines are treated as text deltas. EOF after text completes the turn. Timeouts
and cancellation terminate the child process; stderr is captured for error
messages when no output arrives.

### `LocalEchoBackend` (demo fallback)

Used for `--backend echo`, when no native runtime is configured/detected in
`auto`, or when a configured stdio command is missing. It is deterministic
(SHA-256 seeded), emits markdown and, for code prompts/`--mode code`, a fenced
Python sample. It is **not a model**. It is clearly labelled in the banner,
toolbar (`[DEMO]`), response body (`DEMO BACKEND — deterministic local echo
(no native QWAN runtime in use)`) and stats line (`(demo)`).

## Session storage layout

Default root: `$QWAN_CHAT_DIR`, else `$QWAN_HOME/chat`, else `~/.qwan/chat`
(override with `--store DIR`).

- `sessions/<id>.json` — one session per file (atomic replace write):
  `version`, `id`, `title`, `created_at`, `updated_at`, `model`, `backend`,
  `mode`, `system`, `temperature`, `messages[]` (`role`, `content`,
  `timestamp`, `tokens`, `backend`, `metadata` containing per-turn token,
  duration, tok/s, demo/cancelled/error flags), `state` (backend kind, demo
  flag, settings) and `stats`.
- `current.json` — last active session id.
- `history.jsonl` — input history entries `{text, ts}`.
- Ids are validated against `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`; corrupt session
  files are skipped during listing.

Transcript export: Markdown includes title, metadata, system prompt, numbered
messages with timestamps and per-turn token notes plus stats JSON block; JSON
includes the full session dict plus `format: "qwan-chat-transcript/1"` and
`exported_at`.

## Integration notes (A44 integrator)

- `qwan_cli.main` can dispatch:
  - `run`: parse with `add_run_parser(subparsers)` and call
    `run_main(argv)`; or call `run_once(prompt, config)` directly.
  - `chat`: parse with `add_chat_parser(subparsers)` and call
    `chat_main(argv)`.
- `build_parser(prog)` provides a standalone `run`/`chat` parser for testing or
  direct `python -m commands.chat`.
- The package imports as `commands.chat` when `cli/src` is on `sys.path`
  (namespace package `commands`; no `commands/__init__.py` was added because it
  is outside A19's claimed path).
- `ChatConfig` exposes all runtime knobs for embedding; `ChatEngine` accepts
  injected `backend`, `store`, `renderer` and `session` for programmatic use.

## Known limits / follow-ups

- Token counts/tok-s are real only when a stdio backend sends `stats` frames;
  otherwise they are deterministic character/word estimates, marked as such in
  this report and shown as estimates in the UI.
- `LocalEchoBackend` never performs inference; real generation requires a
  local native runtime implementing the JSONL protocol above.
- Textual behavior (CSS, worker calls, completion binding) and Rich live
  rendering were reviewed manually only and are not runtime-tested per swarm
  rules; the plain REPL path exists as a fallback if Textual/Rich APIs differ
  in the installed versions.
- Multiline editing in the plain REPL is line-oriented (trailing backslash or
  unclosed code fence); Textual Input is single-line with multiline prompts
  accepted via pasted newlines only if the widget emits them.
