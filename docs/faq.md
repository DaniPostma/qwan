# Frequently Asked Questions

Short, honest answers about what QWAN is, what it is not, and what has been
verified so far. For definitions and details, follow the linked guides and the
normative specifications under [`docs/spec/`](spec/architecture.md).

## What is QWAN?

QWAN is a local, self-contained neural retrieval, compilation, training, and
inference toolkit. Its portable artifact is a single **qbin v2** bank
(`.qbin`) that carries model metadata, a byte-level tokenizer, tensors, a
typed neural graph, an optional BM25 retrieval index, and optional pattern and
reasoning tables. A C++17 runtime (`libqwan`, `qwan-run`), a declarative model
compiler (`qwan-compile`), a local training stack, a rebuilt studio, and a
Python CLI/TUI (`qwan`) all operate on that same format. See
[Getting started](getting-started.md) and the
[Architecture overview](architecture/overview.md).

## Does QWAN call an external AI service or download models?

No — by design. There is no hosted inference API, no model hub access, no
telemetry, no remote tokenizer service, and no third-party inference runtime
in the build or default workflow. All computation and data stay local. QWAN
does not download third-party model weights; you supply your own local
dataset, `.qms` spec, and any local weight/tensor files. Network access is only
relevant if you choose a package index when installing the Python CLI's
declared dependencies.

## Is QWAN a large language model?

No. QWAN is an **engine and toolchain** — a format, compiler, runtime, trainer,
and workbench. Any language-model-like behavior comes from the model graph and
weights you declare in a `.qms` spec and compile into a `.qbin` bank. The
repository does not bundle a pretrained chatbot model. The `language-model`
template is a starting scaffold, not a pretrained assistant.

## Is QWAN compatible with GGUF, ONNX, Hugging Face models, or `llama.cpp`?

No. QWAN uses its own `qbin v2` format, its own declarative `.qms` spec
language, and its 23 canonical neural IR ops. It does not import GGUF, ONNX, or
other third-party model formats, and it is not wire-compatible with legacy
QWAN v1/v1.1 `.qbin` files. See [Comparisons](comparisons.md) and the
[Migration guide](migration-guide.md).

## What is the difference between `.qms` and `.qbin`?

- `.qms` is the human-authored, declarative **QWAN Model Spec Language** source
  file. It declares metadata, tokenizer settings, tensors, graph, and an
  optional `train` block. It is the source of truth. See
  [`spec/model-spec-language.md`](spec/model-spec-language.md).
- `.qbin` is the compiled, checksummed, little-endian **qbin v2** container
  opened read-only by the runtime. See
  [`spec/qbin-v2.md`](spec/qbin-v2.md) and the
  [qbin v2 overview](qbin-v2-overview.md).

## Has QWAN been built, run, and tested by the swarm?

Not end-to-end. The Run 1 engine sources and normative specs and the Run 2
CLI/packaging sources were authored without the swarm compiling, building,
running, or testing them. Documentation describes the documented contract;
where a build or behavior matters, verify it on your host using `qwan doctor`,
`qwan compile --check`, and `qwan inspect --verify`. Check
[`ROADMAP.md`](../ROADMAP.md) and
[`docs/swarm/coordination.md`](swarm/coordination.md) for current status and
release gates.

## Does QWAN publish performance benchmarks?

No. QWAN makes no performance claims until you measure on your own hardware.
`qwan bench` exists to produce reproducible reports that record the host,
build, model checksum, parameters, samples, and dispersion. See the
[Benchmarking guide](guides/benchmarking.md).

## What are the system requirements?

- **Python CLI/TUI:** Python 3.11+, with Textual (interactive TUI) and Rich
  (console output and plain fallbacks). Non-interactive paths degrade to Rich
  or plain output.
- **Native core:** a C++17 compiler, pthreads, and GNU make or CMake ≥ 3.16.
  Runtime execution is CPU-based; no GPU is required.
- **OS:** a POSIX-like platform for the mmap runtime (a read-into-memory
  fallback exists for environments without POSIX `mmap`).

See [Installation](installation.md).

## How do I install it?

