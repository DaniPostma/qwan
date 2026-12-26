# QWAN

QWAN is a self-contained neural retrieval and inference engine built around a
single compiled artifact: the **qbin v2** bank. Everything needed to tokenize,
compile, execute, and train a QWAN model lives in this repository. The runtime
has no hosted model, no external inference runtime, and no network dependency.

## Architecture

The project is being rebuilt from first principles around a self-based design:

- **qbin v2 container** — one portable binary bank holding vocabulary, tensors,
  graph structure, indexes, and metadata. It is designed to be loaded directly
  from disk by the C++ runtime.
- **Neural IR** — a compact representation of model structure and tensor
  operations, independent of any vendor format.
- **Declarative compiler** — a frontend reads a declarative model/spec
  description, the IR layer lowers and transforms it, and the backend emits a
  qbin v2 bank.
- **C++ runtime** — mmap-based loader, dense/ops/attention kernels, and a
  command-line/bridge executable (`qwan-run`).
- **Self-based tokenizer and training** — in-repo tokenization plus a local
  training loop that produces model data consumed by the compiler and runtime.
- **Rebuilt studio** — a lightweight TypeScript/HTML workbench under `studio/`
  with no checked-in build dependency.

The authoritative design documents live under `docs/spec/` (qbin v2 format,
neural IR, model spec language, and tokenizer). See `docs/ARCHITECTURE.md` for
the data flow and directory map.

## Status

This repository is in an active **swarm build-out** toward the architecture
above. A recent integration pass removed the legacy v1 retrieval prototype,
the old Python TUI studio, the experimental app, and all references to external
model/inference dependencies. The new source modules are landing under the
planned directory tree; this pass has **not** compiled or tested an end-to-end
build, so no working-binary or performance claims are made here yet.

## Build

The planned C++17 build uses only the standard library and pthreads:

```sh
make -j              # libqwan.a + qwan-compile + qwan-run once sources land
make compiler        # qwan-compile only
make qbin            # compile dataset -> compiled/qwan.qbin
make test            # test hook for tests provided during integration
make example         # build examples/embed.cpp if present
make install-sys PREFIX="$HOME/.local"
```

A CMake build with install/export support is also provided in `CMakeLists.txt`.
The studio under `studio/` is plain TypeScript/HTML and has no build
dependencies checked into the repository.

## Repository layout

```text
include/qbin/     public qbin v2 headers
src/qbin/         format, io, index, tensor store, graph store
src/tokenizer/    self-based tokenizer
src/compiler/     frontend, neural IR, backend, compiler main
src/runtime/      dense/ops/attention kernels, loader, runtime CLI
src/train/        local training code
studio/           rebuilt TypeScript/HTML studio
docs/             architecture, dependency, structure, swarm ledgers
```

## Contributing

The work is split across a small set of agents with path ownership recorded in
`docs/swarm/claims.md` and `docs/swarm/coordination.md`. Contributions should
respect those claims and the rule that no external model or inference runtime
is introduced.
