# QWAN examples

Copy-pasteable examples and scripted terminal demos for the local QWAN CLI.
Everything here runs on the local machine: no network service, no model
download, and no remote inference is used by any script or sample.

The examples are intentionally small. The compiled banks are byte-level tiny
models meant to make compile, inspect, train, chat, doctor, serve, config, and
model-registry workflows easy to read. They are not quality benchmarks.

## Requirements

- A working `qwan` executable on `PATH` (`qwan --version` should work).
- Bash, `curl`, and standard coreutils for the shell scripts.
- No optional TUI dependency is required: scripts use `--plain` / `--no-tui`
  and `--backend echo` where a deterministic, non-interactive transcript is
  wanted.

Run the scripts from any directory. They resolve their own location and write
generated files under `examples/.demo-run/` (or `examples/.demo-out/` for the
compile-only example), so your source tree and real QWAN profile stay clean.

> **Status.** These files were authored and reviewed by inspection in the
> swarm workflow; the scripts and casts were not executed during authoring.
> Casts are scripted, illustrative terminal recordings, not captured output
> from a specific machine. If your installed CLI differs, check `qwan --help`
> and the [CLI reference](../docs/cli-reference.md).

## One-minute tour

```sh
# 1. Compile, inspect, and run one prompt
bash examples/01-quickstart.sh

# 2. Compile and inspect three sample models
bash examples/02-compile-model.sh

# 3. Train the tiny story model and inspect checkpoints
bash examples/03-train-demo.sh

# 4. Scripted chat session with slash commands
bash examples/04-chat-session.sh

# 5. Doctor plus local HTTP server checks
bash examples/06-doctor-and-serve.sh

# 6. Config edits and local model registry management
bash examples/07-config-and-models.sh
```

The full environment checks use `--plain` output, so they are safe to pipe or
paste into issue reports. `05-inspect.tui.txt` is a text walkthrough of the
inspect TUI screens.

## Directory map

| Path | What it is |
|---|---|
| `01-quickstart.sh` | `--version`, `doctor --plain`, copy demo workspace, compile, one `qwan run` prompt. |
| `02-compile-model.sh` | Compile `tiny-mlp`, `tiny-classifier`, `tiny-embedder`; inspect model and tensors. |
| `03-train-demo.sh` | Copy the demo workspace, compile, doctor, train two epochs `--no-tui`, inspect checkpoints. |
| `04-chat-session.sh` | Compile the demo model and drive `qwan chat` slash commands from stdin, then one-shot `qwan run`. |
| `05-inspect.tui.txt` | Illustrative 100x30 screens for the inspect workbench plus its plain-text fallback. |
| `06-doctor-and-serve.sh` | Doctor, compile, background `qwan serve`, `curl` `/v1/health`, `/v1/models`, `/v1/chat/completions`. |
| `07-config-and-models.sh` | Isolated project config `config path/list/get/set/validate`; compile, `models import/ls/info/tag/export`. |
| `models/tiny-mlp.qms` | Smallest numeric model: one biased linear layer with inline weights. |
| `models/tiny-classifier.qms` | Dense classifier: linear, gelu, linear, cross-entropy loss. |
| `models/tiny-embedder.qms` | Byte-level tokenizer, embedding, RMSNorm, projection. |
| `demo-workspace/` | Complete tiny language-model project (`model.qms`, `qwan.toml`, corpus, prompts). |
| `qwan.toml` | Schema-valid sample user config for `qwan config`. |
| `casts/` | Asciinema v2 JSONL recordings with ANSI colors and realistic timing. |

Generated directories (`examples/.demo-run/`, `examples/.demo-out/`) are
created at runtime and are not part of the checked-in examples.

## Script details

### 01 — Quickstart

Uses the deterministic local echo backend so the command works before any
training or native runtime is installed:

```sh
qwan doctor --plain
qwan compile model.qms --out compiled/quickstart.qbin
qwan run --model compiled/quickstart.qbin --backend echo --plain \
  --no-banner "Give me the first line of a harbor story."
```

