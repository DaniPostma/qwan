# QWAN

### One file. One native runtime. Your model — fully local.

**QWAN** compiles a readable model spec, tokenizer, retrieval index, and training data into a single **`qbin` v2** bank, then runs it through a small C++17 runtime and a local-first `qwan` CLI and TUI. No hosted API, no downloaded model weights, and no external AI/inference dependencies.

![Version](https://img.shields.io/badge/version-2.0.0-blue)
![Status](https://img.shields.io/badge/status-swarm--built%20%C2%B7%20verification%20pending-orange)
![Core](https://img.shields.io/badge/core-C%2B%2B17%20%2B%20pthreads-informational)
![CLI](https://img.shields.io/badge/CLI-Python%203.11%2B%20%C2%B7%20Textual%20%2B%20Rich-informational)
![External AI deps](https://img.shields.io/badge/external%20AI%2Finference%20deps-none-success)

> **Status — preview, built in swarm waves.** The `qbin` v2 specification and the Run 1 C++17 engine source tree are in the repository; the Run 2 Python CLI, TUI, installer/packaging, examples, product docs, and site are landing in waves. The swarm did **not** compile, build, run, test, lint, or benchmark anything. End-to-end verification is a human/CI release gate. No published package or installer URL is claimed yet.

## Why QWAN

- **Single-artifact deployment.** Vocabulary, tokenizer tables, tensors, graph, BM25 index, and optional pattern/reasoning sections all live in one `.qbin` v2 file. A query needs the bank and the runtime — not the original dataset.
- **Native and inspectable.** The core is C++17 + pthreads only. File layout, checksums, IR ops, tokenizer rules, and the `.qms` language are specified down to the byte or algorithm in [`docs/spec/`](docs/spec/).
- **Local-first CLI.** One `qwan` command surface for scaffolding, compiling, training, querying, inspecting, benchmarking, packaging, and studio views — with a Textual/Rich TUI and plain-console fallbacks.
- **Deterministic by design.** Fixed section IDs, sorted tables, zero-padded alignment, explicit checksums, and canonical op semantics make builds reproducible modulo informational timestamps.
- **No external AI/inference dependencies.** No hosted model calls, no telemetry, no network-backed AI features, and no external inference runtime in the engine or CLI design.

## Status at a glance

| Surface | State in this snapshot | What it means |
| --- | --- | --- |
| `qbin` v2 format | Normative v2.0 spec + `include/qbin/`, `src/qbin/` sources | Inspectable; end-to-end build/validation is unverified |
| Tokenizer, compiler, runtime, training | C++17 sources under `src/` | Source landed in Run 1; swarm did not compile or test |
| `qwan` CLI, TUI, CLI studio | Preview, landing under `cli/src/` | Treat as product preview until installed and verified |
| Static studio | TypeScript/HTML under `studio/` | No checked-in build dependency; not browser-tested by swarm |
| Installers and packaging | Landing under `scripts/`, `packaging/`, root metadata | No Homebrew, Docker, Nix, PyPI, or public `curl` URL yet |
| CI/release workflows | Authored YAML in `.github/workflows/` | Not executed by the swarm; release gate remains open |

If a Run 2 directory is absent in your checkout, that wave has not landed yet. Exact CLI syntax and module contracts belong to the `cli-*.md` specifications in [`docs/spec/`](docs/spec/).

## 30-second quickstart

A human-run preview of the intended path. The C++ core commands come from the checked-in `Makefile`; CLI syntax follows the Run 2 command plan and should be confirmed with `qwan <command> --help` once the CLI lands.

```sh
# 1) Build the native core (C++17 compiler + pthreads; human-run)
make -j
./build/qwan-compile --help

# 2) Preview the qwan CLI workflow once CLI sources and packaging land
qwan init
qwan doctor
qwan compile model.qms --out model.qbin
qwan inspect model model.qbin
qwan chat --model model.qbin
```

New to the format? Start with the [qbin v2 specification](docs/spec/qbin-v2.md), then the [one-page architecture](docs/spec/architecture.md). Looking for copyable projects when they land? See [`examples/`](examples/) and the website source in [`site/`](site/).

## Install

**Channel status.** Packaging is a Run 2 deliverable. Until the corresponding files and public URLs are published by maintainers, the commands below describe the intended channels rather than claiming a downloadable release.

| Channel | Status | Notes |
| --- | --- | --- |
| **POSIX installer (`curl \| sh`)** | Landing in `scripts/install/` | No public installer URL is present in this snapshot. Once published, download and inspect the script before running it. |
| **Homebrew** | Planned, not published | Formula/tap metadata lands in packaging; no `brew install` target is claimed. |
| **Docker** | Planned, not published | No container image is claimed; packaging assets live under `packaging/`. |
| **Nix** | Planned, not published | No flake/derivation is checked in yet. |
| **pip / wheel** | Planned, not published | Root `pyproject.toml` is not present in this snapshot; after it lands, install from a checkout with `python -m pip install -e ".[dev]"`. |
| **From source** | Core build files present | Human-run: `make -j`, then `make install-sys PREFIX="$HOME/.local"`. |

The CLI targets **Python 3.11+** with **Textual** (interactive TUI) and **Rich** (console output and fallback). The engine requires only a **C++17 compiler and pthreads**. See [`docs/DEPENDENCY.md`](docs/DEPENDENCY.md) for embedding `libqwan` with pkg-config, CMake, or a direct linker line.

## Command tour

The `qwan` surface is organized around one local workflow. The table lists 25 command/view entries from the Run 2 plan; **preview status applies**, and the authoritative flags and exact subcommand spelling are in the CLI specs under [`docs/spec/`](docs/spec/).

| Entry | What it does |
| --- | --- |
| `qwan init` | Scaffold a local workspace, config, and starter model layout. |
| `qwan compile` | Compile a declarative `.qms` model into a `qbin` v2 bank. |
| `qwan train` | Run the local, non-TUI training loop and emit checkpoints/model data. |
| `qwan train` (TUI mode) | Drive and monitor local training in the interactive Textual dashboard. |
| `qwan chat` | Start a local query/chat session against a compiled bank. |
| `qwan inspect` | Summarize an artifact from the outside in. |
| `qwan inspect tensors` | Inspect tensor names, shapes, dtypes, layouts, and quantization metadata. |
| `qwan inspect model` | Inspect metadata, tokenizer fingerprint, graph, and retrieval index. |
| `qwan doctor` | Diagnose environment, toolchain, config, and artifact problems. |
| `qwan install` | Register/install local CLI assets and entry points. |
| `qwan update` | Update a local installation through the documented local/package path. |
| `qwan uninstall` | Remove installed assets without touching user model data. |
| `qwan serve` | Start the local runtime/bridge service for local apps and studio use. |
| `qwan bench` | Run local benchmarks and report only measured results. |
| `qwan config` | Read and write local CLI configuration. |
| `qwan models` | Inventory and manage locally available model banks. |
| `qwan pack` | Package a bank and related artifacts for transfer or release. |
| `qwan studio` | Open the CLI studio workbench. |
| `qwan studio graph` | View the executable graph and tensor relationships. |
| `qwan studio explorer` | Explore model, tokenizer, index, and artifact structure. |
| `qwan studio train` | Inspect and control local training from the studio. |
| `qwan studio settings` | Manage studio and CLI preferences and themes. |
| `qwan help` / `qwan --help` | Read shell help and per-command guidance; plain-text fallback included. |
| `qwan --version` | Print version and build information. |
| `qwan completions` | Generate or expose shell completion definitions. |

### TUI feature grid

The interactive layer is built around a shared design system rather than one-off screens. **Preview surface — source lands in Run 2 waves.**

| Area | What the TUI is designed to provide |
| --- | --- |
| **Design system** | Token-driven color, spacing, typography, widgets, layout, motion, input, themes, and glyph sets. |
| **Command shell** | Command palette, splash, contextual help, toasts, and structured error panels. |
| **Themes and glyphs** | Selectable themes plus capability-aware Unicode/ASCII glyph handling. |
| **Training view** | Live local training controls, progress, metrics, and logs without a hosted dashboard. |
| **Studio views** | Graph, explorer, train, and settings workspaces over the same local artifacts. |
| **Inspection** | Readable tensor/model/index views backed by the loader and inspector contracts. |
| **Graceful fallback** | Rich/plain console modes for CI, redirected output, and terminals without full TUI support. |
| **Completion and help** | Shell completion and contextual help tied to the real command registry. |
| **Local-only behavior** | No telemetry, no hosted model calls, and no network-backed AI features. |

### ASCII layout previews

These are **illustrative layouts, not captured output from a run**.

```text
$ qwan doctor
┌─ QWAN doctor ────────────────────────────────────────────┐
│ runtime       native core          ·  checked by inspection
│ compiler      build/qwan-compile   ·  human build step
│ artifact      model.qbin           ·  qbin v2
│ tokenizer     bank-provided        ·  no external vocab
│ network       not required         ·  local-only design
└──────────────────────────────────────────────────────────┘
```

```text
$ qwan train
┌─ QWAN · train ── model.qms ─────────────── step 120 / 400 ─┐
│ loss   ▁▂▃▄▅▆▇  3.184 → …                                  │
│ [Overview] [Tensors] [Graph] [Logs]                        │
│                                                            │
│  local loop   ·  checkpoint written  ·  qbin emit next      │
└────────────────────────────────────────────────────────────┘
```

```text
$ qwan studio graph
┌─ QWAN studio · graph ──────────────────────────────────────┐
│  input ──▶ embedding ──▶ rmsnorm ──▶ linear ──▶ output     │
│              │                         ▲                   │
│              └──── tensor [vocab, dim] ┘                   │
│  inspect node · attributes · tensor shape · index link      │
└────────────────────────────────────────────────────────────┘
```

## Architecture at a glance

```text
  .qms model spec        dataset + tokenizer config        patterns / reasoning
          │                          │                              │
          ▼                          ▼                              ▼
  frontend: parse/check ──▶ neural IR + passes ──▶ backend + qbin writer
                                                        │
                                                        ▼
                                        ┌───────────────────────────────┐
                                        │        model.qbin (v2)        │
                                        │ header · directory · strings   │
                                        │ tokenizer · tensors · graph    │
                                        │ BM25 index · optional layers   │
                                        │ footer + checksums             │
                                        └───────────────┬───────────────┘
                                                        │ mmap, zero-copy views
                                                        ▼
                     qwan-compile / qwan-run / libqwan / qwan CLI / studio bridge
                                                        │
                              tokenizer ─▶ retrieval ─▶ graph executor ─▶ output
                                                        │
                              local train loop ─▶ checkpoints ─▶ compiler
```

- **Compiler:** declarative `.qms` frontend → typed neural IR and deterministic passes → backend that lays out tensors, graph, and metadata into `qbin` v2.
- **Runtime:** validates and maps the bank, resolves dynamic shapes, runs dense/ops/attention kernels, and exposes read-only spans rather than copying the model.
- **Retrieval:** BM25 over block-encoded posting lists with skip lists and a doc-ID map; query tokens come from the model's own tokenizer.
- **Training:** a local training loop emits model data that re-enters the same compiler/writer path; it never mutates a loaded bank.
- **Interfaces:** `qwan-compile`, `qwan-run`, `libqwan`, the `qwan` CLI/TUI, and the static studio all work from the same artifacts.

Read [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the data flow and [`docs/spec/architecture.md`](docs/spec/architecture.md) for the one-page cross-agent contract.

## qbin v2 highlights

One model, one file, explicitly versioned and checksummed.

```text
[ 128-byte header ] [ section directory ] [ 64-byte aligned section payloads ] [ 64-byte footer ]
  magic QWBIN2         id, kind, offset,     Meta / Strings / Tokenizer /        magic QWFTR2
  flags, CRCs          size, checksums,      Tensors / Graph / Index /           end magic QEND2
                       alignment             Patterns / Reasoning                file CRC32C
```

- **Integrity everywhere:** header, directory, footer, whole-file, per-section CRC32C + CRC32, and per-tensor data checksums; bounds and overflow checks happen before dereferencing mapped memory.
- **Zero-copy reads:** strings, tensor payloads/scales/zero points, graph tables, and posting blocks are exposed as mapped spans; dequantization happens in kernels.
- **Rich tensors:** `f32`, `f16`, `i8`, `i4`, `i32`, and `u8`; per-tensor, per-channel, or per-group quantization with f32 scales and i32 zero points.
- **Explicit graph:** 23 canonical op codes with typed attributes and a topologically sorted, acyclic dataflow graph.
- **Self-contained tokenizer:** fixed specials, all 256 byte tokens, learned tokens, BPE merge ranks, and unigram Q16.16 scores in one shared vocabulary.
- **Built-in retrieval:** BM25 configuration, document table, content blob, sorted terms, block postings, skip lists, and external-ID map.
- **Optional semantic layers:** pattern tables, aliases, pins, cues, symbols, rules, evidence links, type schemas, and intent seeds.
- **Deterministic and strict:** sorted/unique tables, zero padding, explicit endianness, strict v2.0 validation, and a clear rejection path for legacy v1/v1.1 files pointing to the [migration guide](docs/spec/migration-v1-to-v2.md).

## Developer workflow

**Swarm rule:** agents do not compile, build, run, test, check, or lint during swarm passes. The following commands are documented for **humans and CI** once the corresponding sources, tests, and packaging metadata are present. None are claimed as executed here.

```sh
# Native core (human-run)
make -j                      # libqwan + qwan-compile + qwan-run
make test                    # tests/smoke.sh when present
make qbin                    # compile dataset -> compiled/qwan.qbin
make example                 # examples/embed.cpp when present
make install-sys PREFIX="$HOME/.local"
make uninstall-sys PREFIX="$HOME/.local"

# CMake alternative
cmake -S . -B build -DCMAKE_INSTALL_PREFIX="$HOME/.local"
cmake --build build -j
cmake --install build

# CLI checks (after root pyproject.toml lands)
python -m pip install -e ".[dev]"
ruff check cli/src
mypy cli/src
pytest -q
```

CI and release workflows are authored in [`.github/workflows/`](.github/workflows/) but were not executed by the swarm. Record actual commands and results in pull requests; do not turn expectations into performance or accuracy claims.

## Repository map

```text
include/qbin/          public qbin v2 / runtime headers
src/qbin/              format core, writer/reader, index, tensors, graph
src/tokenizer/         self-contained byte-level BPE + unigram tokenizer
src/compiler/          .qms frontend, neural IR + passes, qbin backend
src/runtime/           dense/ops/attention kernels, loader, scheduler
src/train/             local training loop and checkpoint bridge
studio/                static TypeScript/HTML workbench (no checked-in build deps)
cli/src/               Python qwan CLI: design, shell, commands, studio, platform
scripts/               POSIX installer and uninstaller (landing in Run 2)
packaging/             distribution metadata and assets (landing in Run 2)
examples/              runnable examples and embedding samples (landing in Run 2)
site/                  project website source (landing in Run 2)
docs/spec/             normative engine specs + CLI specs (cli-*.md)
docs/ARCHITECTURE.md   data flow, invariants, component map
docs/DEPENDENCY.md     embedding libqwan via pkg-config/CMake/direct link
docs/swarm/            path claims, coordination ledger, agent reports, QA
.github/               issue/PR templates, labels, CI/release workflow YAML
```

See [`docs/STRUCTURE.md`](docs/STRUCTURE.md) for the detailed tree and build targets.

## Docs and links

- **Engine specs:** [qbin v2](docs/spec/qbin-v2.md) · [Neural IR](docs/spec/neural-ir.md) · [model spec language](docs/spec/model-spec-language.md) · [tokenizer](docs/spec/tokenizer.md) · [architecture](docs/spec/architecture.md) · [v1 → v2 migration](docs/spec/migration-v1-to-v2.md)
- **CLI specs:** [`docs/spec/`](docs/spec/) — `cli-stack.md`, command specs, and studio/design specs as published
- **Product docs:** [`docs/`](docs/) · [architecture overview](docs/ARCHITECTURE.md) · [dependency guide](docs/DEPENDENCY.md) · [structure](docs/STRUCTURE.md)
- **Examples and site:** [`examples/`](examples/) · [`site/`](site/)
- **Project direction:** [ROADMAP.md](ROADMAP.md) · [CHANGELOG.md](CHANGELOG.md) · [support](SUPPORT.md)
- **Swarm record:** [claims](docs/swarm/claims.md) · [coordination](docs/swarm/coordination.md) · [reports](docs/swarm/)

## Contributing, security, and license

- **Contributing:** read [`CONTRIBUTING.md`](CONTRIBUTING.md) before opening a PR. Respect active path claims during swarm work, keep external AI/inference dependencies out, do not commit build artifacts, and report verification honestly. Community standards are in [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).
- **Security:** do **not** open a public issue for vulnerabilities. Follow [`SECURITY.md`](SECURITY.md) and use GitHub's private vulnerability reporting flow. In scope includes `qbin` parser/runtime memory safety, CLI/installer path handling, shell injection, and packaging supply-chain issues.
- **License:** no `LICENSE` file is present in this snapshot and licensing terms have not yet been declared. Do not assume redistribution rights until the maintainers add a license; this section will link it when it lands.

## FAQ

**Is QWAN a wrapper around an external model or inference service?**
No. QWAN has no external AI/inference dependencies, hosted model calls, or downloaded model weights in its design. The model is a local `qbin` v2 bank executed by the in-repo native runtime.

**Does it need the original dataset or a network connection at query time?**
No. Tokenizer tables, tensors, graph, and retrieval index live inside the `.qbin`; the dataset is compile-time input. Runtime execution is local.

**Is QWAN ready for production?**
Not claimed. This is a swarm-built preview: the engine source and format spec are in-tree, the CLI product is landing in waves, and end-to-end build/test verification is still a release gate.

**Can I open a legacy v1 `.qbin`?**
No. `qbin` v2 is a new format and is not wire-compatible with v1/v1.1. Readers reject legacy files with a migration pointer; see the [migration guide](docs/spec/migration-v1-to-v2.md).

**Why can't I `pip install qwan` or run a `curl | sh` install yet?**
Packaging and public distribution URLs are not present in this snapshot. The installer, Homebrew, Docker, Nix, and pip/wheel entries above are documented targets, not published downloads.

**Does the runtime require a GPU?**
The core is written for C++17 and pthreads only. No GPU requirement or performance claim is made here; measure with `qwan bench` or the native tools on your own hardware.
