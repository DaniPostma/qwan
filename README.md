# QWAN

### The neural retrieval engine for the post-cloud era.

**One file. Your machine. A model that learns your world in seconds.**

**RBNN — Retrieval-Based Neural Network.** QWAN is building a new kind of AI system: a local-first retrieval-based neural network that compiles language, knowledge, reasoning, adaptation, and tools into a single `qbin` artifact and runs it directly on hardware you already own.

The RBNN thesis is deliberately audacious: combine a tiny neural core, a live neural retrieval index, latent + scratchpad reasoning, seconds-scale instant-training adapters, and tool use to pursue frontier-level intelligence without frontier-level compute — locally, on the worst laptop you can find, at hundreds to thousands of tokens per second. There is nothing else architected quite like this.

No rented intelligence. No third-party AI stack. No model trapped behind someone else's API. Just a file, a native runtime, and a machine sitting in front of you.

> **What makes it an RBNN?** Knowledge lives in a retrieval index instead of being frozen into giant weights. A small neural core reasons over what it retrieves, adapts in seconds, and calls tools when action beats memory. Intelligence becomes a system — memory + reasoning + adaptation + action — not just a parameter count.

### The RBNN bet — nothing like this exists yet

RBNN is not "an LLM with RAG bolted on." It is not a frozen foundation model waiting for a datacenter, and it is not a static search index pretending to think. It is a new architecture class: a **Retrieval-Based Neural Network** where memory, reasoning, adaptation, and tool use are designed as one local engine.

The long-term target is deliberately extreme:

- **Surpass the practical intelligence of the best cloud AI systems** — including frontier models from Anthropic/Claude, OpenAI, and Google — not by copying their compute-heavy path, but by inventing a better one.
- **Run fully locally on the worst hardware you can find** — a cheap 2019 laptop, integrated graphics or no GPU, a few gigabytes of RAM, an ordinary consumer CPU.
- **Generate hundreds to thousands of tokens per second** on that hardware, not one lab benchmark on a cluster.
- **Learn your world in seconds** — retrieve the right knowledge, adapt immediately, and keep improving without a datacenter training run.

That is the bet: intelligence does not have to be a bigger model behind someone else's API. It can be a retrieval-based neural system you own, inspect, train, and run anywhere. QWAN is the attempt to build it.

We believe the next generation of AI will not be a tab in someone else's cloud. It will be a file you own.

