# qbin v2 Overview

**qbin v2** (`.qbin`) is QWAN's single portable model artifact. It is a
little-endian, 64-byte-aligned, checksummed container that carries metadata,
a sorted string pool, byte-level tokenizer tables, tensors with optional
quantization metadata, one typed neural graph, an optional BM25 retrieval
index, and optional pattern/reasoning tables.

The normative byte-level specification is
[`docs/spec/qbin-v2.md`](spec/qbin-v2.md). This page is a map of the format;
the spec wins on every detail.

> **Status.** The format core (`include/qbin/`, `src/qbin/`) and specs landed
> in Run 1. The swarm did not compile, run, or test them. Use
> `qwan inspect` to verify a bank locally and treat validation errors as hard
> failures — never patch `.qbin` bytes by hand.

## At a glance

| Property | qbin v2.0 |
| --- | --- |
| Header magic | `QWBIN2\0\0` (bytes `51 57 42 49 4E 32 00 00`) |
| Version | major `2`, minor `0` (stored as `u16` pair) |
| Header | 128 bytes, little-endian, with `header_crc32c` |
| Section directory | `section_count * 64` bytes starting at offset `128`; entries sorted by ascending `offset` |
| Section payloads | aligned to `max(64, entry.alignment)`, zero-padded, non-overlapping, below footer |
| Footer | 64 bytes at `file_size - 64`, magic `QWFTR2\0\0`, end magic `QEND2\0\0\0` |
| Integrity | CRC32C (`0x82F63B78`) for header, directory, footer, whole file, and every section; CRC32 (IEEE) also per section |
| Strings | 32-bit IDs into a sorted, deduplicated pool; ID 0 is the empty string; per-string CRC32C |
| Byte order | Little-endian only; readers on big-endian hosts must byteswap-copy or reject |
| Determinism | Same semantic content + build options SHOULD produce byte-identical files (modulo informational `created_unix`) |
| Compatibility | Not compatible with legacy v1/v1.1 `.qbin`; v2 readers reject legacy magic with a migration diagnostic |

## File layout

```text
+--------------------------------------------------------------+ 0
| Header (128 B)                                               |
+--------------------------------------------------------------+ 128
| Section directory (section_count × 64 B)                     |
+--------------------------------------------------------------+ first_section_offset
| Section payload 0 (64-byte aligned, zero-padded)             |
| Section payload 1                                            |
| ...                                                          |
+--------------------------------------------------------------+ footer_offset
| Footer (64 B)                                                |
+--------------------------------------------------------------+ file_size
```

Rules of thumb:

- `directory_offset == 128` and `directory_size == section_count * 64`.
- `section_count` is bounded (`0..4096`).
- `first_section_offset == align64(128 + directory_size)`.
- Payloads occupy `[offset, offset + size)`; gaps and padding bytes are zero.
- `footer_offset == align64(last_section_end)` and
  `file_size == footer_offset + 64`.

### Header (128 bytes)

Key fields (all little-endian; see spec section 3 for offsets):

- `magic`, `version_major`, `version_minor`, `header_size` (must be 128)
- `section_count`, `flags`, `checksum_alg` (must be 1 = CRC32C)
- `header_crc32c` (computed with its own 4 bytes zeroed)
- `directory_offset`, `directory_size`, `directory_crc32c`
- `file_size`, `footer_offset`, `created_unix`
- `feature_bits` (informational presence bits; readers use the directory)
- `first_section_offset` and reserved fields (must be zero)

Header `flags`: bit 0 `LE` and bit 1 `ZERO_COPY_CLEAN` are required; bit 2
`STRICT_CHECKSUMS` and bit 3 `DETERMINISTIC_BUILD` are informational; unknown
bits must be rejected. Reserved bits in `feature_bits` must be zero.

### Footer (64 bytes)

The footer redundantly records `magic` (`QWFTR2\0\0`), `footer_size` (64),
`checksum_alg`, directory offset/size/CRC, `footer_crc32c`, `file_size`,
`file_crc32c` (CRC32C over `[0, footer_offset)`), a reserved field, and
`end_magic` (`QEND2\0\0\0`). Truncation or partial appends are detectable from
either end.