### 02 — Compile and inspect sample models

```sh
qwan compile examples/models/tiny-mlp.qms --out examples/.demo-out/tiny-mlp.qbin
qwan inspect model examples/.demo-out/tiny-mlp.qbin
qwan inspect tensors examples/.demo-out/tiny-mlp.qbin
```

Pass an output directory as the first argument to write the banks elsewhere:

```sh
bash examples/02-compile-model.sh /tmp/qwan-banks
```

On an interactive terminal, `qwan inspect model --tui <bank>` opens the
full-screen explorer; `05-inspect.tui.txt` shows its tabs.

### 03 — Train the demo workspace

The spec declares a tiny causal language model with zero/one initializers, so
it compiles immediately. Training updates the float tensors and writes
checkpoints:

```sh
qwan train model.qms --dataset data/train.txt --epochs 2 --batch-size 4 \
  --seed 7 --checkpoint-dir checkpoints --no-tui
```

Remove `--no-tui` on an interactive terminal to see the live trainer. The
script then inspects the compiled bank and any `*.qbin` checkpoints written.

### 04 — Chat session

Chat is scripted with a here-doc and `--no-save` (sessions can still be saved
explicitly with `/save`):

```sh
qwan chat --model compiled/tiny-story.qbin --backend echo --plain \
  --no-save --store "$STORE"
```

The transcript exercises `/help`, a normal prompt, `/stats`, `/clear`, a
second prompt, and `/quit`. The script finishes with one-shot `qwan run`.

Useful slash commands: `/help`, `/model [name]`, `/system [text]`,
`/temp [0.0-2.0]`, `/stats`, `/clear`, `/save [title]`, `/sessions`,
`/load <id|title>`, `/export <path.md|path.json> [md|json]`, `/quit`.

### 05 — Inspect TUI walkthrough

A readable capture of the screens opened by `qwan inspect model <bank>`:
model overview, tensor table, tensor statistics/histogram, graph, and the
plain-text fallback used when stdout is not a terminal.

### 06 — Doctor and local HTTP server

Starts `qwan serve` on `127.0.0.1:8765` in the background, waits for the
socket, prints the server log, queries the local endpoints, and stops the
server on exit:

```sh
qwan serve --model compiled/tiny-story.qbin --host 127.0.0.1 --port 8765
curl -s http://127.0.0.1:8765/v1/health
curl -s http://127.0.0.1:8765/v1/models
curl -s -X POST http://127.0.0.1:8765/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"tiny-story","messages":[{"role":"user","content":"Hello"}]}'
```

Set `QWAN_DEMO_PORT` to use another loopback port. The bind is loopback-only;
no external service is contacted.

### 07 — Config and model registry

The script redirects `XDG_CONFIG_HOME`, `QWAN_HOME`, and `QWAN_MODELS_DIR`
into the demo directory, copies `examples/qwan.toml` into a throwaway project,
and edits only that copy:

```sh
qwan config path
qwan config list --show-origin
qwan config get train.epochs
qwan config set train.epochs 3 --project .
qwan config validate --project .
```

It then compiles two sample banks and exercises the local registry:

```sh
qwan models ls
qwan models import tiny-mlp.qbin --name tiny-mlp
qwan models info tiny-mlp
qwan models tag add tiny-mlp demo
qwan models export tiny-mlp exports/tiny-mlp
```

Trash and removal use the same registry root: `qwan models rm <name> --yes`
soft-deletes to trash, `qwan models trash list` inspects it, and
`qwan models trash restore <name>` brings it back.

## Sample model specs

All specs begin with `qms 2.0;` and declare `meta`, tensors, and a `graph`.
Compile any of them directly:

```sh
qwan compile examples/models/tiny-mlp.qms --out /tmp/tiny-mlp.qbin
```

- **`tiny-mlp.qms`** — `TinyMLP`: `linear(x, weight, bias)` with inline `f32`
  weights of shape `[4, 3]` and bias `[4]`. Smallest useful compile/inspect
  demo.
