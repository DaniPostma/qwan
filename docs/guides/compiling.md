# Compiling Guide

`qwan compile` turns a declarative `.qms` model spec and local inputs into a
single **qbin v2** bank. Compilation is local, deterministic, and checksummed.

> **Status.** The compiler frontend/IR/backend sources and specs landed in
> Run 1; the `qwan-compile` executable entry point is part of integration, and
> the Run 2 CLI wraps it. The swarm did not compile, run, or test the pipeline
> end-to-end. Use `qwan compile --check` and `qwan inspect --verify` to
> validate your build, and see [Troubleshooting](troubleshooting.md) if a
> stage fails.

## Quick start

```sh
qwan compile model.qms --out out/model.qbin
qwan inspect model out/model.qbin --verify
```

Native executable directly:

```sh
qwan-compile --dataset dataset --out compiled/qwan.qbin
```

(That invocation is the confirmed `make qbin` build recipe; the compiler entry
point may accept additional options—see `qwan-compile --help` once built.)

## What compilation does

```text
model.qms + local dataset/weights + tokenizer config
        │
        ├─ frontend      lex, parse, resolve imports, type/shape/op checks
        │                (diagnostics: QMSxxxx)
        ├─ Neural IR     lower to typed graph, verify, constant-fold,
        │                optional legal fusions
        ├─ tokenizer     train/encode byte-level BPE + unigram tables
        │                (sections 16–19, fingerprint)
        ├─ index         BM25 inverted index over local docs
        │                (sections 64–70)
        ├─ patterns      pattern/alias/pin/cue tables when present
        │                (sections 80–84, optional reasoning 96–103)
        └─ backend       serialize tensors (32–33), graph (48–52), Meta (1),
                         Strings (2); sort, align 64, checksums, atomic write
        ▼
   model.qbin (qbin v2, magic "QWBIN2\0\0")
```

The authoritative byte layout is [`docs/spec/qbin-v2.md`](../spec/qbin-v2.md).
Semantics of ops 1–23 and attributes are in
[`docs/spec/neural-ir.md`](../spec/neural-ir.md); language rules are in
[`docs/spec/model-spec-language.md`](../spec/model-spec-language.md); tokenizer
tables are in [`docs/spec/tokenizer.md`](../spec/tokenizer.md).

## Command options

| Option | Value | Default | Notes |
| --- | --- | --- | --- |
| positional `SPEC` | PATH | project `model.qms` | Spec to compile. |
| `--out`, `-o` | PATH | `out/<model>.qbin` | Output bank; written atomically. |
| `--dataset` | DIR | project `data/` | Local dataset directory for tokenizer/index inputs. |
| `--tokenizer` | PATH | derived | Explicit tokenizer tables/source. |
| `--model-name` | NAME | spec model name | Metadata/name override. |
| `--quantization` | `fp32\|int8\|int4` | `fp32` | Requested weight quantization (requires compatible tensor declarations/quant clauses). |
| `--alignment` | `64\|128\|256\|512` | `64` | Section payload alignment. |
| `--no-tokenizer` | – | off | Omit sections 16–19 (retrieval/index builds without tokenizer may be invalid—check diagnostics). |
| `--no-index` | – | off | Omit retrieval index sections 64–70. |
| `--no-patterns` | – | off | Omit pattern/alias/pin/cue sections. |
| `--manifest` | PATH | none | Write build manifest JSON (sections, counts, checksums). |
| `--check`, `--dry-run` | – | off | Parse/validate and print diagnostics; write nothing. |
| `--force` | – | off | Overwrite an existing output. |
| `--threads`, `-j` | INT | config/1 | Worker hint. |
| `--strict` | – | off | Warnings become errors. |
| `--json` | – | off | JSON diagnostics/summary. |

## Inputs and options in the spec

### Tokenizer

The tokenizer section configures the byte-level tokenizer. Default mode is
`unigram`; `bpe` is also supported using the shared vocabulary. Requirements:

- `268 <= vocab_size <= 1,048,576`.
- `vocab_size = 268 + merge_count` unless the trainer is allowed to adjust
  both fields for a corpus-limited vocabulary.
- Special IDs 0–11 are fixed; byte tokens occupy 12–267 (`12 + byte`);
  learned tokens start at 268 in merge-rank order.
- `norm_version = 1` (`nfkc_v1`) and `pretok_version = 1`.

Tokenizer artifacts are stored in sections 16–19; the fingerprint/CRC is
recorded in metadata and `IndexConfig.tokenizer_crc`, and must match if the
index is present.

