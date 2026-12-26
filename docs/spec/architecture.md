# QWAN v2 Architecture — One-Page Overview

QWAN compiles datasets, model specifications, and tokenizer configuration into
a single self-contained `.qbin` v2 file and executes it with a small native
runtime. The specs under `docs/spec/` are normative and split by concern:

| document | owns |
|---|---|
| `qbin-v2.md` | every byte of `.qbin` v2: header/footer, directory, checksums, sections, alignment, limits, validation, migration-free v2 I/O |
| `neural-ir.md` | typed tensor/graph semantics: dtypes, shapes, op codes 1–23, attributes, constant folding, fusion, execution and backward rules |
| `tokenizer.md` | byte-level BPE + unigram tokenizer: fixed special/byte IDs, normalization, encode/decode, training, sections 16–19 |
| `model-spec-language.md` | `.qms` source language: lexer, EBNF grammar, imports, model/tensor/op/graph/train semantics, diagnostics |
| `migration-v1-to-v2.md` | legacy v1/v1.1 format, removed external dependencies, concept mapping and conversion procedure |

Byte layouts are authoritative in `qbin-v2.md`; algorithm and math semantics
are authoritative in `neural-ir.md`, `tokenizer.md`, and
`model-spec-language.md`. If a conflict touches bytes, `qbin-v2.md` wins; if
it touches behavior, the behavior document wins.

---

## 1. Compile pipeline (A07–A10, A03–A06)

```text
dataset files ──┐
                ├─> A07 tokenizer trainer ──> sections 16–19
.qms model ─> A08 frontend (parse/check) ─> A09 IR/passes ─> A10 backend
                │                               │                 │
                │                               ├─ tensors ───> sections 32–33
                │                               └─ graph ─────> sections 48–52
                └─ A10 index builder ──────────────────────────> sections 64–70
                 pattern/reasoning inputs ─────────────────────> sections 80–84, 96–103
                                                                   │
                                                         A03 writer + A02 format
                                                                   v
                                                          model.qbin (v2)
```

- **A08 frontend** lexes/parses `.qms`, resolves imports and constants, and
  elaborates composite ops and graph types. It emits `neural-ir.md` graph IR
  plus diagnostics in the format of `model-spec-language.md` section 10.
- **A09 IR/passes** validates, infers shapes/dtypes, folds constants, and
  optionally marks fusion patterns per `neural-ir.md` sections 5–7.
- **A07 tokenizer** trains and encodes the byte-level vocabulary and emits
  the four tokenizer tables per `tokenizer.md`, producing the fingerprint
  written into `IndexConfig` and `Meta`.
- **A10 backend** serializes tensors (including i8/i4 scales and zero
  points), the topologically sorted graph, attributes, and retrieval index;
  it does not invent byte layouts—A02/A03 own those.
- **A04 index**, **A05 tensor store**, and **A06 graph store** parse/build
  their respective sections against `qbin-v2.md` and expose zero-copy views.

## 2. File at a glance (`qbin-v2.md`)

```text
[0,128)         Header (magic "QWBIN2\0\0", version 2.0, flags, CRCs, offsets)
[128,128+64N)   Section directory (N entries x 64 bytes, sorted by offset)
[align64(...) ] Sections: each 64-byte aligned; payload CRC32C + CRC32
[file_size-64)  Footer ("QWFTR2\0\0", directory CRC, footer CRC, whole-file CRC)
```

- Little-endian, packed records, no implicit padding; all unused bytes zero.
- Section identity is by numeric ID, never by order; unknown non-required
  sections are skippable.
- Core groups: Meta/Strings (1, 2); Tokenizer (16–19); Tensors (32–33);
  Graph (48–52); Index (64–70); Patterns (80–84); optional Reasoning
  (96–103). Section ID 0 and unlisted ranges are reserved.
- Integrity: header CRC32C, directory CRC32C, footer CRC32C, whole-file
  CRC32C, per-section CRC32C and CRC32, plus structural validation and
  overflow-safe bounds. Readers support strict and lazy validation modes
  (lazy still verifies a section before exposing it).
- Version negotiation: magic mismatch is rejected; legacy magics get a
  clear `legacy_v1` error directing to migration; major must be 2; strict
  mode requires minor 0; forward-compatible mode accepts a newer minor only
  if all `flags` bits are known and no unknown section is `REQUIRED`.

## 3. Model representation (`neural-ir.md`)

- Tensor dtypes: `f32` (1), `f16` (2), `i8` (3), `i4` (4), `i32` (5),
  `u8` (6). Quantized `i8`/`i4` carry per-tensor, per-channel, or per-group
  scales (f32) and zero points (i32) stored inside section 33.
- Layout: activations and weights row-major; linear weights are
  `[out_features, in_features]`; activations `[B, S, H]`; attention
  `[B, heads, S, S_kv]`.
- Graph: acyclic dataflow, nodes topologically sorted on disk and edges
  sorted by `(dst_node, dst_slot)`; `INPUT`/`CONST`/`OUTPUT` explicit;
  constants reference tensor IDs; attributes are typed per op.
- Op codes 1–23: input/output/const, matmul, linear, embedding, layernorm,
  rmsnorm, relu, gelu, silu, softmax, attention, cross-entropy, mse, add,
  mul, reshape, transpose, concat, cast, quantize, dequantize.
- Semantics: fixed-path reference execution in `f32` with defined
  accumulation order, tolerance policy for optimized kernels, constant
  folding budget/rules, legal fusion patterns, and backward rules used by
  training (backward graphs are not serialized in v2.0).

## 4. Tokenizer (`tokenizer.md`)

