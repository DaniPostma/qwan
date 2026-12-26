# How QWAN Compares

This page is a plain, feature-level orientation — not a benchmark and not a
ranking. QWAN is a young, self-contained toolkit whose engine and CLI were
authored without being compiled, run, or tested end-to-end by the swarm. The
tools below are mature ecosystems with different goals. Read the comparison as
“what each tool is for and where it overlaps,” not as “which is better.”

No performance, accuracy, or parity claims are made here. If you need numbers,
measure the actual workloads on the same host with the same data; `qwan bench`
exists for the QWAN side, and see the
[Benchmarking guide](guides/benchmarking.md).

## At a glance

| Aspect | **QWAN** | **`huggingface-cli`** (Hugging Face Hub tooling) | **`llama-cli`** (`llama.cpp`) | **`ollama`** |
| --- | --- | --- | --- | --- |
| Primary purpose | Local format, compiler, runtime, trainer, retrieval index, and workbench for QWAN `.qms`/`.qbin` models | Manage models/datasets/repos on the Hugging Face Hub and cache | Run local LLM inference with `llama.cpp` GGUF models | Run and manage local models through a simple daemon/CLI experience |
| Model artifact | **qbin v2** (`.qbin`), compiled from `.qms` + local data | Hub repos/files (safetensors, GGUF, configs, etc.) | GGUF (primary) and related formats | Model manifests plus downloaded GGUF/other runtime artifacts |
| Model source | Your own `.qms` spec, local datasets, local tensor files; **no model downloads** | Hugging Face Hub (remote; can also upload/cache locally) | Local GGUF files you obtain yourself | Ollama-style model library/pulls from remote registries |
| Execution | Built-in C++17 runtime + 23-op neural IR; CPU | Not an inference runtime itself (hub client/library tooling) | Built-in `llama.cpp` inference runtime; CPU/GPU backends | Local daemon/runtime on top of bundled inference engines |
| Network use | None in normal workflows; offline by design | Core function is network access to the Hub | None for inference once weights exist | Pulls models; daemon ecosystem may check registries |
| Tokenizer | Bundled in qbin v2, byte-level BPE/unigram, trained locally | N/A (delegates to model libraries) | Model-provided tokenizer in GGUF | Model-provided tokenizer |
| Training | Local `qwan train` (MLM/causal, SGD/AdamW, checkpoints); float parameters only | Hub-oriented tooling; not a trainer | `llama.cpp` has fine-tuning tooling in its ecosystem | Primarily inference/model management; not a training workflow |
| Retrieval | Optional BM25 inverted index inside the `.qbin` (`qwan inspect index`); runtime embeddings/retrieval are not exposed by the current `qwan serve` routes | N/A | N/A | N/A |
| Compiler / model DSL | Declarative `.qms` spec compiled to typed graph/tensors/tokenizer/index | N/A | Conversion/quantization tools, not a model-spec language | N/A (uses model formats) |
| Chat UI | Terminal TUI/REPL via Python + Textual/Rich (`qwan chat`); studio workbench | N/A | `llama-cli` interactive/one-shot terminal interface | CLI plus API; often paired with third-party UIs |
| HTTP API | Local `/v1/*` server (`qwan serve`), loopback by default, no hosted service | N/A | Server examples in the `llama.cpp` ecosystem | Local HTTP API on a daemon port |
| Format compatibility | Own format only; not GGUF/ONNX/third-party model imports; rejects legacy v1 | Broad hub model ecosystem | Broad GGUF model ecosystem | Broad curated model ecosystem |
| Ecosystem maturity | Early; swarm did not compile/run/test sources | Mature hub tooling | Mature local inference project | Mature local model runner/product |

## Where QWAN overlaps with these tools

**With `huggingface-cli`:**

- Both are command-line tools around model artifacts.
- `huggingface-cli` manages remote repositories and downloads; QWAN
  deliberately does **not** contact a hub or download models, and its CLI
  commands (`models`, `pack`, `inspect`, `serve`, `bench`, …) operate on local
  `.qbin` files and local registries.
- Do not expect QWAN to fetch, upload, or authenticate against Hugging Face.

**With `llama-cli`:**

- Both run local inference from a local file and offer terminal chat and
  one-shot prompting.
- `llama-cli` runs GGUF models on the `llama.cpp` runtime. QWAN runs qbin v2
  banks on its own C++17 runtime; it does not load GGUF and does not embed an
  external inference runtime.
- QWAN adds a declarative `.qms` compilation pipeline, a bundled tokenizer
  table, an optional retrieval index, and a training stack. `llama.cpp` has a
  far larger model/quantization ecosystem and hardware-backend coverage.
- Neither project's speed or output quality should be inferred from this page;
  only same-host measurements count for either.

**With `ollama`:**

- Both can serve a local model over an HTTP API and provide a chat experience.
- `ollama` is a model manager/daemon around packaged models; QWAN is a
  format-and-compiler toolkit with a local server. QWAN has no remote model
  pull command and no hosted registry.
- QWAN's `serve` is loopback-oriented and read-only with respect to the model
  bank; `ollama`'s operational model (daemon lifecycle, model pulls, its own
  API surface) is different.
- QWAN does not claim OpenAI-ecosystem parity beyond its documented local
  `/v1/*` routes.

## What QWAN does not try to do

- It is **not a model hub** and never downloads third-party models.
- It is **not a general GGUF/ONNX/safetensors inference frontend**.
- It is **not a hosted API, cloud trainer, or multi-user serving platform**.
- It does **not** claim measured performance, accuracy, or compatibility
  parity with any tool on this page.
- It is **not yet a verified production release**: the swarm authored sources
  and docs without compiling, running, or testing them. Use the
  [Troubleshooting guide](guides/troubleshooting.md), `qwan doctor`, and the
  status notes in [`ROADMAP.md`](../ROADMAP.md) and
  [`docs/swarm/coordination.md`](swarm/coordination.md).

## Choosing a tool

| If you need… | Consider |
| --- | --- |
| A self-contained single-file artifact carrying tokenizer, graph, tensors, index, and optional pattern tables | QWAN qbin v2 (`qwan compile`) |
| To define a model declaratively and compile it locally, then inspect every section/tensor/op | QWAN `.qms` + `qwan compile` / `qwan inspect` |
| To train small models locally with deterministic checkpoints and no external service | QWAN `qwan train` |
| To browse/download/upload Hub repositories | `huggingface-cli` (not QWAN) |
| To run GGUF models with broad hardware backends | `llama-cli` / `llama.cpp` |
| A turnkey local model runner with a model library | `ollama` |
| A QWAN model bank served over local HTTP for your own tools | `qwan serve` |
| To convert a legacy QWAN v1/v1.1 bank | [Migration guide](migration-guide.md) |

## Next steps

- [FAQ](faq.md)
- [Getting started](getting-started.md)
- [Architecture overview](architecture/overview.md)
- [qbin v2 overview](qbin-v2-overview.md)
- [Benchmarking guide](guides/benchmarking.md)