### Tensors and quantization

Tensor declarations take a dtype, constant shape, initializer (`zeros`, `ones`,
`const`, `inline`, `file`), and optional quantization clause:

```qms
tensor w : i8 [512, 512] = file("weights/w.f32")
  quant = per_channel(axis = 0) {
    scales = file("weights/w.scales.f32");
    zero_points = file("weights/w.zp.i32");
  };
```

Dtypes in v2.0: `f32`, `f16`, `i8`, `i4`, `i32`, `u8`. `i8`/`i4` must carry
quantization metadata (per-tensor, per-channel, or per-group scales and zero
points). Quantized tensors are inference artifacts and are not trained.

### Graph

Exactly one graph per model; nodes are topologically sorted by the compiler
and serialized with edges sorted by `(dst_node, dst_slot)`. Ops are the 23
canonical operations from `neural-ir.md`:

`INPUT`, `OUTPUT`, `CONST`, `MATMUL`, `LINEAR`, `EMBEDDING`, `LAYERNORM`,
`RMSNORM`, `RELU`, `GELU`, `SILU`, `SOFTMAX`, `ATTENTION`, `CROSS_ENTROPY`,
`MSE`, `ADD`, `MUL`, `RESHAPE`, `TRANSPOSE`, `CONCAT`, `CAST`, `QUANTIZE`,
`DEQUANTIZE`.

Composite `op` declarations are expanded during lowering; stored graphs
contain only canonical ops. Dynamic dimensions are serialized as `0` and bound
by the runtime before execution.

### Retrieval index

When included, the index uses BM25 over local documents tokenized with the
same tokenizer. Defaults recorded in `IndexConfig`: `k1 = 1.2`, `b = 0.75`,
64-entry posting blocks with skip lists, sorted/deduplicated string pool,
external document IDs mapped to dense doc IDs in section 70. The `qwan inspect
index` view reports counts and parameters.

### Patterns and optional reasoning tables

Pattern/alias/pin/cue tables (sections 80, 82, 83, 84) and optional
symbol/rule/evidence/type/intent tables (96–103) are compiled when present in
the spec/dataset inputs. They are not required for a pure neural graph.

## Diagnostics

Diagnostics are stable, human-readable or JSONL:

```text
model.qms:6:12: error[QMS0208]: op 'linear' with has_bias=true requires 3 arguments, found 2
```

Codes are grouped: `QMS0xxx` lexical/parse, `QMS01xx` name/type, `QMS02xx`
op/shape/attribute, `QMS03xx` training/validation/limits, `QMS04xx` I/O.
`--strict` promotes warnings to errors. Exit codes: `4` for validation errors
and `2` for CLI usage errors; see the [CLI reference](../cli-reference.md#exit-codes).

Compilation writes output **only after full validation succeeds**; an existing
output is not clobbered on failure.

## Deterministic builds and manifests

Given identical inputs and options, v2 writers emit byte-identical files
modulo the informational `created_unix` header field (fixed/zero in
deterministic mode). Ordering rules cover strings, tensors, terms, edges, and
attributes; padding/reserved bytes are zeroed.

Use `--manifest` to capture:

- format version (`qbin-v2`), flags/feature bits, section count, file size,
  footer offset, alignment;
- per-section ID, kind, name, offset, size, count, alignment, payload version,
  CRC32C/CRC32;
- checksums (header, directory, footer, whole-file CRC32C/CRC32);
- compiler options (quantization, inclusion flags) and model name;
- a deterministic build ID derived from the manifest and file checksum.

Ship the manifest with your bank for reproducibility, or compare it in tests:
`qwan inspect model --json` emits the same section/checksum data.

## Reproducible/offline example

```sh
# Validate first
qwan compile model.qms --check --strict

# Build with explicit input/output and manifest
qwan compile model.qms --dataset data --out out/demo.qbin \
  --quantization int8 --alignment 64 --manifest out/demo.manifest.json

# Verify what was written
qwan inspect model out/demo.qbin --verify --checksums --json
qwan inspect tensors out/demo.qbin
qwan inspect graph out/demo.qbin
```

## Next steps

- [Inspecting](inspecting.md) — verify sections and tensors.
- [Training](training.md) — train parameters before compiling.
- [Benchmarking](benchmarking.md) — measure with your own hardware.
- [`qbin v2 overview`](../qbin-v2-overview.md) — container format at a glance.