![Version](https://img.shields.io/badge/version-3.0--dev-blue)
![Status](https://img.shields.io/badge/status-architecture%20landed%20%C2%B7%20verification%20pending-orange)
![Core](https://img.shields.io/badge/core-C%2B%2B17%20%2B%20pthreads-informational)
![CLI](https://img.shields.io/badge/CLI-Python%203.10%2B%20%C2%B7%20Textual%20%2B%20Rich-informational)
![External AI deps](https://img.shields.io/badge/external%20AI%20%2F%20inference%20deps-none-success)

> **Build status — Run 3 architecture is in the tree; compiled verification is still ahead.**
> The QWAN swarm has landed the qbin v3 format, compiler v2, performance stack, instant-training stack, reasoning engine, scraping and retrieval pipeline, 1,110-knob settings schema, and rebuilt Studio. The swarm intentionally did **not** compile, build, run, test, lint, or benchmark anything. This is a deep engineering preview — not a production release, and not a claim of measured performance or model quality yet.

---

## The thesis

The AI industry has spent years making models bigger and putting them farther away from the people who use them.

We think the opposite direction is more interesting.

### 1. Intelligence should run on a $100 laptop.

The wall is not compute. It is memory bandwidth.

```text
tok/s = bandwidth / (active_params × bits_per_param / 8)
```

At **40 GB/s** and **4 bits per parameter**, a model can read about **40 MB of active weights per token**. That is the entire budget for **1,000 tokens per second** on a cheap 2019 laptop.

QWAN is built around that constraint:

- active parameters capped around **≤80M at 4-bit** (or fewer active parameters with sparse/MoE routing)
- mixed int2/int3/int4/int8/block-fp quantization
- paged, compressed, prefix-shared KV cache
- speculative decoding and early-exit heads
- continuous batching for **30k tokens/second aggregate**
- fused kernels, AVX2/NEON paths, and an iGPU offload path with CPU fallback
- retrieval that keeps knowledge in an index instead of forcing it into weights

The target is not a smaller imitation of a cloud model. It is a different machine.

### 2. Knowledge should be retrieved, not frozen.

A model should not need hours of retraining to learn a document, a codebase, or your company's world.

QWAN combines:

- **a small base model** that understands language and structure
- **retrieval** that stores knowledge in a qbin-backed hybrid lexical + neural index
- **seconds-scale adaptation** — adapters, fast weights, one-pass knowledge compilation, online learning, few-shot steps, and tiny-model distillation
- **a scraping → corpus → index → adaptation pipeline** that turns raw files and pages into usable local knowledge

And we are honest about the boundary: whether every workload reaches "LLM quality" through seconds-scale adaptation is a **research question**, not a marketing promise. Our job is to build the infrastructure that makes the answer testable.

### 3. Models should think, not just autocomplete.

A local model still deserves a mind.

QWAN ships architecture for:

- **latent reasoning** — thinking in vector space, not just emitting more tokens
- **scratchpad / chain-of-thought modes** — fast, think, agentic, creative
- **personality** — traits, tone, voice, verbosity, and style conditioning
- **tool use** — file, shell, HTTP, and local corpus tools with policy and validation
- **trace caching** — reuse, replay, distill, and turn reasoning traces into training data

We are building a **neural retrieval engine**: part model, part memory, part reasoning system, part personal computer for intelligence.

---

## What is in the repository

Run 3 added the full system blueprint and implementation layers:

| Layer | What landed |
| --- | --- |
| **Performance stack** | Budget math for the $100 laptop, technique composition matrix, measurement spec, quantization, MoE routing, KV cache engine, speculative decoding, early exit, continuous batching scheduler, fused SIMD kernels, iGPU offload abstraction, C++ performance contracts |
| **Instant training** | Training thesis and methods spec, fast weights / test-time training, LoRA-style adapters, one-pass knowledge compilation, online adaptation, sub-second optimizers, few-shot / one-shot learning, distillation, instant-train orchestrator |
| **Reasoning** | Latent reasoning engine, CoT scratchpad and modes, personality engine, tool-use registry and planner, reasoning trace cache and training pipeline |
| **qbin v3 + compiler** | qbin v3 binary spec, tensor store v3, graph/kernel store, adapter and checkpoint format, compiler frontend v2, graph IR + passes, deterministic qbin v3 backend and budget report |
| **Data engine** | Source-agnostic crawling framework, HTTP/HTML/PDF/DOCX fetching and cleaning, corpus pipeline, hybrid retrieval index, RAG wiring, incremental ingestion |
| **Settings + Studio** | 1,110-knob JSON Schema and `qwan.json` spec, project wizard, searchable settings browser, rebuilt Studio shell, project home view, settings view, first-run onboarding |
| **CLI product layer** | `qwan` composition root, packaging metadata, all command modules, Textual/Rich UI with plain fallbacks, installer and uninstaller scripts |

The current tree is the most complete expression of the thesis: **qbin v3 + compiler v2 + runtime performance stack + instant adaptation + reasoning + retrieval + Studio.**

---

## The math behind the machine

The target hardware is a **~$100 2019 laptop**:

- dual-core i3 / Ryzen 3, AVX2, no AVX-512
- Intel UHD 620 / AMD Vega 8 integrated graphics
- 4–8 GB shared RAM
- 30–40 GB/s memory bandwidth — the wall
- thermal throttling, battery limits, no dedicated VRAM

```text
40 GB/s ÷ 40 MB per token  = 1,000 tokens/second
40 MB at 4 bits/param      ≈ 80M active parameters
```

Everything in QWAN is designed around spending that **40 MB/token** budget deliberately:

```text
┌──────────────────────────────────────────────────────────────┐
│                     ONE TOKEN FORWARD PASS                   │
├──────────────────────────────────────────────────────────────┤
│ small active weights  +  compressed KV cache                 │
│ + router-selected experts  +  early-exit depth               │
│ + speculative verification batch  +  fused kernels           │
└──────────────────────────────────────────────────────────────┘
```

Full budget, composition rules, measurement methodology, and acceptance gates live in [`docs/spec/perf-budget.md`](docs/spec/perf-budget.md), [`docs/spec/perf-stack.md`](docs/spec/perf-stack.md), and [`docs/spec/perf-measure.md`](docs/spec/perf-measure.md).

---

## Architecture at a glance

```text
        model spec · settings · corpus · traces
                         │
                         ▼
              ┌─────────────────────┐
              │   compiler v2       │
              │ parse · IR · passes │
              │ MoE · sparsity      │
              │ fusion · quant plan │
              └──────────┬──────────┘
                         ▼
              ┌─────────────────────┐
              │      qbin v3        │
              │ tensors · graph     │
              │ adapters · caches   │
              │ kernels · traces    │
              │ retrieval index     │
              └──────────┬──────────┘
                         ▼
     ┌───────────────────────────────────────────────┐
     │            local runtime + reasoning          │
     │ quant · MoE · KV · spec decode · early exit   │
     │ scheduler · fused kernels · latent reasoning  │
     │ personality · tools · retrieval · adaptation  │
     └───────────────────┬───────────────────────────┘
                         ▼
              qwan CLI · Studio · local API
```

Read the full architecture in [`docs/architecture/overview.md`](docs/architecture/overview.md) and the product docs in [`docs/index.md`](docs/index.md).

---

## qbin v3: one file, the whole system

`qbin` v3 is the native container for a QWAN brain. It extends the v2 format with sections for:

- int2 / int3 / int4 / int8 / block-fp tensors with per-group scales
- sparse tensor blocks and MoE expert tables
- adapters, fast weights, and instant-train checkpoints
- KV cache snapshots and prefix sharing
- reasoning traces and replay data
- fused-kernel descriptors, op registry, and iGPU offload metadata
- retrieval indexes and corpus metadata
- integrity checksums, signing hooks, and deterministic layout

The file is designed for **mmap-first, zero-copy, streaming reads** — the runtime should never need to load the whole model into RAM just to run a token.

Normative spec: [`docs/spec/qbin-v3.md`](docs/spec/qbin-v3.md). Previous format: [`docs/spec/qbin-v2.md`](docs/spec/qbin-v2.md).

---

## Instant training: seconds, not weeks

We are not trying to pretrain a giant model on a laptop.

We are building the stack for **seconds-scale adaptation**:

- **Fast weights** — ephemeral weights updated during inference
- **Adapters** — low-rank deltas trained in seconds and stacked or merged
- **One-pass compilation** — train on a document or corpus in one pass
- **Online adaptation** — replay, EWC-lite, snapshots, rollback
- **Few-shot / one-shot** — prototype memory and fast adaptation steps
- **Distillation** — compress traces and teacher signals into tiny active models
- **Orchestration** — choose adapter vs fast-weight vs retrieval vs distill under a time budget

The honest framing is in [`docs/spec/training-thesis.md`](docs/spec/training-thesis.md): base language + retrieval + adaptation + reasoning, with infrastructure shipped and research hypotheses clearly marked.

---

## The product surface

QWAN is not just a library. It is a local AI workbench.

```sh
qwan init                 # create a project filetree and qwan.json
qwan compile model.qms    # compile a model spec into qbin v3
qwan inspect model.qbin   # inspect graph, tensors, metadata, indexes
qwan train                # run or monitor local adaptation
qwan chat                 # talk to a local model
qwan serve                # local HTTP API for apps and Studio
qwan bench                # measure on your hardware
qwan config               # read/write the 1,110-knob settings file
qwan studio               # open the Studio workbench
qwan studio settings      # browse, search, and edit settings
qwan studio train         # live training and adaptation view
qwan studio explorer      # inspect model and graph internals
```

The CLI has a shared design system, command palette, themes, keybindings, structured errors, help/completions, and plain-console fallbacks for CI and redirected output.

### 1,110 knobs. Because serious systems are configurable.

A first-open QWAN project is a real filetree:

```text
my-project/
├── qwan.json        # 1,110 schema-defined knobs, presets, and profiles
├── corpus/          # documents and scraped knowledge
├── models/          # qbin models
├── adapters/        # adapters and checkpoints
├── traces/          # reasoning traces
├── indexes/         # retrieval indexes
└── logs/            # local logs and runs
```

Settings are schema-driven, searchable, validatable, profile-aware, and importable/exportable. See [`schema/qwan.schema.json`](schema/qwan.schema.json) and [`docs/spec/settings.md`](docs/spec/settings.md).

Studio is designed to feel like software from Anthropic, NVIDIA, or Google: clean, dense when needed, legible, keyboard-first, and intentional on every screen. No default TUI. See [`docs/assets/README.md`](docs/assets/README.md) for visual direction and screen mockups.

---

## Status at a glance

| Surface | State |
| --- | --- |
| qbin v3 spec + tensor/graph/adapter/checkpoint implementations | Source landed; not compiled or tested by the swarm |
| Compiler frontend v2, IR/passes v2, backend v3 | Source landed; not compiled or tested by the swarm |
| Performance runtime stack | Source landed; analytical bandwidth budgets documented; no benchmark run yet |
| Instant-training stack | Source landed; infrastructure vs research hypotheses documented |
| Reasoning, personality, tools, trace cache | Source landed; not compiled or tested by the swarm |
| Scraping, corpus, retrieval index, RAG wiring | Source landed; not compiled or tested by the swarm |
| 1,110-knob schema + settings spec | Landed; schema/loader reconciliation and CI validation still open |
| CLI, packaging, installer/uninstaller | Source landed; no published package or installer URL yet |
| Studio + onboarding + project/settings views | Source landed; not run or visually verified in a terminal yet |

**What we are not claiming yet:** compiled binaries, measured tokens/second, benchmark results, or production readiness. Those are the next gates.

---

## Quickstart

A human-run preview once build and packaging verification passes:

```sh
# 1. Build the native core (human-run; not yet executed by the project swarm)
make -j
./build/qwan-compile --help

# 2. Install the CLI from a checkout
cd cli
python -m pip install -e .

# 3. Create a project and explore
qwan init
qwan doctor
qwan compile model.qms --out model.qbin
qwan inspect model model.qbin
qwan studio
```

The CLI targets **Python 3.10+** with **Textual** and **Rich** as optional interactive layers. The native engine targets **C++17 + pthreads** with no external AI dependencies.

---

## Repository map

```text
include/qbin/          public qbin headers
src/qbin/              qbin v2/v3 format core, tensors, graph, kernels, adapters, checkpoints
src/tokenizer/         self-contained tokenizer
src/compiler/          frontend v2, IR + passes, backend v3
src/runtime/           quant, sparse/MoE, kvcache, spec decode, early exit, scheduler, kernels
src/reasoning/         latent reasoning, CoT, personality, tools, trace cache
src/train/             fast weights, adapters, one-pass, online, optim, few-shot, distill, pipeline
src/scrape/            crawler framework, fetch/parse, corpus pipeline, ingestion/index
schema/                qwan.schema.json (1,110 knobs)
cli/src/               qwan CLI, design system, shell, commands, Studio, platform layer
scripts/               POSIX installer and uninstaller
examples/              usage examples
docs/spec/             normative engine, CLI, perf, training, qbin v3, settings specs
docs/                  product guides, architecture, references, assets
docs/swarm/            claims, coordination, agent reports
.github/               issue/PR templates, labels, CI/release workflows
```

---

## Documentation

- **Product docs:** [`docs/index.md`](docs/index.md) · [getting started](docs/getting-started.md) · [CLI reference](docs/cli-reference.md) · [API reference](docs/api-reference.md)
- **Architecture:** [`docs/architecture/overview.md`](docs/architecture/overview.md)
- **Performance:** [`docs/spec/perf-budget.md`](docs/spec/perf-budget.md) · [`docs/spec/perf-stack.md`](docs/spec/perf-stack.md) · [`docs/spec/perf-measure.md`](docs/spec/perf-measure.md) · [`docs/spec/perf-kernels.md`](docs/spec/perf-kernels.md) · [`docs/spec/perf-api.md`](docs/spec/perf-api.md)
- **Training:** [`docs/spec/training-thesis.md`](docs/spec/training-thesis.md) · [`docs/spec/training-methods.md`](docs/spec/training-methods.md) · [`docs/spec/training-adapters.md`](docs/spec/training-adapters.md) · [`docs/spec/training-onepass.md`](docs/spec/training-onepass.md) · [`docs/spec/training-api.md`](docs/spec/training-api.md)
- **Formats:** [`docs/spec/qbin-v3.md`](docs/spec/qbin-v3.md) · [`docs/spec/qbin-v2.md`](docs/spec/qbin-v2.md) · [`docs/spec/settings.md`](docs/spec/settings.md)
- **Design:** [`docs/spec/cli-theme.md`](docs/spec/cli-theme.md) · [`docs/spec/cli-keybinds.md`](docs/spec/cli-keybinds.md) · [`docs/spec/cli-layout.md`](docs/spec/cli-layout.md)
- **Swarm record:** [`docs/swarm/claims.md`](docs/swarm/claims.md) · [`docs/swarm/coordination.md`](docs/swarm/coordination.md) · [`docs/swarm/`](docs/swarm/)

---

## Principles

- **Local by default.** Your model, your knowledge, and your traces live on your machine.
- **No third-party AI dependency.** No ONNX, no MiniLM, no external inference runtime, no hidden model calls.
- **Inspectable to the byte.** Formats, layouts, checksums, kernels, and contracts are specified in the open.
- **Deterministic where it matters.** Sorted tables, canonical ops, explicit seeds, atomic writes, reproducible builds.
- **Honest engineering.** Analytical budgets are not benchmarks. Architecture is not a release. Research hypotheses are labeled as research hypotheses.
- **Own the whole stack.** File format, compiler, runtime, training, reasoning, scraping, retrieval, settings, CLI, and Studio.

---

## Where we are

We have not finished the engine.

We have drawn the whole map and laid the foundation: a single-file neural format, a compiler that understands sparsity and adaptation, a runtime designed around the bandwidth wall, a reasoning and personality layer, a local knowledge pipeline, and a settings/Studio experience that treats AI software like real software.

The next phase is proving it: compile, measure, harden, benchmark, and push the boundaries of what a $100 machine can do.

**That is the work. We are getting there.**

---

## Contributing, security, license

- **Contributing:** read [`CONTRIBUTING.md`](CONTRIBUTING.md) before opening a PR. Keep third-party AI dependencies out, respect active path claims during swarm work, and report verification honestly.
- **Security:** do not open a public issue for vulnerabilities. Follow [`SECURITY.md`](SECURITY.md) and use GitHub private vulnerability reporting.
- **License:** no `LICENSE` file is present in this snapshot. Do not assume redistribution rights until the maintainers declare licensing terms.

---

*QWAN — a neural retrieval engine for machines you own.*