### Directory entry (64 bytes)

Each `SectionEntry` records:

| Field | Notes |
| --- | --- |
| `id` | Unique section ID (see table below) |
| `kind` | Section group (1–8) |
| `flags` | Bit 0 `REQUIRED`, bit 1 `BLOB`; all other bits zero |
| `offset`, `size` | Absolute file offset and payload byte length |
| `count` | Logical record count (0 for pure blobs) |
| `crc32c`, `crc32` | Over exactly `size` payload bytes (not padding) |
| `alignment` | Power of two ≥ 64 |
| `payload_version` | `1` for all v2.0 sections |

Unknown optional sections (not `REQUIRED`) may be skipped. Unknown required
sections, duplicate IDs, bad kinds/flags, misalignment, overlap, or
out-of-bounds payloads must be rejected. Reserved ID ranges exist for future
optional extensions (`104..255`) and experimental IDs (`256..65535`).

## Checksums

- **CRC32C (Castagnoli):** reflected polynomial `0x82F63B78`, init/final
  `0xFFFFFFFF`; test vector `CRC32C("123456789") == 0xE3069283`.
- **CRC32 (IEEE):** reflected polynomial `0xEDB88320`, init/final `0xFFFFFFFF`;
  test vector `CRC32("123456789") == 0xCBF43926`.

v2 uses CRC32C as the primary checksum for header, directory, footer, file,
sections, strings, and tensor payloads, plus CRC32 per section and document
content CRC32C. All checksum fields are mandatory. Readers verify header,
directory, footer, and section checksums on open (lazy readers must verify a
section before exposing it and all sections before reporting full validation).

## Section map (v2.0)

| ID | Kind | Name | Role |
| ---: | ---: | --- | --- |
| 1 | 1 Metadata | `Meta` | Sorted typed key/value records (`format.version` = `"2.0"`, `model.name`, etc.) |
| 2 | 2 Strings | `Strings` | `QSTR` header + sorted unique string entries + data blob |
| 16 | 3 Tokenizer | `TokenizerConfig` | 64-byte `QTOK` config: vocab/merge/score counts, special IDs, versions, flags, CRC of section 17 |
| 17 | 3 Tokenizer | `TokenizerVocab` | One record per token: string ID, flags, byte aux |
| 18 | 3 Tokenizer | `TokenizerMerges` | BPE/unigram merge records in rank order |
| 19 | 3 Tokenizer | `TokenizerScores` | One Q16.16 unigram score record per token |
| 32 | 4 Tensors | `TensorDirectory` | `QTEN` header + 128-byte tensor descriptors (name, dtype, layout, shape, quant fields, offsets, CRC) |
| 33 | 4 Tensors | `TensorData` | 64-byte-aligned raw tensor payloads, scales, and zero points |
| 48 | 5 Graph | `GraphMeta` | 32-byte `QGRF` header: node/edge/attr/input/output counts |
| 49 | 5 Graph | `GraphNodes` | 64-byte nodes in topological order |
| 50 | 5 Graph | `GraphEdges` | 32-byte edges sorted by `(dst_node, dst_slot)` |
| 51 | 5 Graph | `GraphAttrs` | 32-byte attribute records per node |
| 52 | 5 Graph | `GraphAttrData` | Alignment-controlled array attribute blob |
| 64 | 6 Index | `IndexConfig` | 64-byte `QIDX`: BM25 `k1`/`b`/`avgdl`, counts, tokenizer CRC, block size |
| 65 | 6 Index | `IndexDocs` | 64-byte `DocRec` records with string IDs, content slice, token count, content CRC |
| 66 | 6 Index | `IndexDocContent` | Concatenated document bytes |
| 67 | 6 Index | `IndexTerms` | 40-byte `TermRec` sorted by `(FNV-1a token hash, token bytes)` |
| 68 | 6 Index | `IndexPostings` | Block-encoded varint posting lists (64-entry blocks) |
| 69 | 6 Index | `IndexSkip` | Skip list entries per block |
| 70 | 6 Index | `IndexDocMap` | `QDIM` header + entries mapping hashed external IDs to dense doc IDs |
| 80 | 7 Patterns | `PatternTable` | `QPAT` header + pattern records |
| 82 | 7 Patterns | `Aliases` | Alias records |
| 83 | 7 Patterns | `Pins` | Pin records |
| 84 | 7 Patterns | `Cues` | Cue records |
| 96 | 8 Reasoning | `Symbols` | Optional symbol records (symbol 0 reserved as unknown) |
| 97 | 8 Reasoning | `SymbolEdgeOff` | `u32[sym_count + 1]` CSR row offsets |
| 98 | 8 Reasoning | `SymbolEdges` | Optional symbol edge records |
| 99 | 8 Reasoning | `Rules` | Rule records |
| 100 | 8 Reasoning | `RuleConds` | Rule condition symbol IDs (high bit = negated) |
| 101 | 8 Reasoning | `EvidenceLinks` | Evidence link records |
| 102 | 8 Reasoning | `TypeSchema` | Type schema records |
| 103 | 8 Reasoning | `IntentSeeds` | Intent seed records referencing embedding tensors |

