# QWAN Architecture

QWAN is a self-based neural engine: the tokenizer, model representation,
compiler, runtime, training loop, and studio are all implemented in this
repository. There is no external inference runtime, hosted API, or downloaded
model dependency in the design.

> Status: this describes the target design for the swarm build-out. The legacy
> v1 prototype has been removed and the new modules are being implemented
> against `docs/spec/`. End-to-end compilation and testing are not yet done.

## Components

### 1. qbin v2 bank

A qbin v2 file is the single portable artifact. It carries the model's
vocabulary/tokenizer data, metadata, section indexes, tensors, and graph
structure in a versioned container. The format is owned by the format-core
modules (`include/qbin/`, `src/qbin/format/`, `src/qbin/io/`, `src/qbin/index/`,
`src/qbin/tensors/`, `src/qbin/graph/`) and specified in `docs/spec/qbin-v2.md`.

### 2. Self-based tokenizer

The tokenizer lives in `src/tokenizer/` and is trained/configured in-repo. It
encodes input text to token IDs and decodes output IDs back to text using only
data stored in the bank or emitted by the compiler. There is no tokenizer
service or vendor model dependency.

### 3. Declarative model spec and compiler

The compiler turns a declarative model specification into a qbin v2 bank:

1. **Frontend** (`src/compiler/frontend/`) parses the declarative spec and
   validates it.
2. **Neural IR** (`src/compiler/ir/`) lowers the parsed model into typed
   operations/graph nodes and runs deterministic transform passes.
3. **Backend** (`src/compiler/backend/`) lays out tensors, graph, and metadata
   and writes the qbin v2 container through the shared format/IO modules.

The resulting executable is `qwan-compile`.

### 4. C++ runtime

The runtime (`src/runtime/`) consumes qbin v2 directly:

- **loader** maps/loads the bank, validates sections, and schedules execution,
- **dense** implements dense tensor kernels,
- **ops** implements elementwise/reduction/graph operations,
- **attention** implements attention kernels,
- `qwan-run` is the bridge/CLI around the runtime for local execution and for
  the studio bridge.

Runtime requirements are standard C++17 and pthreads only.

### 5. Self-based training

`src/train/` contains the local training loop. It consumes dataset/tokenizer
data, updates parameters locally, and emits model data that is serialized into
qbin v2 through the same format/writer path used by the compiler.

### 6. Rebuilt studio

`studio/` is a TypeScript/HTML workbench with no checked-in build dependency.
It provides the shell/design system, graph/model view, train/inspect views, and
a compiler bridge to `qwan-run`/`qwan-compile`.

## Data flow

```text
dataset/ (local)        declarative model spec (docs/spec/model-spec-language.md)
      \                         |
       \                  compiler frontend
        \                       |
         +--> tokenizer   neural IR + passes
                   \            |
                    \       compiler backend
                     \          |
                      +--> qbin v2 writer --> model.qbin
                                                  |
train loop --> tensors/graph ---------------------+
                                                  |
                                             qwan-run / libqwan
                                                  |
                                      studio bridge / local apps
```

At query time only the qbin v2 bank and libqwan are needed. There is no dataset
lookup, network call, or external model process.

## Design invariants

- **Self-contained**: all model execution, tokenization, and serialization code
  is in this repository; no external inference runtime or model weights.
- **Deterministic boundaries**: format, IR passes, and compilation are explicit
  and versioned; qbin v2 is not wire-compatible with legacy v1 banks.
- **Portable core**: C++17 + pthreads only; no third-party AI libraries.
- **Inspectable UI**: the studio reads the same bank through the runtime
  bridge; it does not maintain a separate model format.
