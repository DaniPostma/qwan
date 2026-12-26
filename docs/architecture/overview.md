# QWAN Architecture Overview

This is the product-level tour of how QWAN fits together: the user-facing CLI
and studio, the declarative model pipeline, the runtime, training, and the
portable qbin v2 artifact. It complements the existing engine notes in
[`ARCHITECTURE.md`](../ARCHITECTURE.md), the module/dependency contracts in
[`DEPENDENCY.md`](../DEPENDENCY.md) and [`STRUCTURE.md`](../STRUCTURE.md), and
the authoritative specifications under [`docs/spec/`](../spec/architecture.md).

> **Status.** Run 1 landed the C++17 engine sources and normative specs; Run 2
> landed the Python CLI/TUI, packaging, and docs. The swarm did not compile,
> build, run, or test any of these paths. This overview describes the intended
> product architecture; the specs are authoritative for exact semantics.

## Design in one paragraph

QWAN is **self-based**: tokenizer, model representation, compiler, runtime,
training loop, and studio are all implemented in this repository. There is no
external AI service, hosted inference API, downloaded third-party model, or
third-party inference runtime in the design or default workflow. Everything
needed to tokenize, compile, execute, train, and inspect a model lives in a
single **qbin v2** `.qbin` bank or in local source files that compile into one.

## Layered view

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ User surfaces                                                           │
│  qwan CLI (Python 3.11+, Textual TUI + Rich/plain fallback)             │
│  studio/ (static TypeScript/HTML workbench; graph/explorer/train/views) │
└───────────────┬───────────────────────────────────────────┬─────────────┘
                │ processes / local HTTP / stdio bridge     │ compiler bridge
                ▼                                           ▼
┌───────────────────────────────┐            ┌─────────────────────────────┐
│ Native entry points (C++17)   │            │ Python command modules      │
│  qwan-compile                 │            │  init, compile, train, chat │
│  qwan-run                     │            │  inspect, serve, bench, …   │
│  libqwan.a                    │            │  config, models, pack,      │
│                               │            │  install/update/uninstall   │
└───────┬───────────────────────┘            └──────────────┬──────────────┘
        │                                                   │
        ▼                                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Engine core (C++17 + pthreads, no third-party AI deps)                  │
│  compiler frontend → neural IR (ops 1–23) → backend/passes              │
│  tokenizer (byte-level BPE/unigram, sections 16–19)                     │
│  qbin format core, deterministic writer/reader, validation              │
│  runtime loader/mmaps, scheduler/memory planner, dense/ops/attention    │
│  training loop, objectives, optimizer, schedules, checkpoints           │
└─────────────────────────────────────────────────────────────────────────┘
        │ reads/writes
        ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Portable artifact: qbin v2 (.qbin)                                      │
│  Meta · StringPool · Tokenizer · Tensors · Graph · Index · Patterns ·   │
│  optional Reasoning tables; CRC32C + CRC32 integrity at every level     │
└─────────────────────────────────────────────────────────────────────────┘
```

## Data and control flows

### 1. Authoring → compilation

```text
local dataset / local tensor files
            \
             +--> tokenizer trainer --> sections 16–19 (vocab/merges/scores)
             |                                \
             +--> BM25 index builder --------> sections 64–70
             |                                \
model.qms ──> compiler frontend (parse/validate/imports, QMS diagnostics)
             → neural IR lower/verify/fold/fuse (ops 1–23)
             → backend layout (strings/alignment/checksums)
             → deterministic qbin v2 writer ──> out/model.qbin + optional manifest
```

- `.qms` is the human-authored source of truth; see
  [`spec/model-spec-language.md`](../spec/model-spec-language.md).
- The compiler has a frontend, IR, and backend; see
  [`ARCHITECTURE.md`](../ARCHITECTURE.md) and
  [`spec/neural-ir.md`](../spec/neural-ir.md).
- Output is written atomically only after validation; a failed compile does
  not clobber an existing file. The output is a complete, self-contained
  `.qbin` that needs no dataset at query time.
- **Implementation note:** the Run 1 C++ frontend uses a native dialect that
  differs from the A01 `.qms` surface grammar in the spec. The spec remains
  authoritative and reconciliation is tracked in the Run 2 integration notes
  ([`docs/swarm/coordination.md`](../swarm/coordination.md)). Validate specs
  with `qwan compile --check`.

### 2. Runtime inference and querying

```text
model.qbin ──> Loader (mmap read-only, validate header/directory/footer/
               sections/checksums/strings/meta/tokenizer/tensors/graph/index)
            → RuntimeModel (zero-copy spans for strings/tensors/graph/index)
            → GraphExecutor (schedule + memory plan + arena + kernels)
            → outputs / chat tokens / embeddings / retrieval results