- **`tiny-classifier.qms`** — `TinyClassifier`: `linear → gelu → linear` with
  a `cross_entropy` training loss.
- **`tiny-embedder.qms`** — `TinyEmbedder`: byte-level tokenizer
  (`vocab_size = 268`, `merge_count = 0`), embedding lookup, RMSNorm, and
  output projection.
- **`demo-workspace/model.qms`** — `TinyStoryLM`: byte-level tokenizer,
  residual block, output head, `cross_entropy` loss, and a complete `train`
  block.

The specs use `zeros()`, `ones()`, or inline tensors so they compile without
any external weight files.

## Configuration samples

- **`qwan.toml`** — a standalone user config containing every supported
  section (`general`, `paths`, `runtime`, `compile`, `train`, `chat`, `serve`,
  `models`, `studio`, `telemetry`) with schema-valid values. Point at it with
  `QWAN_CONFIG=/path/to/examples/qwan.toml qwan config list`, or copy it to
  your user config location.
- **`demo-workspace/qwan.toml`** — project config in the style generated by
  `qwan init`, plus schema-compatible `[general]` and `[compile]` sections.
  Used by the demo workspace scripts.

Never edit the checked-in sample in place if you want to experiment; copy it
first, as `07-config-and-models.sh` does.

## Demo workspace

`examples/demo-workspace/` is a complete project:

```sh
cd examples/demo-workspace
qwan doctor
qwan compile model.qms --out compiled/tiny-story.qbin
qwan train model.qms --dataset data/train.txt --epochs 2 --batch-size 4 --no-tui
qwan chat --model compiled/tiny-story.qbin --plain --backend echo
```

Files: `model.qms` (spec), `qwan.toml` (project config), `data/train.txt`
(short story corpus), `data/prompts.jsonl` (sample prompts), and
`.gitignore` (ignores compiled banks, checkpoints, and local chat state).

## Playable casts

The `casts/` directory contains Asciinema v2 JSONL recordings. Play one with:

```sh
asciinema play examples/casts/01-splash-studio.cast
asciinema play examples/casts/02-compile-inspect.cast
asciinema play examples/casts/03-train-demo.cast
asciinema play examples/casts/04-chat-session.cast
asciinema play examples/casts/05-doctor-serve.cast
```

| Cast | Shows |
|---|---|
| `01-splash-studio.cast` | Splash screen, Studio home tabs, workspace discovery. |
| `02-compile-inspect.cast` | Compiling `tiny-mlp.qms`, model summary, tensor table. |
| `03-train-demo.cast` | Live trainer for `TinyStoryLM`, epoch metrics, checkpoints. |
| `04-chat-session.cast` | Chat banner, `/help`, streamed echo reply, `/stats`, `/temp`, `/clear`, `/save`, `/quit`. |
| `05-doctor-serve.cast` | `qwan doctor --plain`, compile, `qwan serve`, local `curl` requests. |

Each cast starts with a version 2 header (`width`, `height`, `timestamp`,
`title`, `env`) followed by `[time, "o", "text"]` events with monotonic
timestamps, ANSI color escapes, and `\r\n` line endings. They are scripted
illustrations and use the deterministic echo backend for chat/model replies.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `qwan: command not found` | Put the CLI entry point on `PATH`; confirm with `qwan --version`. |
| Server port already in use | Use another port: `QWAN_DEMO_PORT=8770 bash examples/06-doctor-and-serve.sh`. |
| Chat replies are labelled demo | That is expected with `--backend echo`; pass a trained/model bank and configure a local runtime to use real generation. |
| `config` or `models` subcommand differs | Run `qwan config --help` / `qwan models --help`; see the CLI reference for the documented contract. |
| TUI does not open over SSH/pipes | Use `--plain` for inspect/doctor output or run on a local interactive terminal. |

All scripts are safe to re-run: each starts by refreshing its own subdirectory
under `examples/.demo-run/`.
