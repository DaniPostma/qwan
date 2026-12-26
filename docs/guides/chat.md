# Chat Guide

`qwan chat` is a local terminal chat client for a compiled qbin v2 bank. It
can run as an interactive Textual TUI or as a plain Rich/plain REPL, and
supports one-shot prompts for scripting. It never calls a hosted service: the
bank is opened through the local runtime and all session data stays on disk.

> **Status.** The Run 2 chat command, session store, renderer, and TUI are
> landing in waves (`cli/src/commands/chat/`). This guide describes the
> documented behavior; the swarm did not run the CLI. Where a detail differs,
> trust `qwan chat --help` and the published CLI command spec.

## Quick start

```sh
# Interactive session against a compiled bank
qwan chat out/model.qbin

# One-shot prompt
qwan chat out/model.qbin --prompt "Explain the project layout."

# Non-interactive/plain mode
qwan chat out/model.qbin --plain
```

On a TTY, chat opens the Textual interface by default; piping stdin/stdout or
passing `--plain`/`--no-tui` uses the plain renderer. In plain mode, responses
stream to the terminal unless `--no-stream` is given.

## Command options

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `MODEL` / `--model`, `-m` | PATH | project output / `QWAN_DEFAULT_MODEL` | Local `.qbin` to use. |
| `--mode` | `chat\|code\|explain\|concise` | `chat` | Response style preset. |
| `--system` | TEXT | `DEFAULT_SYSTEM` | System framing for the conversation. |
| `--prompt`, `-p` | TEXT | none | Single-shot prompt; print response and exit. |
| `--session` | NAME\|PATH | new timestamped | Session file to write/continue. |
| `--resume` | [NAME] | off | Resume a saved session (newest if no name). |
| `--list-sessions` | – | off | List local sessions and exit. |
| `--clear-sessions` | – | off | Delete saved sessions (prompts unless `--yes`). |
| `--max-context` | INT | `4096` | Context token budget. |
| `--max-tokens` | INT | `512` | Maximum tokens per reply. |
| `--temperature` | FLOAT | `0.7` | Sampling temperature (`>= 0`). |
| `--top-p` | FLOAT | `0.95` | Nucleus sampling threshold. |
| `--seed` | INT | none | Deterministic sampling seed. |
| `--tui` / `--plain` | – | TTY auto | Force Textual TUI or plain renderer. |
| `--no-stream` | – | off | Disable streaming token output. |
| `--save-transcript` | PATH | none | Write a transcript file after the session. |
| `--json` | – | off | JSON output with `--prompt` (response, stats, session path). |

## Modes

| Mode | Intended behavior |
| --- | --- |
| `chat` | General conversation (default system framing: local assistant, concise and helpful). |
| `code` | Code-oriented framing and response presentation. |
| `explain` | Explanatory framing for concepts, code, and errors. |
| `concise` | Terse answers. |

The mode changes prompt framing/presentation, not the model itself; the same
compiled bank is used in every mode.

## Sessions and local state

- Conversations are stored locally as versioned session records (`role`,
  `content`, `timestamp`, `tokens`, `backend`, `metadata`) in the project
  `.qwan/` state directory or XDG state/data directory for global use.
- `--session NAME` names a session explicitly; `--resume` continues it.
- `--list-sessions` shows sessions with IDs, timestamps, message counts, and
  model paths.
- If a backend does not report token counts, the UI shows a deterministic
  estimate (about four characters per token with word-boundary awareness) for
  telemetry only; it does not change the model context.
- Session files contain only your local prompts/responses. No telemetry or
  remote logging exists. Use `--clear-sessions` to remove them.

## One-shot/scripting examples

```sh
qwan chat out/model.qbin --prompt "Summarize this." --max-tokens 128 --json
qwan chat out/model.qbin --prompt "Write a function" --mode code --no-stream
printf 'hello\n' | qwan chat out/model.qbin --plain --session scripted
qwan chat out/model.qbin --resume work --prompt "Continue where we stopped."
```

With `--json`, stdout contains one JSON object; diagnostics/logs go to
stderr. Exit codes follow the [CLI reference](../cli-reference.md#exit-codes)
(`3` for a missing model/session, `4` for an invalid model, `7` when
cancelled).

## How responses are produced

`qwan chat` opens the local `.qbin` with the runtime (directly through the
local bridge or `qwan-run`), tokenizes prompts with the bank's tokenizer,
applies the conversation/system framing, runs the graph on CPU, and decodes
the generated tokens with the same tokenizer. It does not use a remote
model, browser, external inference runtime, or third-party AI API. A
retrieval-only bank without a chat graph can still be used for retrieval/
inspection commands, but chat output depends on the graph present in the
bank; `qwan inspect model` tells you what is in it.

## Keyboard and TUI behavior

The Textual chat UI uses the CLI design system (theme tokens, glyph modes,
palette/toasts) and provides:

- Input composer with history and multiline entry.
- Streaming response panel with token/turn counters and latency.
- Session sidebar/commands for new/resume/clear session.
- Cancellation while generating (results in exit/status “cancelled”).
- `--plain`/non-TTY fallback with the same session and backend.

Keyboard shortcuts and visual details follow the installed CLI help/design
system; no network features are present in the UI.

## Privacy and data handling

- Prompts and responses remain in local session files unless you export them
  with `--save-transcript`.
- `qwan chat` performs no analytics, crash uploads, or remote logging.
- Model files are read-only during chat; the runtime never writes to a loaded
  `.qbin`.

## Next steps

- [Serving](serving.md) — use the same runtime over a local HTTP API.
- [Inspecting](inspecting.md) — check the model before/after chat.
- [Configuration](config.md) — default model, theme, context settings.
- [Troubleshooting](troubleshooting.md) — model/runtime errors.
