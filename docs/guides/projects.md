# Projects Guide

A QWAN project is a local directory that holds a declarative model spec, its
local data, configuration, and generated artifacts. Projects are completely
self-contained: no account, cloud workspace, or model hub is involved.

> New to QWAN? Start with [Getting started](../getting-started.md). For every
> flag see the [CLI reference](../cli-reference.md#qwan-init-alias-new).

## Creating a project

```sh
qwan init my-project --template language-model
cd my-project
```

`qwan init` (alias `qwan new`) supports four templates:

| Template | What it scaffolds | Typical use |
| --- | --- | --- |
| `language-model` | Tokenizer config, embedding/linear graph skeleton, train block, dataset hints | Causal or masked token modeling over local text |
| `classifier` | Dense linear → GELU → linear graph with cross-entropy loss | Feature-row classification |
| `embedding` | Token embedding + normalization graph exposing embeddings (inference-focused, no train block) | Local retrieval/encoding |
| `blank` | Minimal model with a single placeholder tensor/graph | Authoring from scratch |

List templates without creating anything:

```sh
qwan init --list-templates
qwan init --list-templates --json
```

Template aliases accepted by `--template` include `lm`/`llm`/`text`
(language-model), `classify`/`classification` (classifier),
`embed`/`embeddings` (embedding), and `minimal`/`empty` (blank).

Useful creation options:

```sh
qwan init demo --template classifier --description "My local classifier"
qwan init demo --template language-model --vocab-size 4096 --seed 42
qwan init demo --template language-model --dry-run      # preview files
qwan init existing-dir --force                          # overwrite scaffold
```

`qwan init` refuses to overwrite a non-empty directory unless `--force` is
given and defaults to non-interactive behavior when `--no-input`,
`--non-interactive`, or `--yes` is passed.

## Project layout

```text
my-project/
├── model.qms              # declarative model spec (source of truth)
├── qwan.toml              # project configuration
├── data/
│   ├── train.bin          # local training records (or local text/corpus files)
│   └── val.bin            # optional validation records
├── out/
│   ├── model.qbin         # compiled qbin v2 bank
│   ├── run.ckpt           # training checkpoints
│   └── model.manifest.json
├── .qwan/                 # local state: sessions, queue, benchmark history (ignored)
└── .gitignore             # ignores out/, .qwan/, large data, compiled/
```

None of `data/`, `out/`, `.qwan/`, `compiled/`, or `build/` should be committed
to source control. The source of truth for a model is its `.qms` spec, local
dataset (kept outside git or via your own data policy), and toolchain version.

## The model spec (`model.qms`)

`model.qms` uses the declarative QWAN Model Spec Language
([normative spec](../spec/model-spec-language.md)). A spec begins with
`qms 2.0;`, may import other `.qms` files, and declares a `model` containing
metadata, tokenizer configuration, tensors, optional composite ops, one graph,
and an optional `train` block.

Minimal example (from the spec's worked examples):

```qms
qms 2.0;
model mlp {
  meta {
    description = "two-layer classifier";
    format_version = 2;
  }

  tokenizer {
    vocab_size = 4096;
    mode = "unigram";
    normalization = "nfkc_v1";
    merge_count = 3828;
    max_token_len = 64;
    parse_special = true;
    add_bos = true;
    add_eos = true;
  }

  tensor w1 : f32 [64, 128] = zeros();
  tensor b1 : f32 [64] = const(0.0);
  tensor w2 : f32 [10, 64] = file("weights/w2.f32", offset = 0);
  tensor b2 : f32 [10] = const(0.0);

  graph main {
    input x : f32 [batch, 128];
    node h0 = linear(x, w1, b1) { has_bias = true; };
    node h1 = gelu(h0) { approximate = "none"; };
    node logits = linear(h1, w2, b2) { has_bias = true; };
    output y = logits;
  }
}
```

Important rules:

- `vocab_size = 268 + merge_count` for the v2 tokenizer layout (12 specials +
  256 byte tokens + learned tokens).
- Tensors must use supported v2 dtypes (`f32`, `f16`, `i8`, `i4`, `i32`, `u8`);
  `u32`/`bool` are rejected in v2.0.
- Quantized `i8`/`i4` tensors require an explicit `quant = … { scales = …;
  zero_points = …; }` clause (`per_tensor`, `per_channel(axis=…)`, or
  `per_group(axis=…, group_size=…)`).
- File-backed tensors (`file("path", …)`) are resolved relative to the spec at
  compile time.
- Dynamic dimensions (`?` or `batch` in graph inputs/op signatures) are stored
  as `0` and bound at runtime.

> **Implementation note.** The C++ frontend source landed in Run 1 with a
> native dialect and the A01 `.qms` surface grammar landed later; their
> reconciliation is tracked in the Run 2 integration notes. Always treat the
> [spec language document](../spec/model-spec-language.md) as authoritative
> and run `qwan compile --check model.qms` after editing.

## Local data

Data never leaves your filesystem. Depending on the template:

- **Text corpora** are UTF-8 text files/directories used to train tokenizer
  tables and build the retrieval index.
- **Token/record datasets** are local binary files referenced from the spec's
  `train` block (`dataset = "data/train.bin"`). The format is the token-batch
  layout described in the [Training guide](training.md#datasets).
- **Weights** referenced by `tensor … = file(...)` are local files; QWAN does
  not download weights.

Keep data licensing/attribution files alongside the data in your own
repository or artifact store. Do not commit large datasets or compiled banks.

## Project configuration (`qwan.toml`)

Project settings live in `qwan.toml` at the project root. The CLI merges, in
increasing precedence: built-in defaults → user config
(`~/.config/qwan/config.toml`) → project `qwan.toml` → local overlay
`.qwan/local.toml` → environment variables → command-line flags.

See the [Configuration guide](config.md) for the full key reference. A typical
project file:

```toml
[project]
name = "my-project"
spec = "model.qms"
dataset = "data/train.bin"

[compiler]
out = "out/model.qbin"
quantization = "fp32"
alignment = 64
include_index = true
include_patterns = true

[runtime]
threads = 4

[training]
checkpoint = "out/run.ckpt"
epochs = 3
batch_size = 8

[ui]
theme = "qwan-dark"
```

Inspect or change configuration without editing files by hand:

```sh
qwan config list --show-origin
qwan config get compiler.alignment
qwan config set training.epochs 5 --project .
```

## Common workflows

### Compile and inspect

```sh
qwan compile model.qms --out out/model.qbin
qwan inspect model out/model.qbin
qwan inspect tensors out/model.qbin --json
```

See [Compiling](compiling.md) and [Inspecting](inspecting.md).

### Train, resume, and evaluate

```sh
qwan train model.qms --dataset data/train.bin --epochs 3 --batch-size 8
qwan train model.qms --resume out/run.ckpt --max-steps 100
qwan train model.qms --tui
```

See [Training](training.md).

### Chat and serve

```sh
qwan chat out/model.qbin
qwan serve out/model.qbin --host 127.0.0.1 --port 8080
```

See [Chat](chat.md) and [Serving](serving.md).

## Studio

`qwan studio` launches the workbench: the rebuilt static TypeScript/HTML
studio with graph, explorer, train, and settings views, connected to the local
compiler bridge.

```sh
qwan studio out/model.qbin --view graph
qwan studio --project . --bridge http --port 8765
qwan studio --project . --bridge preview --no-open
```

- `--bridge http` serves the local bridge endpoint (`/api/compile`) that runs
  the native compiler.
- `--bridge stdio` talks NDJSON over a local WebSocket to a stdio bridge
  daemon.
- `--bridge preview` runs deterministic client-side preflight/layout only and
  marks every result `preview: true`; it never claims to run the native
  compiler.
- `--read-only` disables edits/compile actions.

The studio views are documentation of the same bank you inspect with the CLI;
they do not use a separate model format. See the
[API reference](../api-reference.md#studio-compiler-bridge-protocol) for the
bridge protocol.

## Multiple projects and profiles

- Use `--project PATH` (or `QWAN_PROJECT`) to operate on a project from any
  directory.
- Use `--config PATH` (or `QWAN_CONFIG`) to select a different user config.
- Use `--profile NAME` to pick a named profile stored in the user config.
- `qwan models` manages a local registry of compiled banks outside any single
  project; see [CLI reference](../cli-reference.md#qwan-models).

## Project hygiene

- Commit `model.qms`, `qwan.toml`, small text specs/configs, and your `.gitignore`.
- Do **not** commit `.qbin` banks, checkpoints, `build/`, `out/`, `.qwan/`, or
  large datasets unless your release process explicitly publishes a packed
  artifact (see [Publishing](publishing.md)).
- Run `qwan doctor --project .` after cloning a project to check the local
  environment.

## Next steps

- [Compiling](compiling.md)
- [Training](training.md)
- [Configuration](config.md)
- [Troubleshooting](troubleshooting.md)