- Fixed specials 0–11 (`<pad>`, `<unk>`, `<bos>`, `<eos>`, `<sep>`, `<mask>`,
  `<user>`, `<assistant>`, `<system>`, `<tool>`, ``, `</think>`);
  raw bytes occupy 12–267 (ID = 12 + byte); learned tokens start at 268.
- Shared vocabulary with two deterministic encoding modes: BPE merge ranks
  and unigram Q16.16 score Viterbi. Default unigram.
- `nfkc_v1` normalization (UTF-8 maximal-subpart replacement, CRLF/CR→LF,
  NFKC), pretokenizer v1 (word/space/other runs), special matching before
  normalization, lossless byte fallback, raw-byte mode for exact round-trips.
- Trainer: deterministic BPE pair counting with rank/ID tie-breaks, then
  fixed-vocab unigram EM (forward-backward) with Q16.16 quantization; all
  inputs and tie-breaks are specified so builds differ only in negligible
  float64 intermediates.

## 5. Authoring language (`model-spec-language.md`)

- Entry file starts with `qms 2.0;`, imports first, then `model` blocks.
- Model items: `meta`, `tokenizer`, `tensor` (typed, initialized from
  `zeros`/`ones`/`const`/`inline`/`file`, with optional quant clause),
  composite `op`, exactly one `graph` (`input`/`output`/`node`), optional
  `train`.
- Composite ops expand at graph elaboration; stored graphs contain only the
  canonical 23 ops. Symbolic/dynamic input dims are serialized as `0` in
  `INPUT` shape attributes.
- Diagnostics are stable `QMSxxxx` codes in human-readable
  `file:line:col: severity[code]: message` or JSONL records; compilation is
  deterministic and writes output atomically only after full validation.

## 6. Runtime execution (A11–A14) and training (A15)

```text
open/validate .qbin ─> A14 loader (section views, zero-copy spans)
                         │
query/inputs ─> bind input shapes ─> scheduler in topo order ─> A11/A12/A13 kernels
                         │                                      (dense, ops, attention)
                         └─> retrieval: A04 BM25 over sections 64–70 using A07 tokenizer
                         └─> outputs / proof / abstention
```

- The loader validates header/footer/directory and sections per
  `qbin-v2.md` section 19; it never writes the mapping and exposes strings,
  tensors, postings, and graph tables as mapped spans. Dequantization and
  kernel math happen at execution time.
- Shape binding resolves dynamic dims (`0` in input attrs) and propagates
  them before execution; mismatch is a runtime error. Kernels may use the
  documented fusions only when reference semantics and tolerances hold.
- Index queries tokenize with the model tokenizer (fingerprint must match
  section 16), decode posting blocks/skip lists, score BM25, and use the
  doc-id map for external IDs.
- Training (A15) consumes `.qms` train blocks plus forward graph/tensors;
  it builds backward passes per op definitions, updates float parameters in
  memory/checkpoints, and never mutates a loaded `.qbin`; a trained model is
  emitted through the normal compiler/writer path.

## 7. Invariants and cross-agent contract

1. **One file, no runtime dataset.** All strings, tokenizer tables, tensors,
   graph, index, and patterns needed at runtime live in the `.qbin`.
2. **Deterministic bytes.** Writers sort strings/tensors/terms/edges and zero
   padding/reserved fields; identical inputs produce identical files
   (modulo informational `created_unix`).
3. **Zero-copy and bounds-safe.** All offsets/counts/products are validated
   before use; no raw pointers on disk; host endianness handled explicitly.
4. **Two checksum families.** CRC32C is primary everywhere; CRC32 is stored
   per section for compatibility. Header, directory, footer, file, and
   sections all carry checksums.
5. **Canonical semantics.** Op codes/attrs/shapes are shared between
   compiler and runtime through `neural-ir.md`; tokenizer algorithm and IDs
   are shared through `tokenizer.md`; `.qms` schema tables are shared between
   A08 and A09/A10.
6. **No external inference dependencies.** The v2 tree contains no external
   inference runtimes, model binaries, or hosted calls; only the native
   runtime and the file it maps. (See `migration-v1-to-v2.md` for removal
   details.)
7. **Legacy isolation.** v1/v1.1 files are rejected by v2 readers with a
   migration pointer; legacy code and sections are not part of the v2 ABI.

## 8. Where to implement

| agent | owned path | spec sections to read first |
|---|---|---|
| A02 format core | `include/qbin/`, `src/qbin/format/` | `qbin-v2.md` §§1–9, 18–23 |
| A03 writer/reader | `src/qbin/io/` | `qbin-v2.md` §§2–19, 21–23 |
| A04 index | `src/qbin/index/` | `qbin-v2.md` §15; `tokenizer.md` §4 |
| A05 tensors | `src/qbin/tensors/` | `qbin-v2.md` §13; `neural-ir.md` §2 |
| A06 graph | `src/qbin/graph/` | `qbin-v2.md` §§14, 17; `neural-ir.md` §§3–7 |
| A07 tokenizer | `src/tokenizer/` | `tokenizer.md` all |
| A08 frontend | `src/compiler/frontend/` | `model-spec-language.md` all |
| A09 IR/passes | `src/compiler/ir/` | `neural-ir.md` §§2–7; `model-spec-language.md` §§7–9 |
| A10 backend | `src/compiler/backend/` | `qbin-v2.md` §§10–16; `neural-ir.md`; `tokenizer.md` §6 |
| A11–A14 runtime | `src/runtime/*/` | `qbin-v2.md` §§19–20; `neural-ir.md` §§4–8 |
| A15 training | `src/train/` | `neural-ir.md` §9; `model-spec-language.md` §8 |
| A16–A19 studio | `studio/` | `qbin-v2.md` introspection; `model-spec-language.md` diagnostics |

This document is an index only; where it summarizes a rule, the detailed spec
it names is normative.