Reserved ID ranges (e.g., 3–15, 20–31, 34–47, 53–63, 71–79, 85–95, 104–255)
must not be used by v2.0 writers. A file with no index/tokenizer/tensor/graph
sections is still structurally valid; semantic consumers check whether the
feature groups they need are present.

### Tokenizer summary (sections 16–19)

- Fixed special IDs `0..11`; `unk_id = 1`, `bos_id = 2`, `eos_id = 3`,
  `pad_id = 0` (see [`spec/tokenizer.md`](spec/tokenizer.md)).
- Byte tokens `12..267` (256 tokens, `aux == id - 12`); learned tokens start
  at `268`.
- Modes: `bpe` and `unigram`; normalization policy version 1 (`nfkc_v1`);
  pretokenizer version 1.
- `TokenizerScores` has one signed Q16.16 score per token ID.
- Tokenizer config's CRC32C over section 17 is recorded in
  `TokenizerConfig.vocab_crc32c`; `IndexConfig.tokenizer_crc` must match the
  config payload CRC when an index is present.

### Tensor summary (sections 32–33)

- Dtypes: `f32`, `f16`, `i8`, `i4`, `i32`, `u8` (codes 1–6). Quantized
  `i8`/`i4` must declare a quantization scheme (per-tensor, per-channel, or
  per-group) with mandatory f32 scales and i32 zero points; `i4` packs two
  values per byte (low nibble first). Quantization mapping and size formulas
  are defined in the spec.
- Tensor descriptors are sorted by ascending name; tensor ID is the index.
- All data/scales/zero-point offsets inside section 33 are 64-byte aligned and
  non-overlapping; `data_crc32c` covers payload bytes only.
- Supported layouts: row-major (0) and column-major (1); writers prefer
  row-major. v2.0 writers must not emit tied descriptors.

### Graph summary (sections 48–52)

- Exactly one executable graph; nodes stored in topological order with
  deterministic names; incoming edges contiguous and sorted by
  `(dst_node, dst_slot)`.
- Ops are the 23 canonical operations from
  [`spec/neural-ir.md`](spec/neural-ir.md): `INPUT`, `OUTPUT`, `CONST`,
  `MATMUL`, `LINEAR`, `EMBEDDING`, `LAYERNORM`, `RMSNORM`, `RELU`, `GELU`,
  `SILU`, `SOFTMAX`, `ATTENTION`, `CROSS_ENTROPY`, `MSE`, `ADD`, `MUL`,
  `RESHAPE`, `TRANSPOSE`, `CONCAT`, `CAST`, `QUANTIZE`, `DEQUANTIZE`.
- Attributes have typed scalar or array values; only attributes listed for an
  op in the neural IR spec are valid. Attribute arrays live in section 52 with
  specified alignment; zero-length arrays are invalid.
- `CONST` nodes reference tensors by ID via the `tensor` attribute.

### Retrieval index summary (sections 64–70)

- BM25 parameters `k1` (default 1.2), `b` (default 0.75), and `avgdl` live in
  `IndexConfig`; `token_count` on each `DocRec` is document length.