Three supported paths are documented in [Installation](installation.md):
Python packaging (`pip`/`pipx` from the repository/package once available),
native build and install (`make -j` and `make install-sys PREFIX=…`, or CMake),
and the repository install/uninstall scripts. The CLI and core are independent
layers; you can point the CLI at engine binaries built separately.

## The CLI `/ TUI` uses what stack?

The documented Run 2 stack is Python 3.11+ with **Textual** for interactive
screens/widgets and **Rich** for console output and non-TUI fallbacks. The
console entry point is `qwan = qwan_cli.main:main` with Python sources under
`cli/src/`. No other third-party UI framework is part of the documented
contract.

## Does QWAN support GPUs, distributed training, or remote clusters?

Not in the documented design. The runtime and training stack are local CPU
code using C++17 and pthreads. `qwan serve` binds to loopback by default and is
a local HTTP wrapper around the same runtime, not a hosted service.

## Can I serve an OpenAI-compatible API?

No — not in this contract. `qwan serve` exposes a small local HTTP API
(`/health`, `/v1/models`, `/v1/info`, `/v1/generate`, `/v1/compile`,
`/v1/tokenize`, `/metrics`, `/openapi.json`). It does not implement
`/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/retrieve`,
or streaming responses. The bundled `local` adapter inspects the bank,
tokenizes with a byte fallback, formally abstains from generation, and returns
a stub result for compilation; configure a local adapter command/module to run
a real runtime or compiler. See the [Serving guide](guides/serving.md) and
[API reference](api-reference.md#http-api) for the route and request-shape
contract.

## Can I train and quantize models?

Yes — locally, within the documented contract. `qwan train` drives the local
training loop (MLM and causal objectives, SGD/AdamW, schedules, gradient
accumulation, checkpoints). Quantized `i8`/`i4` tensors are inference artifacts
and are not trainable in v2.0. See the [Training guide](guides/training.md) and
[Compiling guide](guides/compiling.md).

## Why does `qwan` reject my old `.qbin` file?

QWAN v2 readers accept only `QWBIN2\0\0` files. Legacy v1/v1.1 files
(`QWANBIN\0`, `QWANB11\0`) are rejected with a `legacy_v1` diagnostic rather
than silently parsed. Follow the [Migration guide](migration-guide.md) to
rebuild from source or convert retrieval/pattern content.

## Where is configuration stored?

Configuration is layered locally: built-in defaults, user config
(`~/.config/qwan/config.toml` or XDG), project `qwan.toml`, local overlay
`.qwan/local.toml`, environment variables (`QWAN_*`, `NO_COLOR`), and CLI
flags. Project state lives under `.qwan/`; user data under
`~/.local/share/qwan/`; caches under `~/.cache/qwan/`. See the
[Configuration guide](guides/config.md).

## Can I extend QWAN with plugins?

There is no hosted plugin marketplace and no remote plugin download. The
supported local extension patterns today are CLI wrapper scripts, config
profiles, the local HTTP API, embedding `libqwan`, studio compile transports,
and local Python adapters. A `[plugins]` config section is reserved and
disabled by default; see the [Plugins guide](guides/plugins.md).

## Does QWAN collect telemetry?

No. There is no telemetry, analytics, crash upload, or remote logging in the
documented design. Chat sessions, config, and benchmark history are local
files. Sessions and state can be removed with `qwan chat --clear-sessions`,
`qwan uninstall --purge`, or by deleting the relevant local directories.

## Where should I report issues or security problems?

Use the channels in [SUPPORT.md](../SUPPORT.md). Report vulnerabilities
privately as described in [SECURITY.md](../SECURITY.md). Include the exact
command, `qwan --version`, `qwan doctor --json`, and relevant diagnostics (with
secrets/personal data redacted). See also
[Troubleshooting](guides/troubleshooting.md).

## Where can I read the authoritative design?

The normative specs live under [`docs/spec/`](spec/architecture.md), starting
with [`spec/architecture.md`](spec/architecture.md). If a product guide and a
normative spec disagree, the spec wins. For CLI behavior that is still
landing, the command specifications under `docs/spec/cli-*.md` and
`qwan <command> --help` are authoritative once published.

## Next steps

- [Getting started](getting-started.md)
- [CLI reference](cli-reference.md)
- [Comparisons](comparisons.md)
- [Migration guide](migration-guide.md)
- [API reference](api-reference.md)
