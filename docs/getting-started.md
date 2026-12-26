# Getting Started

This walkthrough takes you from a clean checkout to a compiled `.qbin` model,
a local chat session, and an inspection report. QWAN is fully local: no
account, no API key, no model download, and no external AI service is needed.

> **Before you begin:** install the tools first. See
> [Installation](installation.md) for the supported methods (Python CLI via
> pip/pipx or the repository UI, the C++ core via `make`/CMake, or the
> install script). The native C++ build and CLI packaging were authored in the
> swarm without being compiled or run end-to-end; if a build step fails, see
> [Troubleshooting](guides/troubleshooting.md).

## Prerequisites

| Component | Requirement |
| --- | --- |
| `qwan` CLI | Python 3.11 or newer; Textual + Rich for interactive UI |
| Native core (`qwan-compile`, `qwan-run`, `libqwan.a`) | C++17 compiler, pthreads, GNU make or CMake ≥ 3.16 |
| Disk/OS | Local filesystem with read/write access to your project directory; CPU execution only |

No GPU, third-party inference runtime, or network connection is required to
compile or run a model. Network access is only relevant if you choose a Python
package index to install the CLI's declared Python dependencies.

## Verify your installation

```sh
qwan --version
qwan doctor
```

`qwan --version` prints the CLI and detected engine versions. `qwan doctor`
checks Python, required packages, the native binaries, config paths, and write
permissions. Add `--json` for machine-readable output.

## 1. Create a project

```sh
qwan init hello-qwan --template language-model
cd hello-qwan
```

`qwan init` (alias `qwan new`) scaffolds a project directory with:

- `model.qms` — a declarative QWAN model spec you can edit.
- `data/` — a place for your local corpus (`train.bin`, `val.bin`, or text).
- `out/` — generated checkpoints and build outputs (ignored by git).
- `.qwan/` — local project state (ignored).
- `qwan.toml` — project configuration (compiler, runtime, training, UI).

Available templates are `language-model`, `classifier`, `embedding`, and
`blank`. Use `qwan init --list-templates` to see their descriptions. See
[Projects](guides/projects.md) for layout details.

## 2. Put data in the project

Training and retrieval data stays on your machine. QWAN supports local
datasets in the formats described in the [Training guide](guides/training.md)
and the [Compiling guide](guides/compiling.md): UTF-8 text corpora, tokenized
records, and the dataset layouts defined by `.qms` `train` blocks.

## 3. Compile a qbin v2 bank

```sh
qwan compile model.qms --out out/hello.qbin
```

`qwan compile` drives the native compiler (`qwan-compile`): the frontend
parses and validates the spec, the Neural IR lowers and transforms it, and the
backend writes a single `qbin` v2 container with checksums. The CLI reports
diagnostics with stable codes (`QMSxxxx`) and writes output atomically.

If you only want to validate a spec without writing a file:

```sh
qwan compile model.qms --check
```

For the engine executable directly:

```sh
qwan-compile --dataset dataset --out compiled/qwan.qbin
```

See [Compiling](guides/compiling.md) for flags, diagnostics, quantization, and
reproducible builds.

## 4. Train (optional)

```sh
qwan train model.qms --dataset data/train.bin --epochs 3 --batch-size 8
```

Training runs locally in the training stack and writes checkpoints through the
same format/writer path. Training never mutates a loaded `.qbin`; a trained
model is compiled into a new bank. Interactive training UI:

```sh
qwan train model.qms --tui
```

See [Training](guides/training.md) for optimizer options, objective kinds,
checkpoints, and resuming.

## 5. Inspect the artifact

```sh
qwan inspect model out/hello.qbin
qwan inspect tensors out/hello.qbin
```

Inspection validates the container and reports versions, flags, checksums,
section table, metadata, tokenizer summary, tensor names/shapes/dtypes/quant
schemes, graph nodes/edges, and index statistics. See
[Inspecting](guides/inspecting.md) for every view and flag.

## 6. Chat locally

```sh
qwan chat out/hello.qbin
```

The chat REPL reads local prompts, renders responses in the terminal (Textual
TUI by default on a TTY, Rich/plain otherwise), and keeps session state
locally. One-shot mode:

```sh
qwan chat out/hello.qbin --prompt "Summarize the project."
```

See [Chat](guides/chat.md) for modes, sessions, context limits, and scripting.

## 7. Serve locally (optional)

```sh
qwan serve out/hello.qbin --host 127.0.0.1 --port 8080
```

This exposes the same local runtime over HTTP for local tools. It binds to
loopback by default and has no telemetry or hosted features. See
[Serving](guides/serving.md) and the [API reference](api-reference.md).

## 8. Explore in the studio (optional)

```sh
qwan studio out/hello.qbin
```

`qwan studio` opens the rebuilt studio: a static TypeScript/HTML workbench
with graph, explorer, train, and settings views backed by the local bridge.
See [Projects](guides/projects.md) and the [Architecture overview](architecture/overview.md).

## What to read next

- [CLI reference](cli-reference.md) — all commands, flags, environment variables,
  and exit codes.
- [Compiling](guides/compiling.md) · [Training](guides/training.md) ·
  [Chat](guides/chat.md) · [Serving](guides/serving.md) ·
  [Benchmarking](guides/benchmarking.md) · [Publishing](guides/publishing.md).
- [FAQ](faq.md) and [Troubleshooting](guides/troubleshooting.md).