- Documents have dense IDs `0..doc_count-1`, unique non-empty external IDs,
  contiguous non-overlapping content slices in section 66, and per-document
  `content_crc32c`.
- Terms are sorted by FNV-1a 64 hash (standard offset basis
  `14695981039346656037`) plus token bytes; terms with no postings are invalid.
- Posting lists are split into blocks (up to 64 postings by default); the
  first posting stores `tf`, subsequent postings store varint doc-ID deltas and
  `tf`. Skip entries mirror each block for binary search.
- Section 70 is a bijection mapping hashed external IDs to the dense doc IDs.

### Pattern and reasoning tables

Patterns (80), aliases (82), pins (83), and cues (84) are optional and sorted
deterministically. The optional reasoning layer (96–103) covers symbols with
CSR edges, rules and conditions, evidence links, type schema, and intent seeds
referencing rank-2 f32/f16 embedding tensors. Cross-references must resolve;
malformed or dangling references are validation errors.

## Varints and deterministic ordering

- Unsigned LEB128 `uvarint` (max 10 bytes, canonical shortest form) is used
  in posting payloads; signed `ivarint` uses ZigZag then `uvarint`. Overlong,
  truncated, or overflowing encodings must be rejected.
- Writers sort strings by unsigned byte order, tensors by name, terms by
  `(hash, bytes)`, doc-map entries by `(external_hash, bytes)`, graph edges by
  `(dst_node, dst_slot)`, and attribute arrays in node order.
- Padding and reserved bytes are zero. Padding bytes are not covered by
  section checksums.

## Opening and validation

A v2 reader follows this order (full algorithm in spec section 19):

1. Check file size and map the file read-only.
2. Check header magic/size/counts/flags/version/feature bits and
   `header_crc32c`.
3. Check footer magic/fields/`footer_crc32c` and whole-file `file_crc32c`.
4. Verify directory CRC, parse entries, validate unique IDs/kinds/flags/
   versions/alignment/bounds/non-overlap/order.
5. Verify section CRC32C and CRC32 for every known required section.
6. Validate strings, metadata, tokenizer, tensors, graph, index, pattern, and
   reasoning tables according to their sections.
7. Return a validated model view or a stable error without partial objects.

Version negotiation: legacy magic `QWANBIN\0` / `QWANB11\0` must be rejected
with a legacy diagnostic; non-`QWBIN2\0\0` magic fails as `bad_magic`; strict
mode accepts only major 2 and supported minor (`<= 0` for v2.0); future
minor versions require unknown bits/sections to be optional/skippable.

## Working with qbin v2 in the CLI

```sh
# Compile and validate
qwan compile model.qms --check --strict
qwan compile model.qms --out out/model.qbin --manifest out/model.manifest.json

# Verify integrity and inspect parts
qwan inspect model out/model.qbin --verify
qwan inspect sections out/model.qbin --checksums
qwan inspect tensors out/model.qbin
qwan inspect graph out/model.qbin
qwan inspect tokenizer out/model.qbin
qwan inspect index out/model.qbin
qwan inspect meta out/model.qbin
```

See the [Compiling guide](guides/compiling.md),
[Inspecting guide](guides/inspecting.md), and
[CLI reference](cli-reference.md).

## Related specifications

- [`spec/qbin-v2.md`](spec/qbin-v2.md) — normative byte layout, validation,
  checksums, sections.
- [`spec/neural-ir.md`](spec/neural-ir.md) — graph ops, attributes,
  execution and backward semantics.
- [`spec/tokenizer.md`](spec/tokenizer.md) — tokenizer algorithms, special
  IDs, normalization, training.
- [`spec/model-spec-language.md`](spec/model-spec-language.md) — `.qms`
  source language compiled into qbin v2.
- [`spec/architecture.md`](spec/architecture.md) — cross-spec map.
- [`spec/migration-v1-to-v2.md`](spec/migration-v1-to-v2.md) — legacy layout
  and migration procedures.
- [API reference](api-reference.md) — C++/HTTP/bridge interfaces.
- [Architecture overview](architecture/overview.md) — product-level data flow.