```

- The loader and executor are read-only consumers of qbin v2; they never
  modify the loaded bank.
- `qwan-run` is the native runtime/bridge executable; the Python CLI (`qwan
  chat`, `qwan serve`, `qwan inspect`) and studio reach the same runtime
  through local process or local HTTP/stdio bridges.
- `qwan serve` wraps a local inspection/tokenizer/runtime adapter in HTTP
  routes (`/health`, `/v1/models`, `/v1/info`, `/v1/generate`, `/v1/compile`,
  `/v1/tokenize`, `/metrics`, `/openapi.json`); it binds loopback by default
  and makes no upstream calls. See
  [Serving guide](../guides/serving.md) and
  [API reference](../api-reference.md#http-api).

### 3. Training and checkpoints

```text
model.qms train plan + local token records
            → training loop (MLM or causal objective)
            → forward/backward hooks on float parameters
            → optimizer (SGD/AdamW) + LR schedule + grad accumulation
            → deterministic checkpoints (qbin-v2-layout, sections 256–259)
            → new model data emitted through the compile/writer path
```

- Training consumes local data only, is seed-deterministic, and never mutates
  a loaded `.qbin`. Quantized `i8`/`i4` tensors are not trainable in v2.0. See
  [Training guide](../guides/training.md) and
  [`spec/neural-ir.md`](../spec/neural-ir.md) for backward semantics.
- QWAN training is local CPU code; there is no hosted trainer or distributed
  cluster support in the documented design.

### 4. Inspection, benchmarking, and packaging

- `qwan inspect` reads the qbin container directly (with checksum verification
  by default) to show metadata, strings, sections, tokenizer, tensors, graph,
  and index details. See [Inspecting guide](../guides/inspecting.md).
- `qwan bench` runs measured workloads on the local runtime/compiler and
  records reproducible reports (`qwan-bench-v1`). There are no published
  performance claims. See [Benchmarking guide](../guides/benchmarking.md).
- `qwan pack` creates an offline redistribution bundle (bank + manifest +
  checksums + included docs/licenses). See [Publishing guide](../guides/publishing.md).
- `qwan models` keeps a local model registry; it never downloads remote models.

### 5. Studio

`studio/` is a static TypeScript/HTML workbench with graph, explorer, train,
and settings views. It communicates with local compilation through the
compiler bridge (`studio/src/compiler-bridge/`): a versioned NDJSON/SSE
protocol (`PROTOCOL_VERSION = 1`) over an HTTP bridge, a stdio WebSocket
bridge, or an in-process **preview** transport that never claims to run the
native compiler. `qwan studio` launches/serves the workbench locally. See
[API reference](../api-reference.md#studio-compiler-bridge-protocol) and
[Projects guide](../guides/projects.md#studio).

## Module map

### Native engine (Run 1, `include/qbin/`, `src/`)

| Area | Paths | Responsibility |
| --- | --- | --- |
| Format core | `include/qbin/`, `src/qbin/format/` | Constants, on-disk record layouts, header/footer/directory, varints, CRCs, versions, status |
| Writer/reader | `src/qbin/io/` | Deterministic qbin v2 serialization and validated loading |
| Index layer | `src/qbin/index/` | BM25 config, docs/content, terms, postings, skip lists, doc map |
| Tensor store | `src/qbin/tensors/` | Tensor directory/data layouts, quantization metadata |
| Graph store | `src/qbin/graph/` | Graph meta/nodes/edges/attributes/data |
| Tokenizer | `src/tokenizer/` | Byte-level BPE/unigram trainer, encode/decode, normalization |
| Compiler frontend | `src/compiler/frontend/` | `.qms` parsing, imports, validation, diagnostics |
| Compiler IR | `src/compiler/ir/` | Neural IR ops 1–23, type/shape checks, folding/fusion, backward rules |
| Compiler backend | `src/compiler/backend/` | Layout and emission into qbin v2 sections |
| Runtime dense/ops/attention | `src/runtime/{dense,ops,attention}/` | Native kernels for the canonical ops |
| Runtime loader/scheduler | `src/runtime/loader/` | Mmap loader, validation, memory planner, schedule, GraphExecutor |
| Training | `src/train/` | Objectives, optimizer, schedules, accumulation, loop, checkpoint bridge |
| Studio (Run 1) | `studio/src/` | Design system, views, compiler bridge protocol/transports |

The public embedding surface is `include/qbin/` + `libqwan.a`; see
[`DEPENDENCY.md`](../DEPENDENCY.md) and the
[API reference](../api-reference.md#c-api-libqwan).

### Python CLI/TUI (Run 2, `cli/src/`)

| Area | Paths | Responsibility |
| --- | --- | --- |
| Entry/integration | `cli/src/qwan_cli/` | Console entry `qwan = qwan_cli.main:main` |
| Shell/design | `cli/src/design/`, `cli/src/shell/` | Themes, glyphs, input/motion, palette, help, errors, completions, toasts |
| Commands | `cli/src/commands/{init,compile,train,chat,inspect,serve,bench,config,models,pack,install,update,uninstall,doctor,studio}/` | Command implementations and UIs |
| CLI studio | `cli/src/studio/` | Explorer/graph/train views, settings, adapter layer |
| Platform | `cli/src/platform/` | Cross-platform path/process/terminal helpers |

TUI stack: Python 3.11+, **Textual** for interactive screens, **Rich** for
console formatting and non-TUI/plain fallbacks. TUI screens never gate core
commands; `--plain`, `--no-tui`, `--non-interactive`, non-TTY detection, and
`QWAN_NO_TUI` select non-interactive paths.

### Repository-level assets

| Path | Responsibility |
| --- | --- |
| `scripts/install/`, `scripts/uninstall/` | Repository install/uninstall scripts |
| `packaging/` | Distribution/packaging assets |
| `examples/` | Usage/embedding examples |
| `tests/` | Smoke/end-to-end tests (to be run outside swarm passes) |
| `site/` | Project website |
| `docs/` | Product docs (`guides/`, this overview, FAQ, comparisons, migration, API, CLI reference) and specs (`docs/spec/`) |

See [`STRUCTURE.md`](../STRUCTURE.md) for the full tree and build targets, and
[`ROADMAP.md`](../../ROADMAP.md) for release gates.

## Key contracts and invariants

1. **Self-contained artifact.** A `.qbin` bank contains everything needed for
   inference: tokenizer tables, tensors, graph, index, and optional pattern
   tables. No dataset path, network call, or external model process is needed
   at query time.
2. **Determinism.** Given the same inputs and explicit options, qbin v2
   ordering, padding, and bytes are deterministic (modulo the informational
   `created_unix` field). Training randomness is seeded and deterministic.
   Benchmark reproducibility comes from recorded host/build/model details.
3. **Integrity.** Header, directory, footer, file, and sections carry CRC32C
   (and CRC32 per section) checked on load/validation; corrupt or legacy v1
   files are rejected, not guessed around.
4. **Read-only model loading.** Runtime/serving/chat never mutate a loaded
   `.qbin`. New artifacts are produced only through writer/compile/pack paths
   with atomic replacement.
5. **Local-only security posture.** Default loopback bind for `serve`, optional
   local shared bearer token only (`--token` / `QWAN_SERVE_TOKEN`), no telemetry, no remote model
   downloads, no hosted AI dependencies. See [`SECURITY.md`](../../SECURITY.md).
6. **Honest documentation.** Where the system has not been built/run/tested,
   docs say so; commands and schemas are presented as the documented contract
   until verified.

## Specifications and deeper reading

- [`spec/architecture.md`](../spec/architecture.md) — one-page map across specs.
- [`spec/qbin-v2.md`](../spec/qbin-v2.md) — byte-level container format.
- [`spec/neural-ir.md`](../spec/neural-ir.md) — ops, attributes, execution,
  backward rules.
- [`spec/model-spec-language.md`](../spec/model-spec-language.md) — `.qms`
  grammar and diagnostics.
- [`spec/tokenizer.md`](../spec/tokenizer.md) — tokenizer algorithms and IDs.
- [`spec/migration-v1-to-v2.md`](../spec/migration-v1-to-v2.md) — legacy v1/v1.1
  details and migration procedures.
- [`ARCHITECTURE.md`](../ARCHITECTURE.md) — existing engine architecture note.
- [`DEPENDENCY.md`](../DEPENDENCY.md) — embedding/install contract.
- [`STRUCTURE.md`](../STRUCTURE.md) — repository tree and build targets.
- [qbin v2 overview](../qbin-v2-overview.md) — format at a glance.
- [API reference](../api-reference.md) — HTTP, C++, Python adapters, studio
  bridge protocol.
- [CLI reference](../cli-reference.md) — full command/flag manual.
