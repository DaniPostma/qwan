# QWAN Binary v3 (`.qbin`) — Format Specification

Status: normative, version 3.0 (revision 3.0.0).
Audience: A23, A24, A25, A27, A28 (Run 3 implementers) and downstream
readers/writers. Extends `docs/spec/qbin-v2.md` (v2.0) and remains able to
read v2 files in compatibility mode.

This document is the single source of truth for the byte layout of a v3
`.qbin` and for how v3 interprets v2 files. For section IDs and sections
carried over unchanged from v2 the v2 layout remains normative; this document
restates those layouts in compact form and marks them "v2 layout unchanged".
For v2 algorithm semantics (`neural-ir.md`, `tokenizer.md`,
`model-spec-language.md`) those documents remain authoritative; on any byte
layout conflict, this document wins.

---

## 1. Conventions and terminology

- **File**: one `.qbin`, normally mapped read-only by the runtime.
- **Section**: a named, aligned payload addressed by one directory entry.
  Sections are addressed by numeric `id`, never by position.
- **Record**: fixed-size little-endian structure inside a section payload.
- **Blob**: opaque or variable-length byte region inside a section payload.
- All multi-byte integers are little-endian; signed integers are two's
  complement; `f32` = IEEE 754 binary32, `f64` = binary64, `f16` = binary16,
  `bf16` = bfloat16 (top 16 bits of binary32, low 16 bits zero), `f8_e4m3`
  and `f8_e5m2` are IEEE-style 1/4/3 and 1/5/2 sign/exponent/mantissa bytes.
- **Section-relative offsets** are relative to the first byte of that
  section's payload unless named `*_file_offset` or stated otherwise.
- **Absolute file offsets** are byte offsets from byte 0 of the file.
- `u8/u16/u32/u64` unsigned; `i8/i16/i32/i64` signed.
- Fixed records have **no implicit padding**. Reserved fields MUST be written
  as zero and readers MUST reject nonzero reserved fields unless a later minor
  version defines them. Readers MUST validate all offsets, lengths, counts,
  products and sums for overflow before dereferencing mapped memory.
- Strings are byte strings with explicit length (NUL is never implied). Text
  SHOULD be valid UTF-8; tokenizer byte tokens may be arbitrary bytes.
- `UINT32_MAX = 0xFFFFFFFF`, `UINT64_MAX = 0xFFFFFFFFFFFFFFFF`.
- Normative keywords: MUST, MUST NOT, SHOULD, MAY.
- In tables, `off` is byte offset within the fixed record, `size` is bytes.

### 1.1 Error codes

v3 uses the v2 stable error code strings and adds:
`bad_section_graph`, `bad_manifest`, `bad_signature`, `bad_model_config`,
`bad_model_spec`, `bad_tokenizer_compat`, `bad_sparse`, `bad_moe`, `bad_codec`,
`bad_bandwidth`, `bad_streaming`, `bad_adapter`, `bad_fast_weight`,
`bad_trace`, `bad_reasoning_cache`, `bad_kv_cache`, `bad_train_state`,
`bad_delta`, `bad_rollback`, `bad_kernel_hint`, `bad_fused_kernel`,
`bad_offload`, `bad_op_registry`, `bad_subgraph`, `bad_index_binding`,
`bad_integrity`, `big_endian_unsupported`.

---

## 2. File layout (v3)

Byte layout of the container is identical to v2 except magic/version/flag
definitions and the section ID table:

```text
+--------------------------------------------------------------+ 0
| Header (128 bytes)                                           |
+--------------------------------------------------------------+ 128
| Section directory (section_count * 64 bytes)                 |
+--------------------------------------------------------------+ first_section_offset
| Section payload 0 (aligned, zero-padded before and after)    |
| Section payload 1 ...                                        |
+--------------------------------------------------------------+ footer_offset
| Footer (64 bytes)                                            |
+--------------------------------------------------------------+ file_size
```

Rules:

1. Bytes `0..127` are the header (`header_size == 128`).
2. The section directory starts at `directory_offset == 128`.
   `directory_size == section_count * 64`; `section_count` is `0..8192`.
3. `first_section_offset == align64(128 + directory_size)`.
4. Directory entries are sorted by ascending `offset` with unique `id`.
   Writers emit sections in ascending section-ID order, so directory order
   equals ascending ID order; readers MUST NOT rely on ID/offset monotonic
   agreement beyond the directory's ascending-offset rule.
5. Each section payload starts at an absolute offset aligned to
   `max(64, entry.alignment)`. `entry.alignment` is a power of two in
   `[64, 2^20]`. Payloads MUST NOT overlap, MUST lie entirely below
   `footer_offset`, and all gaps/padding MUST be zero bytes.
6. `footer_offset == align64(last_section_end)` (or `first_section_offset`
   when `section_count == 0`). `file_size == footer_offset + 64`.
7. The file is mmap-first: every fixed table starts at a 64-byte aligned
   file offset and every record size is a multiple of 8, so records are
   naturally aligned for types of alignment <= 8 on little-endian hosts.
8. Writers build in memory or a temporary sibling file and rename atomically.
   Readers NEVER write to the mapping.

`align64(x) = (x + 63) & ~63`. `align_up(x, a)` rounds up to a multiple of
power-of-two `a`, rejecting overflow.

---

## 3. Header (128 bytes)

All fields little-endian. The field positions are identical to v2; v3 changes
the magic, version values, flag bits and feature bits.

| off | size | field | value / meaning |
|---:|---:|---|---|
| 0 | 8 | `magic` | bytes `51 57 42 49 4E 33 00 00` = `"QWBIN3\0\0"` |
| 8 | 2 | `version_major` | `3` |
| 10 | 2 | `version_minor` | `0` for this revision |
| 12 | 4 | `header_size` | MUST be `128` |
| 16 | 4 | `section_count` | directory entries; `0..8192` |
| 20 | 4 | `flags` | required-feature flags, see below |
| 24 | 4 | `checksum_alg` | MUST be `1` (CRC32C primary; CRC32 also stored) |
| 28 | 4 | `header_crc32c` | CRC32C of bytes `0..127` with bytes `28..31` zeroed |
| 32 | 8 | `directory_offset` | MUST be `128` |
| 40 | 8 | `directory_size` | MUST be `section_count * 64` |
| 48 | 4 | `directory_crc32c` | CRC32C over directory bytes |
| 52 | 4 | `reserved0` | 0 |
| 56 | 8 | `file_size` | total file size including footer |
| 64 | 8 | `footer_offset` | `file_size - 64` |
| 72 | 8 | `created_unix` | informational Unix seconds; 0 for reproducible builds |
| 80 | 8 | `feature_bits` | informational section group presence bits |
| 88 | 8 | `first_section_offset` | `align64(128 + directory_size)` |
| 96 | 8 | `reserved1` | 0 |
| 104 | 8 | `reserved2` | 0 |
| 112 | 8 | `reserved3` | 0 |
| 120 | 8 | `reserved4` | 0 |

`flags` bits (v3):

| bit | name | meaning |
|---:|---|---|
| 0 | `LE` | little-endian file; MUST be 1 |
| 1 | `ZERO_COPY_CLEAN` | layout satisfies zero-copy rules (section 8); MUST be 1 |
| 2 | `STRICT_CHECKSUMS` | writer verified all checksums; informational |
| 3 | `DETERMINISTIC_BUILD` | writer used deterministic ordering; informational |
| 4 | `HAS_SECTION_GRAPH` | MUST be 1 in v3 files; section 5 MUST be present |
| 5 | `SIGNED` | section 7 Signatures present; signatures MUST validate |
| 6 | `STREAMING_PLAN` | section 152 StreamingPlan present |
| 7 | `FUSED_PLANS` | section 156 FusedKernels present |
| 8..31 | reserved | MUST be 0; reader MUST reject any unknown set bit |

In v3 `header_flags::required_mask = LE | ZERO_COPY_CLEAN | HAS_SECTION_GRAPH`;
`known_mask = 0xFF`.

`feature_bits` (informational only; readers MUST use the directory):

| bit | group | ids |
|---:|---|---|
| 0 | Meta | 1, 3, 4 |
| 1 | Strings | 2 |
| 2 | Tokenizer | 16–20 |
| 3 | Tensors | 32–36 |
| 4 | Graph | 48–54 |
| 5 | Index | 64–71 |
| 6 | Pattern tables | 80–84 |
| 7 | Reasoning/symbol layer | 96–103 |
| 8 | Control / integrity | 5–9 |
| 9 | Sparse tensors | 34–36 |
| 10 | MoE | 40–43 |
| 11 | Streaming / bandwidth / layout | 152–154 |
| 12 | Adapters | 136–138 |
| 13 | Fast weights | 144–146 |
| 14 | Runtime caches | 104–113 |
| 15 | Training state | 120–127 |
| 16 | Execution / kernels / offload | 155–157 |
| 17 | Model configuration | 3–4 |
| 18 | Integrity / signing | 6–8 |
| 19..63 | reserved | MUST be zero |

`header_crc32c` is computed over bytes `0..127` with bytes `28..31` zeroed
using CRC32C (section 5.1 of `qbin-v2.md`: reflected `0x82F63B78`, init
`0xFFFFFFFF`, final XOR `0xFFFFFFFF`; `CRC32C("123456789") = 0xE3069283`).

---

## 4. Footer (64 bytes)

Field layout identical to v2; magic and end magic are v3.

| off | size | field | value / meaning |
|---:|---:|---|---|
| 0 | 8 | `magic` | `"QWFTR3\0\0"` (`51 57 46 54 52 33 00 00`) |
| 8 | 4 | `footer_size` | MUST be `64` |
| 12 | 4 | `checksum_alg` | MUST be `1` |
| 16 | 8 | `directory_offset` | copy of header |
| 24 | 8 | `directory_size` | copy of header |
| 32 | 4 | `directory_crc32c` | copy of header |
| 36 | 4 | `footer_crc32c` | CRC32C of bytes `0..63` with bytes `36..39` zeroed |
| 40 | 8 | `file_size` | copy of header |
| 48 | 4 | `file_crc32c` | CRC32C of `[0, footer_offset)` |
| 52 | 4 | `reserved` | 0 |
| 56 | 8 | `end_magic` | `"QEND3\0\0\0"` (`51 45 4E 44 33 00 00 00`) |

A v3 reader accepts a file only when header and footer agree on all copied
fields and the footer's end magic is present.

---

## 5. Checksums and integrity

### 5.1 Algorithms

CRC32C and CRC32 are byte-for-byte the v2 definitions:

- CRC32C: reflected polynomial `0x82F63B78`, init `0xFFFFFFFF`, final XOR
  `0xFFFFFFFF`; vector `CRC32C("123456789") = 0xE3069283`.
- CRC32: reflected polynomial `0xEDB88320`, init `0xFFFFFFFF`, final XOR
  `0xFFFFFFFF`; vector `CRC32("123456789") = 0xCBF43926`.
- SHA-256 (FIPS 180-4) is used only by the integrity/signing sections
  (sections 6–7). It is over raw bytes, never over hex text.

### 5.2 Where checksums are stored

- Header `header_crc32c`; directory `directory_crc32c`; footer
  `footer_crc32c` and `file_crc32c`.
- Each section entry stores `crc32c` and `crc32` over exactly `entry.size`
  payload bytes (never alignment padding). CRC fields MUST always be populated.
- String pool entries: `hash32 = CRC32C(string bytes)`.
- v3 tensor descriptors: `data_crc32c`, `scales_crc32c`, `zp_crc32c` over the
  exact region byte counts (`0` when the region is absent).
- Every v3 section with an embedded CRC field defines its coverage in that
  section's layout; embedded CRCs are additional to the directory CRCs.
- IntegrityManifest (section 6) stores SHA-256 hashes over section payloads;
  Signatures (section 7) signs the manifest digest and container anchors.

### 5.3 Verification order

`validate/open` for v3 performs, in order:

1. File size >= `128 + 64`; mapping succeeds; no read past end.
2. Header fields/magic/version/flags/feature bits/layout/structure/CRC.
3. Footer magic/size/copies/CRC; `file_crc32c` over `[0, footer_offset)`.
4. Directory CRC; parse every entry; unique IDs; known kind matches known ID
   table; flags valid; `payload_version` supported; alignment power of two in
   range; offsets aligned/bounded/non-overlapping/zero gaps.
5. Check required section presence for header flags and v3 invariants
   (SectionGraph required; SIGNED requires Signatures; STREAMING_PLAN/FUSED
   flags match section presence).
6. Section CRC32C/CRC32. Lazy readers MAY defer section body CRCs until first
   access, but MUST check before exposing any bytes and MUST check all before
   reporting `fully_validated`. v3 `REQUIRED` sections are always checked
   during open.
7. Strings (section 2) validation; all string IDs later validated.
8. ModelConfig/ModelSpec/TokenizerCompat when present.
9. Tokenizer sections 16–19 when present (v2 rules).
10. TensorDirectory (32) and TensorData/section references; codecs, scales,
    zero points, sparse/MoE references.
11. GraphMeta/Nodes/Edges/Attrs/AttrData/OpRegistry/Subgraphs (48–54).
12. Index sections 64–71 + IndexBinding.
13. Pattern/reasoning sections 80–84, 96–103.
14. Runtime/training/adapters/fast weights/streaming/execution sections when
    present (all cross-references checked).
15. SectionGraph (5): nodes cover all directory sections; DAG; required
    edges present; refs valid.
16. IntegrityManifest (6): when present, every listed entry matches the
    actual section offset/size/CRCs and SHA-256; entries cover the required
    set and are sorted by section id.
17. Signatures (7): when `SIGNED` or present, verify every signature over the
    manifest digest/anchor (section 7).
18. Unknown optional sections are skipped; unknown `REQUIRED` sections cause
    `unknown_required_section`.

Every known v3 section's `payload_version` supported values are listed in
section 6. A reader MUST reject a newer payload version it does not implement
with `unsupported_feature`.

---

## 6. Section directory entry, kinds, IDs and allocation

### 6.1 Directory entry (64 bytes)

Field layout identical to v2.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `id` | section ID from allocation table |
| 4 | 2 | `kind` | grouping kind (1..18 for v3) |
| 6 | 2 | `flags` | section flags |
| 8 | 8 | `offset` | absolute file offset of payload |
| 16 | 8 | `size` | payload size in bytes |
| 24 | 8 | `count` | logical record/element count (0 when N/A) |
| 32 | 4 | `crc32c` | CRC32C over payload |
| 36 | 4 | `crc32` | CRC32 over payload |
| 40 | 4 | `alignment` | power of two, `64..2^20` |
| 44 | 4 | `payload_version` | payload schema version (see table) |
| 48 | 8 | `reserved0` | 0 |
| 56 | 8 | `reserved1` | 0 |

`flags` bits:

| bit | name | meaning |
|---:|---|---|
| 0 | `REQUIRED` | reader MUST understand; unknown required => reject |
| 1 | `BLOB` | no fixed record count (count may be 0) |
| 2 | `COMPRESSED` | reserved; MUST be 0 in v3.0 |
| 3 | `STREAMING` | payload is intended for sequential/chunked consumption |
| 4..15 | reserved | MUST be 0 (reject if set) |

Readers MUST reject duplicate IDs, unknown kind values, invalid flags, offsets
not aligned to `max(64, alignment)`, overlap, out-of-bounds payloads, `count`
inconsistent with the section layout, and unsupported `payload_version`.
Unknown optional IDs are skipped; unknown required IDs cause rejection.

### 6.2 Section kinds

| kind | group |
|---:|---|
| 1 | Metadata |
| 2 | Strings |
| 3 | Tokenizer |
| 4 | Tensors |
| 5 | Graph |
| 6 | Index |
| 7 | Pattern tables |
| 8 | Reasoning / symbols |
| 9 | Control / integrity |
| 10 | Sparse tensors |
| 11 | MoE |
| 12 | Streaming / bandwidth / layout |
| 13 | Adapters |
| 14 | Fast weights |
| 15 | Runtime caches (trace, reasoning cache, KV cache) |
| 16 | Training state |
| 17 | Execution descriptors |
| 18 | Model configuration |

Kinds 19..65535 are reserved for experimental extensions; a known ID with a
wrong kind MUST be rejected. IDs `256..65535` remain experimental extension
IDs; an extension section MUST set `REQUIRED` if ignoring it changes model
semantics. Within a file there is at most one section of each ID.

### 6.3 Section ID allocation table

IDs not listed are reserved for future v3 minor revisions. Range `3..15` is
used only as shown; `10..15`, `21..31`, `37..39`, `44..47`, `55..63`,
`72..79`, `81`, `85..95`, `114..119`, `128..135`, `139..143`, `147..151`,
`158..255` are reserved in v3.0 and MUST NOT be used.

| id | kind | name | payload | count | pv | required for |
|---:|---:|---|---|---|---:|---|
| 1 | 1 | Meta | `MetaRec[count]` (v2 layout unchanged) | records | 1 | v3 files (SHOULD) |
| 2 | 2 | Strings | `StringPoolHeader` + entries + data (v2 unchanged) | entries | 1 | v3 files |
| 3 | 18 | ModelConfig | `ModelConfigRec` (128 B) | 1 | 1 | model files |
| 4 | 18 | ModelSpec | `ModelSpecHeader` (32 B) + source bytes | 1 | 1 | optional |
| 5 | 9 | SectionGraph | `SectionGraphHeader` + nodes/edges/refs | nodes | 1 | REQUIRED in v3 |
| 6 | 9 | IntegrityManifest | `ManifestHeader` + entries + hashes | entries | 1 | SHOULD |
| 7 | 9 | Signatures | `SignaturesHeader` + keys + sigs | sigs | 1 | if SIGNED |
| 8 | 9 | BuildProvenance | `BuildProvHeader` + string blob | 1 | 1 | optional |
| 9 | 9 | MigrationHints | `MigrationHintsRec` (32 B) | 1 | 1 | optional |
| 16 | 3 | TokenizerConfig | v2 layout unchanged (64 B) | 1 | 1 | tokenizer |
| 17 | 3 | TokenizerVocab | v2 layout unchanged | vocab_size | 1 | tokenizer |
| 18 | 3 | TokenizerMerges | v2 layout unchanged | merge_count | 1 | BPE |
| 19 | 3 | TokenizerScores | v2 layout unchanged | vocab_size | 1 | unigram |
| 20 | 3 | TokenizerCompat | `TokenizerCompatRec` (64 B) | 1 | 1 | with tokenizer |
| 32 | 4 | TensorDirectory | `TensorDirHeaderV3` (48 B) + `TensorDescV3[count]` (256 B) | tensor_count | 2 | models with tensors |
| 33 | 4 | TensorData | raw aligned tensor regions blob | 0 | 2 | if data used |
| 34 | 10 | SparseDirectory | `SparseDirHeader` (32 B) + `SparseDesc[count]` (160 B) | sparse_count | 1 | sparse tensors |
| 35 | 10 | SparseIndexData | sparse index blob | 0 | 1 | sparse tensors |
| 36 | 10 | SparseValueData | sparse value blob | 0 | 1 | sparse tensors |
| 40 | 11 | MoEConfig | `MoEConfigRec` (64 B) | 1 | 1 | MoE |
| 41 | 11 | MoELayerTable | `MoELayerRec[count]` (64 B) | layer_count | 1 | MoE |
| 42 | 11 | MoEExpertTable | `MoEExpertRec[count]` (96 B) | expert_count | 1 | MoE |
| 43 | 11 | MoEExpertTensorMap | `MoETensorMapRec[count]` (32 B) | map_count | 1 | optional MoE |
| 48 | 5 | GraphMeta | v1: 32 B v2; v2: `GraphMetaV3` (64 B) | 1 | 2 | graph |
| 49 | 5 | GraphNodes | v1: 64 B v2; v2: `GraphNodeV3` (96 B) | node_count | 2 | graph |
| 50 | 5 | GraphEdges | `GraphEdge` (32 B, v2 layout) | edge_count | 1 | graph |
| 51 | 5 | GraphAttrs | `GraphAttrRec` (32 B, v2 layout) | attr_count | 1 | graph |
| 52 | 5 | GraphAttrData | attribute array blob (v2 layout) | 0 | 1 | graph |
| 53 | 5 | OpRegistry | `OpRegistryHeader` + `OpDescRec` + `AttrSchemaRec` | op_count | 1 | custom ops |
| 54 | 5 | Subgraphs | `SubgraphHeader` + `SubgraphRec[count]` (32 B) | subgraph_count | 1 | optional |
| 64–70 | 6 | Index* | v2 layouts unchanged | v2 | 1 | index |
| 71 | 6 | IndexBinding | `IndexBindingRec` (64 B) | 1 | 1 | index+tokenizer |
| 80 | 7 | PatternTable | v2 unchanged | patterns | 1 | patterns |
| 82 | 7 | Aliases | v2 unchanged | aliases | 1 | optional |
| 83 | 7 | Pins | v2 unchanged | pins | 1 | optional |
| 84 | 7 | Cues | v2 unchanged | cues | 1 | optional |
| 96–103 | 8 | Reasoning* | v2 unchanged | v2 | 1 | optional |
| 104 | 15 | TraceConfig | `TraceConfigRec` (64 B) | 1 | 1 | trace |
| 105 | 15 | TraceEvents | `TraceEventRec[count]` (64 B) | event_count | 1 | trace |
| 106 | 15 | TraceData | trace payload blob | 0 | 1 | trace |
| 107 | 15 | ReasoningCacheConfig | `ReasoningCacheConfigRec` (64 B) | 1 | 1 | reasoning cache |
| 108 | 15 | ReasoningCacheEntries | `ReasoningCacheRec[count]` (64 B) | entry_count | 1 | reasoning cache |
| 109 | 15 | ReasoningCacheData | cache value blob | 0 | 1 | reasoning cache |
| 110 | 15 | KVCacheConfig | `KVCacheConfigRec` (64 B) | 1 | 1 | KV cache |
| 111 | 15 | KVCacheDirectory | `KVLayerRec[count]` (96 B) | layer_count | 1 | KV cache |
| 112 | 15 | KVCacheIndex | `KVPageRec[count]` (24 B) | page_count | 1 | paged KV |
| 113 | 15 | KVCacheData | KV cache blob | 0 | 1 | KV cache |
| 120 | 16 | TrainState | `TrainStateRec` (128 B) | 1 | 1 | training |
| 121 | 16 | TrainCheckpointDirectory | `CheckpointTensorRec[count]` (64 B) | record_count | 1 | checkpoint |
| 122 | 16 | TrainCheckpointData | checkpoint blob | 0 | 1 | checkpoint |
| 123 | 16 | TrainOptimizerState | `OptimizerStateRec[count]` (112 B) | optimizer_count | 1 | optimizer |
| 124 | 16 | TrainDeltaDirectory | `DeltaRec[count]` (64 B) | delta_count | 1 | delta |
| 125 | 16 | TrainDeltaData | delta blob | 0 | 1 | delta |
| 126 | 16 | TrainRollback | `RollbackRec[count]` (64 B) | segment_count | 1 | rollback |
| 127 | 16 | TrainHistory | `TrainHistoryRec[count]` (32 B) | step_count | 1 | history |
| 136 | 13 | AdapterConfig | `AdapterConfigRec` (64 B) | 1 | 1 | adapters |
| 137 | 13 | AdapterDirectory | `AdapterDesc[count]` (128 B) | adapter_count | 1 | adapters |
| 138 | 13 | AdapterData | adapter blob | 0 | 1 | optional |
| 144 | 14 | FastWeightConfig | `FastWeightConfigRec` (64 B) | 1 | 1 | fast weights |
| 145 | 14 | FastWeightDirectory | `FastWeightRec[count]` (160 B) | entry_count | 1 | fast weights |
| 146 | 14 | FastWeightData | fast-weight blob | 0 | 1 | fast weights |
| 152 | 12 | StreamingPlan | `StreamingPlanHeader` (48 B) + `StreamEntryRec[count]` (96 B) | entry_count | 1 | streaming |
| 153 | 12 | BandwidthHints | `BandwidthHeader` (48 B) + `BandwidthHintRec[count]` (48 B) | hint_count | 1 | optional |
| 154 | 12 | TensorLayout | `TensorLayoutHeader` (32 B) + `LayoutChunkRec[count]` (64 B) | chunk_count | 1 | optional |
| 155 | 17 | KernelSelectionHints | `KernelHintsHeader` (48 B) + `KernelHintRec[count]` (64 B) | hint_count | 1 | optional |
| 156 | 17 | FusedKernels | `FusedKernelsHeader` (48 B) + `FusedKernelDesc[count]` (128 B) | kernel_count | 1 | optional |
| 157 | 17 | OffloadMap | `OffloadHeader` (48 B) + `OffloadRec[count]` (64 B) | entry_count | 1 | optional |

Sections 1, 2, 16–19, 48 (pv1), 49 (pv1), 50–52, 64–70, 80–84 and 96–103
retain their v2 layouts byte-for-byte; the v3 reader accepts them with
`payload_version = 1`. Sections 32, 33, 48 and 49 use `payload_version = 2`
in v3 files. A v3 reader MUST accept `payload_version = 1` for IDs 32, 33,
48, 49 for v2 compatibility (section 17).

---

## 7. Varint encoding and string pool

### 7.1 Varints

Unchanged from v2: canonical unsigned LEB128 `uvarint` (1..10 bytes, shortest
form, 10th byte <= 1, overflow/overlong rejected) and ZigZag `ivarint`
(`zz = (u<<1) ^ (u>>63)` logical shift). No v3 section stores varints in
fixed records; v3 may use them only inside payload blobs explicitly marked
varint (none required in v3.0 beyond v2 postings; future blobs may). All v3
tables use fixed-width little-endian integers.

### 7.2 String pool (section 2, v2 layout unchanged)

Payload: `StringPoolHeader` (40 B) + `StringEntry[count]` (16 B each) +
zero padding to `data_off` + string data blob. Header magic `"QSTR"`,
version `1`, `offsets_off = 40`, `data_off = align8(40 + count*16)`,
`data_size`. Entry: `off u64` (relative to `data_off`), `len u32`,
`hash32 u32` (CRC32C), packed as 8+4+4 = 16 bytes.

Rules: entry 0 is the empty string with `off=len=hash32=0`; entries are sorted
in strictly ascending unsigned byte order with no duplicates; data slices are
non-overlapping and inside `data_size`; data should be contiguous in ID order;
`hash32` must match. v3 writers use the same deterministic sorted assignment.
All v3 string-valued fields below are 32-bit IDs into section 2.
String ID 0 is always the empty string.

---

## 8. Alignment, mmap-first zero-copy and streaming contract

### 8.1 Alignment

1. Every section payload starts at `max(64, alignment)`; default alignment 64.
2. Every tensor data/scales/zero-points region, sparse index/value region,
   adapter/fast-weight region, KV cache region, checkpoint/delta region and
   trace/reasoning-cache data slice starts at a 64-byte aligned offset either
   relative to its section payload (which is itself 64-byte aligned) or as
   explicitly stated. Padding bytes are zero.
3. Fixed tables use record sizes that are multiples of 8 and start on a
   64-byte boundary; `alignof <= 8` views are castable on little-endian hosts.
4. Blobs require only the alignment stated by their owning descriptor.
5. Big-endian hosts MUST NOT reinterpret bytes in place; they must either
   explicitly swap fields or reject with `big_endian_unsupported`.
6. The file contains no raw pointers or host addresses; all references are
   section IDs plus section-relative offsets or tensor/graph IDs.

### 8.2 Zero-copy contract

- Strings are returned as `(mapped_ptr + section_offset + data_off + entry.off,
  entry.len)`; no copy and no NUL added.
- Tensor descriptors are returned as pointers to mapped `TensorDescV3`
  records; element payloads/scales/zero points are exposed as mapped byte
  spans. Quantization/dequantization happens in kernels, never in the loader.
- Sparse index/value blobs, graph tables, index tables, MoE tables, adapter
  and fast-weight descriptors, cache tables and training tables are exposed as
  read-only spans over the mapping.
- Section directory and header/footer views are read directly from the map;
  the loader's only open-time allocation is the section-view table (O(section
  count)) plus optional validation scratch.

### 8.3 Streaming weights (never load all)

Streaming is normative behavior, not an optimization hint only:

1. A streaming loader MUST consume tensor/weight payloads incrementally from
   the mmap (chunk `mmap` views or `pread`/equivalent reads) and MUST NOT
   allocate a heap buffer holding all weights of a model or all weights of one
   large tensor at once.
2. Chunk granularity comes from `TensorDescV3.min_chunk_bytes`,
   `max_chunk_bytes`, `StreamEntryRec.chunk_bytes`, and `StreamEntryRec`
   `queue_depth`/`flags`; defaults: `min_chunk_bytes = 65536`,
   `max_chunk_bytes = 4194304`, `queue_depth = 1`, alignment `64`. At any time
   resident chunks for a given stream MUST NOT exceed
   `min(max_inflight_chunks, queue_depth)` chunks per resident tensor, and
   total heap residency of streamed data MUST NOT exceed
   `max_memory_bytes` from `StreamingPlanHeader`.
3. Materialization of a tensor is allowed only if a consumer explicitly buys
   a non-streaming tensor or a small tensor (`data_size <= max_chunk_bytes`);
   layer-by-layer inference must free/`madvise` chunks after consumption.
4. `StreamingPlan` order: entries are consumed by ascending
   `(priority, stream_order, tensor_id)`. Entries with flag
   `REQUIRED_FIRST_TOKEN` must be available before generating the first token;
   `PREFETCH` entries may overlap with compute; `SKIPPABLE` entries must be
   skipped if they are not needed by the current execution path.
5. If section 152 is absent, a reader synthesizes the order by ascending
   `(priority, stream_order, tensor_id)` from `TensorDescV3`, with chunks in
   `[min_chunk_bytes, max_chunk_bytes]` rounded to 64 bytes.
6. Writers SHOULD set `STREAMING` (directory bit 3) on large payload sections
   and SHOULD emit `StreamingPlan` when the file is `STREAMING_PLAN` flagged.

---

## 9. Model configuration, spec and compatibility records

### 9.1 ModelConfig (section 3, 128 bytes)

`count = 1`, `payload_version = 1`, `kind = 18`. Payload is exactly one
`ModelConfigRec`. Additional model metadata uses section 1 Meta keys.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QMCF"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 has_rope, bit1 tied_embeddings, bit2 moe, bit3 multimodal, bit4 sliding_window; bits5..15 zero |
| 8 | 4 | `model_type` | 0 decoder, 1 encoder, 2 seq2seq, 3 embedding, 4 moe_decoder, 5 reranker, 6 custom |
| 12 | 4 | `vocab_size` | MUST match tokenizer vocab when tokenizer present |
| 16 | 4 | `hidden_size` | > 0 |
| 20 | 4 | `intermediate_size` | > 0 |
| 24 | 4 | `num_layers` | 1..4096 |
| 28 | 4 | `num_heads` | > 0 |
| 32 | 4 | `num_kv_heads` | > 0 and `<= num_heads`; `num_heads % num_kv_heads == 0` |
| 36 | 4 | `head_dim` | > 0 |
| 40 | 4 | `max_position_embeddings` | > 0 |
| 44 | 4 | `rotary_dim` | 0 or even and `<= head_dim` |
| 48 | 4 | `rope_theta` | f32 finite > 0 |
| 52 | 4 | `rms_norm_eps` | f32 finite > 0 |
| 56 | 4 | `attention_dropout` | f32 finite in [0,1] |
| 60 | 4 | `initializer_range` | f32 finite > 0 |
| 64 | 4 | `bos_token_id` | token ID |
| 68 | 4 | `eos_token_id` | token ID |
| 72 | 4 | `pad_token_id` | token ID |
| 76 | 4 | `unk_token_id` | token ID |
| 80 | 4 | `tie_word_embeddings` | 0 or 1; MUST match flags bit1 |
| 84 | 4 | `sliding_window` | 0 = disabled, else > 0 |
| 88 | 4 | `sliding_window_pattern` | 0 or > 0 |
| 92 | 4 | `reserved0` | 0 |
| 96 | 4 | `tokenizer_config_crc32c` | section 16 payload CRC32C or 0 if absent |
| 100 | 4 | `model_fingerprint` | CRC32C over the canonical model-config bytes with this field zeroed |
| 104 | 4 | `num_experts` | 0 if not MoE; else MUST equal MoEConfig total/layer convention |
| 108 | 4 | `num_experts_per_tok` | top-k for MoE, else 0 |
| 112 | 4 | `default_quant_scheme` | quant scheme code (section 11) or 0 |
| 116 | 4 | `norm_version` | 0 = v2 RMSNorm/LayerNorm policy, 1.. reserved |
| 120 | 4 | `reserved1` | 0 |
| 124 | 4 | `reserved2` | 0 |

If tokenizer sections are present, token IDs above must be `< vocab_size`.
If MoE sections are present (`flags` bit2), section 40 MUST be present and
`num_experts_per_tok == MoEConfig.top_k`.

### 9.2 ModelSpec (section 4)

`count = 1`, `kind = 18`, `payload_version = 1`.

`ModelSpecHeader` (32 bytes) followed immediately at `content_offset` by
`content_len` bytes of canonical model-spec source or normalized declaration
(UTF-8; MUST be valid UTF-8). `content_offset` MUST equal 32; `content_crc32c`
is CRC32C of the content bytes. If `content_len == 0`, the section is header
only with CRC 0.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QMSP"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 normalized; others 0 |
| 8 | 4 | `language_version` | `1` = `model-spec-language.md` v1 |
| 12 | 4 | `content_crc32c` | CRC32C over content bytes |
| 16 | 8 | `content_offset` | MUST be `32` |
| 24 | 8 | `content_len` | content bytes |

### 9.3 TokenizerCompat (section 20, 64 bytes)

Present when tokenizer sections 16–19 are present and a model config, index
or both may bind to them. `count = 1`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QTCX"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 has_merges, bit1 has_scores, bit2 has_index, bits3..15 zero |
| 8 | 4 | `tokenizer_config_crc32c` | CRC32C of section 16 payload |
| 12 | 4 | `vocab_crc32c` | CRC32C of section 17 payload |
| 16 | 4 | `merges_crc32c` | CRC32C of section 18 payload, else 0 |
| 20 | 4 | `scores_crc32c` | CRC32C of section 19 payload, else 0 |
| 24 | 4 | `model_config_crc32c` | CRC32C of section 3 payload, or 0 |
| 28 | 4 | `index_config_crc32c` | CRC32C of section 64 payload, or 0 |
| 32 | 4 | `special_token_count` | MUST be `12` for v2/v3 tokenizer layout |
| 36 | 4 | `vocab_size` | MUST equal TokenizerConfig.vocab_size |
| 40 | 4 | `byte_token_start` | MUST be `12` |
| 44 | 4 | `byte_token_end` | MUST be `267` |
| 48 | 8 | `tokenizer_fingerprint` | FNV-1a 64 over concatenation of section 16,17,18(if present),19 payloads in that order |
| 56 | 4 | `norm_version` | copy of TokenizerConfig.norm_version |
| 60 | 4 | `reserved0` | 0 |

The tokenizer layouts themselves are v2 sections 16–19 unchanged; see
`qbin-v2.md` §12 and `tokenizer.md`. Section 17 must be present and match
`vocab_size`; `vocab_crc32c` in TokenizerConfig must match section 17 bytes.

### 9.4 IndexBinding (section 71, 64 bytes)

Binds an inverted index (64–70) to the tokenizer and model it was built with.
`count = 1`; present when both index and tokenizer sections exist. Index
sections 64–70 keep v2 layouts.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QIBD"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | reserved 0 |
| 8 | 8 | `tokenizer_fingerprint` | MUST equal TokenizerCompat.tokenizer_fingerprint, or 0 if compat absent |
| 16 | 4 | `index_config_crc32c` | CRC32C of section 64 payload |
| 20 | 4 | `model_config_crc32c` | CRC32C of section 3 payload, or 0 |
| 24 | 4 | `doc_count` | MUST equal IndexConfig.doc_count |
| 28 | 4 | `vocab_size` | tokenizer vocab size, or 0 |
| 32 | 4 | `index_docs_crc32c` | CRC32C of section 65 payload |
| 36 | 4 | `postings_crc32c` | CRC32C of section 68 payload |
| 40 | 8 | `reserved0` | 0 |
| 48 | 8 | `reserved1` | 0 |
| 56 | 8 | `reserved2` | 0 |

If tokenizer sections exist, `TokenizerCompat.index_config_crc32c` must equal
section 64's directory CRC32C and the index's `tokenizer_crc` must equal the
section 16 payload CRC32C (v2 rule). Token IDs in TermRec/vocab must be
`< vocab_size` where token-ID semantics are used.

### 9.5 BuildProvenance (section 8, 48 bytes)

`count = 1`, optional informational record.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QBPV"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | reserved 0 |
| 8 | 4 | `compiler_name_str` | string ID |
| 12 | 4 | `compiler_version_str` | string ID |
| 16 | 4 | `source_manifest_str` | string ID |
| 20 | 4 | `build_flags` | bit0 deterministic, bit1 reproducible, others 0 |
| 24 | 8 | `build_unix` | informational Unix seconds |
| 32 | 4 | `target_arch_str` | string ID (e.g. `"x86_64"`, `"igpu:...`) |
| 36 | 4 | `reserved0` | 0 |
| 40 | 8 | `reserved1` | 0 |

### 9.6 MigrationHints (section 9, 32 bytes)

Optional record emitted by migration tools (not required for normal v3
files). `count = 1`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QMIH"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 lossless, bit1 added_section_graph, bit2 upgraded_tensors; others 0 |
| 8 | 2 | `source_major` | source file major version |
| 10 | 2 | `source_minor` | source file minor version |
| 12 | 4 | `source_file_crc32c` | original `file_crc32c` (or 0) |
| 16 | 4 | `source_meta_crc32c` | original section 1 CRC (or 0) |
| 20 | 2 | `target_major` | `3` |
| 22 | 2 | `target_minor` | `0` |
| 24 | 4 | `migrated_section_count` | number of sections carried from source |
| 28 | 4 | `reserved0` | 0 |

---

## 10. Section graph and references (section 5)

Section 5 is REQUIRED in every v3 file and MUST have `REQUIRED` set in its
directory flags; `flags` bit4 (`HAS_SECTION_GRAPH`) MUST be 1. It describes
which sections depend on which other sections, and records typed references
between sections, enabling selective loading, streaming closure computation
and integrity checks.

Payload layout:

```text
SectionGraphHeader (48 bytes)
SectionNodeRec[node_count]      (24 bytes each)
zero padding to edges_off (8-byte)
SectionEdgeRec[edge_count]      (16 bytes each)
zero padding to refs_off (8-byte)
SectionRefRec[ref_count]        (24 bytes each)
```

Directory `count = node_count`.

`SectionGraphHeader` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QSGR"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 complete graph; bits1..15 zero |
| 8 | 4 | `node_count` | MUST equal directory `section_count` |
| 12 | 4 | `edge_count` | number of edge records |
| 16 | 4 | `ref_count` | number of reference records (0 allowed) |
| 20 | 4 | `reserved0` | 0 |
| 24 | 8 | `nodes_off` | MUST be `48` |
| 32 | 8 | `edges_off` | MUST be `align8(nodes_off + node_count*24)` |
| 40 | 8 | `refs_off` | MUST be `align8(edges_off + edge_count*16)` |

`SectionNodeRec` (24 bytes). Nodes are sorted by ascending `section_id`;
one node exists for every directory entry including section 5 itself. Node
index is the position in this array.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `section_id` | directory section ID |
| 4 | 2 | `kind` | copy of directory `kind` |
| 6 | 2 | `payload_version` | copy of directory `payload_version` |
| 8 | 4 | `dep_off` | first outgoing edge index for this node |
| 12 | 4 | `dep_count` | number of outgoing edges |
| 16 | 8 | `reserved0` | 0 |

An edge `(src_section, dst_section, relation)` means **`src_section` depends on
`dst_section`** (dst must be available/validated before src can be used).

`SectionEdgeRec` (16 bytes). For each node, its outgoing edges are a
contiguous slice `[dep_off, dep_off + dep_count)` sorted by ascending
`dst_section`, then ascending `relation`. Duplicate `(src,dst,relation)`
triples are invalid. Self edges and cycles are invalid (the graph must be a
DAG). `src_section` MUST equal the owning node's `section_id`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `src_section` | dependent section ID |
| 4 | 4 | `dst_section` | dependency section ID |
| 8 | 2 | `relation` | see table |
| 10 | 2 | `flags` | bit0 `OPTIONAL`; bits1..15 zero |
| 12 | 4 | `aux` | relation-specific auxiliary value, else 0 |

| relation | name | meaning |
|---:|---|---|
| 0 | reserved | invalid |
| 1 | `CONTAINS` | payload is embedded/owned by dst (e.g. data section) |
| 2 | `REFERENCES` | src references records/strings/tensors in dst |
| 3 | `PATCHES` | src (delta/adapter/fast-weight) modifies dst |
| 4 | `DERIVED_FROM` | src derived from dst (cache/checkpoint/migration) |
| 5 | `INDEX_FOR` | src index binds to dst (model/tokenizer) |
| 6 | `ADAPTER_FOR` | adapter section targets base model/tensors |
| 7 | `CACHE_FOR` | cache section caches dst model/graph states |
| 8 | `CHECKPOINT_FOR` | training state checkpoint/rollback for dst |
| 9 | `STREAM_FROM` | streaming plan/layout describes chunks in dst |
| 10 | `KERNEL_FOR` | fused/selection/offload hints refer to dst graph/tensors |
| 11 | `INTEGRITY_FOR` | manifest/signature covers dst section |
| 12..65535 | reserved | MUST be rejected |

Rules:

- For every node, `dep_off + dep_count <= edge_count` without overflow; the
  node slices MUST be contiguous, ordered by node index and cover all edges
  exactly once.
- `dst_section` MUST exist in the directory. If it is absent, the edge MUST
  have `OPTIONAL` set; otherwise `bad_section_graph`.
- The required closure of a section (transitively following all non-optional
  edges) determines the set of sections a selective reader must validate
  before using that section. Cycle detection is iterative (no recursion).
- Known v3 writer MUST emit at least the structural edges it relies on:
  section 32/48/49/50/51/52/53/54 reference section 2 (strings) and section 33
  where used; section 5's own node has `dep_count == 0`.

`SectionRefRec` (24 bytes). Sorted by ascending `(from_section, to_section,
kind, ref_index)`, unique. It records concrete record-level references used
cross-section. `ref_kind` meanings are fixed per table; `to_section` must
exist.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `from_section` | section containing the reference |
| 4 | 4 | `to_section` | referenced section |
| 8 | 2 | `kind` | 1 tensor, 2 graph node, 3 adapter, 4 cache, 5 training, 6 kernel, 7 model config, 8 tokenizer, 9 index; 10..65535 reserved |
| 10 | 2 | `flags` | bit0 optional; bits1..15 zero |
| 12 | 4 | `ref_index` | record index inside `from_section` |
| 16 | 8 | `aux` | target record index or 0 if section-level |

If `to_section` is absent the ref MUST be flagged optional. `ref_index` must be
within the declared record count of `from_section` when that count is fixed.

---

## 11. Tensor directory v3 and tensor codecs

### 11.1 TensorDirectory (section 32, payload_version 2)

`count = tensor_count`, `kind = 4`. Payload:
`TensorDirHeaderV3` (48 B) then `tensor_count` descriptors of 256 bytes,
then optional zero padding. Descriptors are sorted by ascending tensor name
bytes (unsigned) for deterministic builds; tensor ID is descriptor index and
must equal `TensorDescV3.tensor_id`. Descriptor table begins at offset 48
(64-byte aligned section start makes table start +48; records are 256 bytes
and fields are little-endian; implementers may parse explicitly; natural
alignment of fields is maintained relative to the record).

`TensorDirHeaderV3` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QTEN"` |
| 4 | 2 | `version` | `2` |
| 6 | 2 | `flags` | bit0 `LE` MUST be 1; bits1..15 zero |
| 8 | 4 | `tensor_count` | number of descriptors (`count`) |
| 12 | 4 | `descriptor_size` | MUST be `256` |
| 16 | 4 | `header_crc32c` | CRC32C over these 48 bytes with field zeroed |
| 20 | 4 | `table_crc32c` | CRC32C over `tensor_count * 256` descriptor bytes |
| 24 | 8 | `reserved0` | 0 |
| 32 | 8 | `reserved1` | 0 |
| 40 | 8 | `reserved2` | 0 |

`TensorDescV3` (256 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `name_str` | non-empty unique string ID |
| 4 | 2 | `dtype` | dtype code, see 11.3 |
| 6 | 2 | `layout` | 0 row-major, 1 column-major |
| 8 | 1 | `rank` | 1..8 |
| 9 | 1 | `quant_scheme` | see 11.4 |
| 10 | 1 | `quant_axis` | axis for per-channel/per-expert; 0 otherwise |
| 11 | 1 | `storage_flags` | bit0 constant, bit1 trainable, bit2 has_zero_points, bit3 tied, bit4 sparse_view, bit5 moe_weight, bit6 fast_weight, bit7 adapter_weight |
| 12 | 4 | `quant_group_size` | scheme 3/5/6 group size; 0 otherwise |
| 16 | 1 | `scale_format` | 0 f32, 1 f16, 2 e8m0 (scheme 5 only) |
| 17 | 1 | `zero_format` | 0 none, 1 i8, 2 i16, 3 i32, 4 f16 |
| 18 | 2 | `codec_flags` | bit0 symmetric, bit1 block_fp, bit2 per_expert, bit3 row_stride_padded, bit4 raw_integer, bits5..15 zero |
| 20 | 4 | `tensor_id` | MUST equal descriptor index |
| 24 | 4 | `data_section` | section ID holding data region; `0` only when sparse_view or zero size |
| 28 | 4 | `scales_section` | section ID holding scales; `0` if absent |
| 32 | 4 | `zero_points_section` | section ID holding zero points; `0` if absent |
| 36 | 4 | `sparse_entry` | index into SparseDirectory when bit4 set; else `UINT32_MAX` |
| 40 | 64 | `dims[8]` | u64; `dims[i] > 0` for `i < rank`; rest MUST be 0 |
| 104 | 8 | `data_offset` | section-relative byte offset, multiple of 64 |
| 112 | 8 | `data_size` | payload bytes (see formula) |
| 120 | 8 | `scales_offset` | section-relative offset, multiple of 64; 0 if absent |
| 128 | 8 | `scales_size` | `scale_count * scale_width`, 0 if absent |
| 136 | 8 | `zero_points_offset` | section-relative offset, multiple of 64; 0 if absent |
| 144 | 8 | `zero_points_size` | `zero_count * zero_width`, 0 if absent |
| 152 | 8 | `storage_stride` | 0 = dense linear; else row stride in bytes (see 11.5) |
| 160 | 4 | `bandwidth_class` | 0..31, index into BandwidthHints; 0 default |
| 164 | 4 | `prefetch_priority` | lower runs first; default `UINT32_MAX` if unknown |
| 168 | 4 | `min_chunk_bytes` | 0 or multiple of 64; 0 means default 65536 |
| 172 | 4 | `max_chunk_bytes` | 0 or multiple of 64 >= min; 0 means default 4194304 |
| 176 | 8 | `stream_order` | deterministic tie-break order; default `UINT64_MAX` |
| 184 | 4 | `data_crc32c` | CRC32C over `data_size` data bytes (0 if size 0) |
| 188 | 4 | `scales_crc32c` | CRC32C over `scales_size` bytes (0 if absent) |
| 192 | 4 | `zp_crc32c` | CRC32C over `zero_points_size` bytes (0 if absent) |
| 196 | 4 | `expert_id` | global expert ID when bit5 set, else `UINT32_MAX` |
| 200 | 4 | `moe_layer_id` | layer ID when bit5 set, else `UINT32_MAX` |
| 204 | 4 | `reserved0` | 0 |
| 208 | 48 | `reserved1[6]` | 0 |

Notes:

- `storage_flags` bit3 (`tied`) is permitted in v3 only when the descriptor's
  `data_section == 0`, `data_size == 0`, and `sparse_entry` is UINT32_MAX is
  NOT used; tied tensors are represented by a reference in section 5 or graph
  metadata and MUST NOT alias another descriptor's bytes implicitly. Prefer
  not emitting tied in v3.0 writers; readers may accept and resolve via
  SectionRef/Graph.
- `data_section` may be 33, 36, 122, 138, 146 or any section whose layout
  designates a tensor blob for the owning context. For normal model tensors
  it is 33. The referenced section MUST exist and be a BLOB (or known blob
  section); the section's `kind` does not restrict data reference beyond the
  section's own spec.
- Offsets/sizes of the data/scales/zp regions MUST lie inside the referenced
  section (`offset + size <= section.size`), must not overflow, and regions
  referenced by one descriptor MUST NOT overlap each other or any region
  referenced by another descriptor in the same section. Scale/zero regions
  are 64-byte aligned; data region is 64-byte aligned. Padding bytes between
  regions in the same section are zero.
- `data_crc32c`, `scales_crc32c`, `zp_crc32c` MUST match the referenced bytes.
  In lazy mode CRC checks may be deferred until the tensor is streamed, but
  must occur before exposing any bytes.
- Tensor names are unique and non-empty. `rank` is 1..8; all `dims[0..rank-1]`
  > 0; `dims[rank..7] == 0`. `elems = prod(dims)` MUST fit `u64` and be
  `<= 2^48`.

### 11.2 Section 33 TensorData (payload_version 2)

Raw blob section (`BLOB`; `count = 0`, `size` is payload bytes). No inner
header. It holds 64-byte-aligned regions referenced by `TensorDescV3`
(and optionally by other data-driven sections). All accesses are read-only
zero-copy spans. Quantization/dequantization is performed by kernels.

### 11.3 Dtype codes and byte-size formulas

v2 codes 1..6 are preserved exactly. v3 adds codes 7..19.

| code | name | bits | bytes / formula | value semantics |
|---:|---|---:|---|---|
| 0 | reserved | - | invalid | - |
| 1 | `f32` | 32 | `4 * elems` | IEEE 754 binary32 little-endian |
| 2 | `f16` | 16 | `2 * elems` | IEEE 754 binary16 little-endian |
| 3 | `i8` | 8 | `elems` | signed int8 two's complement |
| 4 | `i4` | 4 | `ceil(elems / 2)` | packed signed 4-bit, low nibble even |
| 5 | `i32` | 32 | `4 * elems` | signed int32 little-endian |
| 6 | `u8` | 8 | `elems` | unsigned uint8 |
| 7 | `bf16` | 16 | `2 * elems` | bfloat16 (binary32 top 16 bits) |
| 8 | `i16` | 16 | `2 * elems` | signed int16 |
| 9 | `u16` | 16 | `2 * elems` | unsigned uint16 |
| 10 | `u32` | 32 | `4 * elems` | unsigned uint32 |
| 11 | `i64` | 64 | `8 * elems` | signed int64 |
| 12 | `u64` | 64 | `8 * elems` | unsigned uint64 |
| 13 | `f8_e4m3` | 8 | `elems` | sign bit7, exp bits6..3 (bias 7), mantissa bits2..0; `0x7F`/`0xFF` NaN |
| 14 | `f8_e5m2` | 8 | `elems` | sign bit7, exp bits6..2 (bias 15), mantissa bits1..0; exp 31 is Inf/NaN |
| 15 | `i2` | 2 | `ceil(elems / 4)` | packed signed 2-bit |
| 16 | `i3` | 3 | `ceil(3 * elems / 8)` | packed signed 3-bit |
| 17 | `u2` | 2 | `ceil(elems / 4)` | packed unsigned 2-bit |
| 18 | `u3` | 3 | `ceil(3 * elems / 8)` | packed unsigned 3-bit |
| 19 | `u4` | 4 | `ceil(elems / 2)` | packed unsigned 4-bit, low nibble even |
| 20..65535 | reserved | - | invalid | reject |

Packing rules (logical linear element index `i` in row-major relative to
layout; for column-major, linear index follows the layout's contiguous axis):

- **i2/u2**: element `i` occupies bits `[2*(i mod 4), 2*(i mod 4)+2)` of
  byte `i / 4`; lowest bits are the earliest element. Signed i2 is two's
  complement in `[-2, 1]`; unsigned u2 in `[0, 3]`. If `elems` is not a
  multiple of 4, unused high bits of the final byte MUST be 0.
- **i3/u3**: bit stream ordered little-endian. Element `i` occupies bits
  `[3*i, 3*i+3)` where bit `b` is bit `b mod 8` of byte `b / 8` (LSB is bit
  0 of the byte). Signed i3 is two's complement in `[-4, 3]`; unsigned u3 in
  `[0, 7]`. Unused bits past `3*elems` in the final byte MUST be 0.
- **i4/u4**: element `i` occupies the low nibble (`bits 0..3`) of byte `i/2`
  when `i` is even and the high nibble (`bits 4..7`) when odd. Signed i4 is
  `[-8, 7]`; unsigned u4 is `[0, 15]`. Odd final high nibble MUST be 0.
- **i8/u8/f8**: element `i` is byte `i`.
- Multi-byte types are little-endian element-by-element.

NaN/Inf are not permitted in weight tensors with `storage_flags` bit0
(constant) or loaded as model weights; readers MAY reject non-finite f16/f32/
bf16/f8 values in constant/weight tensors during optional deep validation.

### 11.4 Quantization schemes, per-group scales and zero points

`quant_scheme` codes:

| code | name | storage dtypes allowed | scales | zero points |
|---:|---|---|---|---|
| 0 | `none` | all | none | none |
| 1 | `per_tensor_affine` | i2, i3, i4, i8, i16 | 1 | 1 (required) |
| 2 | `per_channel_affine` | i2, i3, i4, i8, i16 | `dims[axis]` | same (required) |
| 3 | `per_group_affine` | i2, i3, i4, i8, i16 | `group_count` | same (required) |
| 4 | `per_expert_affine` | i2, i3, i4, i8, i16 | `dims[0]` | same (required) |
| 5 | `block_fp` | i8, i16 | `group_count` | optional (0 or same) |
| 6 | `per_group_symmetric` | i2, i3, i4, i8, i16 | `group_count` | none |
| 7 | `per_channel_symmetric` | i2, i3, i4, i8, i16 | `dims[axis]` | none |
| 8 | `per_tensor_symmetric` | i2, i3, i4, i8, i16 | 1 | none |
| 9..15 | reserved | invalid | - | - |
| 16..255 | experimental | invalid in v3.0 | - | - |

For v3 payload_version 2 schemes 1–4 require zero points: `storage_flags`
bit2 MUST be 1, `zero_format` MUST be 1, 2 or 3 (i8/i16/i32), `zero_points_size
= count * width`. Schemes 6–8 MUST have `zero_format = 0`, bit2 = 0, and
`zero_points_size = scales_size = 0`. Scheme 5 allows `zero_format = 0`
(symmetric block-fp, bit2=0) or 1/2/3 with bit2=1 and matching zp count. For
scheme 0, `scale_format = zero_format = 0`, `quant_group_size = 0`,
scale/zp sizes/offsets all 0, `codec_flags` bits0..4 zero except bit4 may be
0/1 for raw integer signal.

`quant_axis`:

- scheme 2 or 7: MUST be `< rank`; counts = `dims[quant_axis]`.
- scheme 4: MUST be 0; counts = `dims[0]` (one per expert along axis 0).
- schemes 3, 5, 6: MUST be `rank - 1`; `quant_group_size` MUST be a power of
  two in `[2, 4096]` (v2 pv1 compatibility uses `[16, 1024]` and its own
  count rule; see section 17). Let
  `rows = prod(dims[0..rank-2])` (or 1 when rank == 1),
  `cols = dims[rank-1]`,
  `groups_per_row = ceil(cols / quant_group_size)`,
  `group_count = rows * groups_per_row`.
  Groups are contiguous within each row along the last axis; the final group
  of a row may be partial. No group crosses a row boundary.
- scheme 1/8: axis MUST be 0; count = 1.
- For schemes 1–4, 6–8 scales are f32 (`scale_format=0`, width 4) or f16
  (`scale_format=1`, width 2); `scale_format=2` is invalid. For scheme 5
  scales may be f32 (0), f16 (1), or e8m0 (2, width 1).
- `e8m0` byte `e`: value is `2^(int(e) - 127)` for `e in 0..254`; `e == 255`
  is invalid (no NaN/Inf in weights). Decode using exact power-of-two scaling.

`scales_size == scale_count * scale_width`; `zero_points_size ==
zero_count * zero_width`; `scale_count == zero_count` whenever zero points
are present. `scales_offset`/`zero_points_offset` are 0 when absent; when
present they are 64-byte aligned and `size > 0`.

Scale values MUST be finite positive normal numbers (zero, negative, NaN and
Inf are invalid). Zero points decode as signed integers of `zero_format`; for
the storage dtype with signed range `[qmin, qmax]` (i2 `[-2,1]`, i3 `[-4,3]`,
i4 `[-8,7]`, i8 `[-128,127]`, i16 `[-32768,32767]`), each zero point MUST lie
in `[qmin, qmax]`; additionally its value must be representable in
`zero_format`'s signed width (for example i8 zero_format cannot represent
-129, and i16 storage needs zero_format 2/3 unless values fit in i8).

Quantization/dequantization formulas (per element in group/channel):

```text
affine:     q = clamp(round_half_even(x / scale) + zp, qmin, qmax)
            x = (q - zp) * scale
symmetric:  q = clamp(round_half_even(x / scale), qmin_s, qmax_s)
            x = q * scale
```

For symmetric schemes `qmin_s = -(2^(bits-1) - 1)`? To preserve v2 convention
and representability: use `qmin_s = qmin + 1`, `qmax_s = qmax` for signed
two's-complement dtypes (i8 `[-127,127]`, i4 `[-7,7]`, i3 `[-3,3]`, i2
`[-1,1]`), with zero point implicitly 0. For block-fp with zero_format=0 the
same symmetric formula applies; with zero points present the affine formula
applies (`x = (q - zp) * scale`, scale is the block exponent/value).
`round_half_even` is round-to-nearest ties-to-even. Dequantization is in
kernels, never in the loader.

### 11.5 Storage stride and layout

- `layout = 0` row-major: last dimension contiguous. `layout = 1`
  column-major: first dimension contiguous. Descriptor offsets always point
  to the start of the payload; linear element indexing follows layout.
- `storage_stride == 0`: payload is densely packed linearly in layout order,
  `data_size` equals the formula in 11.3.
- `storage_stride != 0` (bit3 `row_stride_padded` MUST be 1): only valid for
  `layout = 0` and `rank >= 2`. Let `row_elems = dims[rank-1]`,
  `rows = elems / row_elems`. `storage_stride` MUST be a multiple of 64 and
  `>= ceil(row_elems * bits / 8)`. Each row starts at row index * stride
  bytes; `data_size` MUST equal `rows * storage_stride`. Padding bytes in each
  row MUST be zero. For column-major or rank 1, `storage_stride` MUST be 0.

### 11.6 Tensor descriptor validation summary

Readers reject (`bad_tensor` / `bad_quant` / `bad_codec`): bad header magic/
version/flags/size/CRC, descriptor size/count, duplicate/empty names,
rank/dims violations, unsupported dtype/scheme, invalid scheme/dtype/axis/
group combinations, wrong data/scales/zp sizes or counts, misaligned offsets,
out-of-section or overlapping regions, CRC mismatch, nonpositive/nonfinite
scales, out-of-range zero points, invalid e8m0 byte 255, sparse_view rules,
and unsupported payload versions.

---

## 12. Sparse tensor blocks (sections 34–36)

Sparse tensors are stored in three sections: a directory (34), an index blob
(35) and a value blob (36). A sparse tensor used by a graph is exposed through
a `TensorDescV3` with `storage_flags` bit4 (`sparse_view`) set, whose
`sparse_entry` indexes section 34 and whose `dtype`, `rank` and `dims` MUST
match the `SparseDesc`. In that case the TensorDesc has `data_section = 0`,
`data_offset = data_size = scales_offset = scales_size = zp_offset = zp_size
= 0`, `quant_scheme = 0`, and `sparse_entry != UINT32_MAX`.

Sparse descriptors may also exist without a TensorDesc (then `tensor_id` in
the sparse descriptor is `UINT32_MAX`); such entries are addressable by ID
through the sparse section only.

### 12.1 SparseDirHeader (section 34 header, 32 bytes)

`count = sparse_count`, `kind = 10`, `payload_version = 1`. Payload:
`SparseDirHeader` (32 B) + `sparse_count` `SparseDesc` records of 160 bytes.
Records are sorted by ascending `id` (`id == record index`).

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QSPR"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 has_coo, bit1 has_csr, bit2 has_csc, bit3 has_block; others 0 (informational consistency) |
| 8 | 4 | `entry_count` | MUST equal directory `count` |
| 12 | 4 | `header_size` | MUST be `32` |
| 16 | 8 | `index_data_size` | MUST equal section 35 `size` (or max end; see below) |
| 24 | 8 | `value_data_size` | MUST equal section 36 `size` |

For v3.0 `index_data_size` MUST equal section 35's payload size and
`value_data_size` MUST equal section 36's payload size, both present when
`entry_count > 0` (optional empty sections MAY be omitted when count is 0).

### 12.2 SparseDesc (160 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `id` | sparse entry index; MUST equal record index |
| 4 | 4 | `name_str` | unique non-empty name string ID |
| 8 | 2 | `dtype` | storage dtype (11.3); unsigned/signed integer or float; raw storage only |
| 10 | 1 | `rank` | 2..8 for sparse (CSR/CSC require 2; COO/BLOCK 2..8) |
| 11 | 1 | `format` | 0 COO, 1 CSR, 2 CSC, 3 BLOCK_COO; 4..255 reserved/invalid |
| 12 | 4 | `flags` | bit0 sorted_indices, bit1 unique_indices, bit2 canonical_values, bit3 explicit_zeros; bits4..31 zero |
| 16 | 64 | `dims[8]` | u64; >0 for `i < rank`, rest 0 |
| 80 | 4 | `index_section` | MUST be `35` |
| 84 | 4 | `value_section` | MUST be `36` |
| 88 | 8 | `index_offset` | section-relative, multiple of 64 |
| 96 | 8 | `index_size` | bytes |
| 104 | 8 | `value_offset` | section-relative, multiple of 64 |
| 112 | 8 | `value_size` | bytes |
| 120 | 8 | `nnz` | number of index entries / blocks (or stored logical elements; see below) |
| 128 | 4 | `block_dim0` | BLOCK format only: block extent along axis 0; else 0 |
| 132 | 4 | `block_dim1` | BLOCK format only: block extent along axis 1; else 0 |
| 136 | 4 | `index_width` | coordinate/offset width in bytes: 1, 2, 4 or 8; 0 = uvarint (not used in v3.0) |
| 140 | 4 | `index_crc32c` | CRC32C over `index_size` bytes |
| 144 | 4 | `value_crc32c` | CRC32C over `value_size` bytes |
| 148 | 4 | `reserved0` | 0 |
| 152 | 8 | `reserved1` | 0 |

Sparse values use raw storage dtype only (`quant_scheme = 0`); quantization
of sparse values is reserved for a future minor version.

Formats (all index coords/offsets little-endian in `index_width` bytes; values
are packed in storage dtype row-major in linear element order unless layout
says block):

- **COO (0)**: `nnz` index records, each record is `rank` coordinates
  (`rank * index_width` bytes). Coordinate `k` uses axis `k`. All coordinates
  `< dims[k]`. Values contain `nnz` elements (packed dtype). If bit0
  `sorted_indices`: records sorted lexicographically by
  `(coord[0],...,coord[rank-1])`; if bit1 `unique_indices`: no duplicate
  coordinate tuples. Require both for canonical writers. If storage is i2/
  i3/i4/u* values are densely packed over the `nnz` stored elements (not over
  the full logical tensor).
- **CSR (1)**: rank MUST be 2; dims = `[rows, cols]`. Index blob begins with
  `rows + 1` row offsets of `index_width` bytes, strictly nondecreasing with
  `offsets[0] == 0` and `offsets[rows] == nnz`, followed by `nnz` column
  indices `col < cols`. `index_size = (rows + 1 + nnz) * index_width`;
  values contain `nnz` elements. If sorted_indices, each row's columns
  strictly ascend when unique.
- **CSC (2)**: rank MUST be 2; dims = `[rows, cols]`. Index blob begins with
  `cols + 1` column offsets, then `nnz` row indices `< rows`.
  `index_size = (cols + 1 + nnz) * index_width`; values `nnz` elements.
- **BLOCK_COO (3)**: rank MUST be 2; dims = `[rows, cols]`;
  `block_dim0 > 0`, `block_dim1 > 0`; `grid_rows = ceil(rows/block_dim0)`,
  `grid_cols = ceil(cols/block_dim1)`. Index blob is `nnz` records of two
  block coordinates `(block_row, block_col)` each `index_width` bytes, with
  `block_row < grid_rows`, `block_col < grid_cols`. Value blob is `nnz`
  dense blocks, each `block_dim0 * block_dim1` elements packed in dtype in
  row-major block order; `value_size = nnz * packed_bytes(block_dim0 *
  block_dim1)`. Blocks at the right/bottom edge are still stored at full
  block size; positions outside `dims` are ignored/zero-padded. The `nnz`
  field counts blocks for BLOCK and logical stored entries for COO/CSR/CSC.

Validation rejects wrong `index_size`/`value_size`/`nnz` relations,
coordinates out of range, unsorted/duplicate indices when flags promise them,
non-monotonic CSR/CSC offsets, zero/oversized block dims, misaligned/overlapping
regions, CRC mismatches, and sparse_view/TensorDesc mismatches. Limits in
section 23 apply.

---

## 13. MoE expert tables (sections 40–43)

MoE sections describe routed mixture-of-experts topology; expert weight
payloads live in the TensorDirectory as ordinary `TensorDescV3` entries with
`storage_flags` bit5 (`moe_weight`) and valid `expert_id`/`moe_layer_id`.
Section 40 is the config; 41 per-layer routing records; 42 global expert
records; 43 an optional flattened `(expert, slot) -> tensor` map for kernels
and streaming loaders.

### 13.1 MoEConfig (section 40, 64 bytes)

`count = 1`, `payload_version = 1`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QMOC"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 topk_enabled (MUST 1), bit1 shared_expert, bit2 expert_parallel, bit3 capacity_limit, bits4..15 zero |
| 8 | 4 | `layer_count` | MUST equal section 41 `count` |
| 12 | 4 | `expert_count_total` | sum of per-layer expert counts; `<= 2^20` |
| 16 | 4 | `top_k` | 1..64; MUST be `<=` every layer's `expert_count` |
| 20 | 4 | `capacity_factor` | f32 finite `> 0` (default 1.25) |
| 24 | 4 | `aux_loss_coeff` | f32 finite `>= 0` |
| 28 | 4 | `jitter_eps` | f32 finite `>= 0` |
| 32 | 4 | `router_dtype` | dtype code (usually f32/f16/bf16) |
| 36 | 4 | `hidden_size` | > 0 |
| 40 | 4 | `expert_hidden_size` | > 0 |
| 44 | 4 | `max_tokens_per_expert` | 0 = unbounded else > 0 |
| 48 | 4 | `shared_expert_count` | 0 if not shared; else > 0 |
| 52 | 4 | `norm_topk_prob` | 0 or 1 |
| 56 | 4 | `reserved0` | 0 |
| 60 | 4 | `reserved1` | 0 |

If ModelConfig flags bit2 (moe) is set, `num_experts` must equal the per-layer
expert count (all layers same count) or the maximum per-layer count when
layers differ; `num_experts_per_tok == top_k`. Layers may have different
expert counts; `expert_count_total` is their sum.

### 13.2 MoELayerTable (section 41, `MoELayerRec`, 64 bytes)

`count = layer_count`. Records sorted by ascending `layer_id` (unique,
`0..layer_count-1` unless sparse layer IDs are used; IDs MUST be strictly
ascending and `< 2^16`).

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `layer_id` | layer index (unique ascending) |
| 4 | 4 | `router_tensor` | tensor ID of router/gate weights `[hidden, experts]` or `UINT32_MAX` if graph-provided |
| 8 | 4 | `expert_off` | first record index in section 42 |
| 12 | 4 | `expert_count` | number of experts for this layer (`> 0`) |
| 16 | 4 | `shared_tensor` | shared-expert tensor ID or `UINT32_MAX` |
| 20 | 4 | `top_k` | layer top-k; 0 = inherit config, else 1..64 and `<= expert_count` |
| 24 | 4 | `activation_op` | op ID for expert activation (built-in ID from 14.2) |
| 28 | 4 | `flags` | bit0 shared_expert, bit1 capacity, bit2 dropless, others 0 |
| 32 | 8 | `reserved0` | 0 |
| 40 | 8 | `reserved1` | 0 |
| 48 | 8 | `reserved2` | 0 |
| 56 | 8 | `reserved3` | 0 |

Layer slices `[expert_off, expert_off + expert_count)` in section 42 MUST be
contiguous in layer order, non-overlapping, and together cover all section 42
records. Every referenced tensor ID must exist, have rank 2 or 3 as
appropriate, and `moe_weight` storage flag set when referenced from an expert
record.

### 13.3 MoEExpertTable (section 42, `MoEExpertRec`, 96 bytes)

`count = expert_count_total`. Records sorted by ascending
`(layer_id, local_index)` and global `expert_id` is dense `0..count-1` assigned
in layer order unless explicit IDs are used; IDs MUST be unique ascending.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `expert_id` | global expert ID; unique |
| 4 | 4 | `layer_id` | owning layer ID |
| 8 | 4 | `local_index` | expert index within layer `[0, layer.expert_count)`; unique per layer |
| 12 | 4 | `w1_tensor` | gate/up projection tensor ID or `UINT32_MAX` |
| 16 | 4 | `w2_tensor` | down projection tensor ID or `UINT32_MAX` |
| 20 | 4 | `w3_tensor` | optional second up projection (gated MLP) or `UINT32_MAX` |
| 24 | 4 | `bias_tensor` | optional bias tensor ID or `UINT32_MAX` |
| 28 | 4 | `flags` | bit0 active, bit1 shared, bit2 quantized, bits3..31 zero |
| 32 | 8 | `reserved0` | 0 |
| 40 | 8 | `reserved1` | 0 |
| 48 | 8 | `reserved2` | 0 |
| 56 | 8 | `reserved3` | 0 |
| 64 | 8 | `reserved4` | 0 |
| 72 | 8 | `reserved5` | 0 |
| 80 | 8 | `reserved6` | 0 |
| 88 | 8 | `reserved7` | 0 |

At least `w1_tensor` and `w2_tensor` must be valid tensor IDs for active
experts; `UINT32_MAX` is allowed only for an absent optional tensor or when
the weight is supplied by an adapter/fast-weight/streaming section and
flagged accordingly (a reader MUST reject an active expert with no valid
w1/w2 unless a matching adapter/fast-weight target exists). Tensor descriptors
referenced here MUST have `expert_id == this.expert_id` and `moe_layer_id ==
this.layer_id` when bit5 (`moe_weight`) is set.

### 13.4 MoEExpertTensorMap (section 43, `MoETensorMapRec`, 32 bytes)

Optional flattened map for kernels: `count = map_count`; records sorted by
ascending `(expert_id, slot)` unique.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `expert_id` | valid expert ID from section 42 |
| 4 | 4 | `slot` | 0 w1, 1 w2, 2 w3, 3 bias, 4 router, 5 shared, 6 scales, 7 zero_points; 8.. reserved |
| 8 | 4 | `tensor_id` | valid tensor ID in TensorDirectory |
| 12 | 4 | `tensor_section` | section ID containing data (usually 33) |
| 16 | 8 | `data_offset` | optional override offset into tensor_section (0 = use descriptor) |
| 24 | 4 | `flags` | bit0 override_offset, bits1..31 zero |
| 28 | 4 | `reserved0` | 0 |

Every `(expert_id, slot)` pair from 0..3 used by active experts SHOULD be
present in this map; if present it must agree with section 42 (same tensor
ID) unless bit0 override_offset is used with a valid tensor. Map validation
checks expert existence, slot range, tensor existence, and override offset/
size bounds.

---

## 14. Graph v3, op registry and subgraphs

v3 uses existing graph section IDs 48–52 with upgraded payload versions for
meta and nodes, plus sections 53 OpRegistry and 54 Subgraphs. Built-in op IDs
remain the 1..23 set defined by `neural-ir.md`; custom ops have IDs `>= 1000`
and MUST be described in section 53. IDs `24..999` are reserved/invalid.

### 14.1 GraphMeta (section 48, payload_version 2 = `GraphMetaV3`, 64 bytes)

`count = 1`. Payload is exactly 64 bytes.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QGRF"` |
| 4 | 2 | `version` | `2` |
| 6 | 2 | `flags` | bit0 TOPOLOGICALLY_SORTED (MUST 1), bit1 HAS_DYNAMIC_SHAPES, bit2 HAS_OP_REGISTRY, bit3 HAS_SUBGRAPHS, bit4 HAS_SECTION_REFS; bits5..15 zero |
| 8 | 4 | `node_count` | MUST equal section 49 count |
| 12 | 4 | `edge_count` | MUST equal section 50 count |
| 16 | 4 | `attr_count` | MUST equal section 51 count |
| 20 | 4 | `attr_data_size` | MUST equal section 52 size |
| 24 | 4 | `input_count` | number of built-in INPUT nodes |
| 28 | 4 | `output_count` | number of built-in OUTPUT nodes |
| 32 | 4 | `op_count` | MUST equal section 53 count, or 0 if absent |
| 36 | 4 | `subgraph_count` | MUST equal section 54 count, or 0 if absent |
| 40 | 4 | `node_record_size` | MUST be `96` |
| 44 | 2 | `reserved0` | 0 |
| 46 | 2 | `reserved1` | 0 |
| 48 | 4 | `op_registry_crc32c` | CRC32C of section 53 payload, or 0 if absent |
| 52 | 4 | `subgraph_crc32c` | CRC32C of section 54 payload, or 0 if absent |
| 56 | 8 | `reserved2` | 0 |

If bit2 is set, section 53 is present and `op_count > 0`; if clear, section
53 may be absent and only built-in op IDs are valid. If bit3 is set, section
54 is present and `subgraph_count > 0`; if clear section 54 must be absent.

### 14.2 Built-in op IDs

Preserved from `neural-ir.md`: 1 INPUT, 2 OUTPUT, 3 CONST, 4 MATMUL,
5 LINEAR, 6 EMBEDDING, 7 LAYERNORM, 8 RMSNORM, 9 RELU, 10 GELU, 11 SILU,
12 SOFTMAX, 13 ATTENTION, 14 CROSS_ENTROPY, 15 MSE, 16 ADD, 17 MUL, 18 RESHAPE,
19 TRANSPOSE, 20 CONCAT, 21 CAST, 22 QUANTIZE, 23 DEQUANTIZE. Custom IDs start
at 1000 (`kFirstCustomOpId`). Semantics/attributes follow `neural-ir.md`.

### 14.3 GraphNodes (section 49, payload_version 2 = `GraphNodeV3`, 96 bytes)

`count = node_count`; node ID is record index.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `name_str` | unique non-empty node name string ID (no collision with tensor names) |
| 4 | 4 | `op_id` | 32-bit op ID (1..23 built-in, >=1000 custom) |
| 8 | 2 | `flags` | bit0 constant, bit1 trainable, bit2 dynamic_shape, bit3 fused, bit4 control_flow; bits5..15 zero |
| 10 | 2 | `reserved0` | 0 |
| 12 | 4 | `in_edge_off` | first incoming edge index in section 50 |
| 16 | 4 | `in_edge_count` | incoming edge count (arity) |
| 20 | 4 | `output_count` | output slots produced |
| 24 | 4 | `attr_off` | first attribute record index in section 51 |
| 28 | 4 | `attr_count` | attribute count |
| 32 | 4 | `tensor_ref` | bound tensor ID for CONST/INPUT/OUTPUT or `UINT32_MAX` |
| 36 | 4 | `subgraph_id` | referenced subgraph ID or `UINT32_MAX` |
| 40 | 4 | `kernel_hint_index` | index into section 155 or `UINT32_MAX` |
| 44 | 4 | `reserved1` | 0 |
| 48 | 48 | `reserved2[6]` | 0 |

Graph rules are v2 rules applied to this record: nodes topologically sorted
(`src_node < dst_node` for every edge), acyclic, incoming edges contiguous
and sorted by `(dst_node, dst_slot)`, one edge per input slot, exact arity
matching the op/registry (variadic CONCAT >= 1), at least one INPUT and one
OUTPUT, names unique, attr slices contiguous/sorted/unique, attrs valid for
the op and given in `neural-ir.md`/OpRegistry. GraphEdges (50), GraphAttrs
(51) and GraphAttrData (52) keep v2 byte layouts (`payload_version = 1`).
Node `output_count` must agree with graph edges; `tensor_ref` must name an
existing tensor when not `UINT32_MAX`; `subgraph_id` must exist in section 54
when not `UINT32_MAX`; `kernel_hint_index` must be `< section 155 hint_count`
when section 155 exists (else must be `UINT32_MAX`).

### 14.4 OpRegistry (section 53)

Payload: `OpRegistryHeader` (48 B) + `OpDescRec[op_count]` (64 B each) +
zero padding to `schema_off` (8-byte aligned) + `AttrSchemaRec[schema_count]`
(32 B each). `count = op_count`, `payload_version = 1`.

`OpRegistryHeader` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QOPR"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 deterministic; bits1..15 zero |
| 8 | 4 | `op_count` | MUST equal directory `count` |
| 12 | 4 | `schema_count` | number of AttrSchemaRec records |
| 16 | 4 | `desc_size` | MUST be `64` |
| 20 | 4 | `schema_size` | MUST be `32` |
| 24 | 8 | `desc_off` | MUST be `48` |
| 32 | 8 | `schema_off` | `align8(desc_off + op_count * 64)` |
| 40 | 8 | `reserved0` | 0 |

`OpDescRec` (64 bytes). Records sorted by ascending `op_id`; `op_id >= 1000`.
Built-in ops may be listed too (IDs 1..23) to override nothing; if listed they
must match the built-in schema exactly.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `op_id` | unique op ID (>= 1000, or built-in 1..23) |
| 4 | 4 | `name_str` | unique non-empty op name string ID |
| 8 | 2 | `min_arity` | minimum inputs |
| 10 | 2 | `max_arity` | maximum inputs; `>= min_arity`; `0` means variadic? use `65535` for variadic |
| 12 | 4 | `attr_schema_off` | index into AttrSchemaRec array |
| 16 | 4 | `attr_schema_count` | number of schema records for this op |
| 20 | 2 | `flags` | bit0 side_effect, bit1 deterministic, bit2 variadic, bit3 stateful; bits4..15 zero |
| 22 | 2 | `reserved0` | 0 |
| 24 | 8 | `reserved1` | 0 |
| 32 | 8 | `reserved2` | 0 |
| 40 | 8 | `reserved3` | 0 |
| 48 | 8 | `reserved4` | 0 |
| 56 | 8 | `reserved5` | 0 |

`AttrSchemaRec` (32 bytes), sorted by `(op_id, attr name unsigned bytes)`:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `name_str` | attribute name string ID (unique within op) |
| 4 | 4 | `op_id` | owning op ID |
| 8 | 1 | `attr_type` | v2 GraphAttr value_type 0..9 (u64,i64,f64,bool,string,tensor,u64[],i64[],f64[],u32[]) |
| 9 | 1 | `flags` | bit0 required, bit1 has_default, bit2 repeated, bits3..7 zero |
| 10 | 2 | `reserved0` | 0 |
| 12 | 4 | `reserved1` | 0 |
| 16 | 8 | `default_a` | default value `a` (same encoding as GraphAttr a) if has_default |
| 24 | 8 | `default_b` | default `b` if has_default, else 0 |

Op schema slices are contiguous and cover all schema records in op order.
`max_arity == 65535` marks variadic only when flags bit2 is set; otherwise
`max_arity` is a concrete upper bound and `min_arity <= max_arity`. Every
node whose `op_id` is not built-in MUST have a matching `OpDescRec`, and its
arity/attributes must satisfy that descriptor (`bad_op_registry` / `bad_graph`).

### 14.5 Subgraphs (section 54)

`SubgraphHeader` (16 bytes): magic `"QSGB"` (4), `version u16 = 1`,
`flags u16` (bit0 deterministic; rest 0), `count u32` (must equal directory
`count`), `reserved u32 = 0`. Followed by `SubgraphRec` (32 bytes each),
sorted by ascending `subgraph_id`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `subgraph_id` | unique ID referenced by GraphNodeV3.subgraph_id |
| 4 | 4 | `name_str` | string ID |
| 8 | 4 | `node_off` | first node index in section 49 |
| 12 | 4 | `node_count` | slice length; `node_off + node_count <= node_count(graph)` |
| 16 | 4 | `entry_node` | node ID inside graph (must lie in slice) |
| 20 | 4 | `flags` | bit0 exported, bit1 recursive/control-flow, others 0 |
| 24 | 4 | `reserved0` | 0 |
| 28 | 4 | `reserved1` | 0 |

Subgraph node slices MUST be non-overlapping and together contain only nodes
belonging to that subgraph; edges may cross subgraph boundaries only in the
forward direction and must remain acyclic. Subgraph IDs are unique;
`entry_node` must be an INPUT or the first topologically reachable node of the
slice. Recursion is never performed by validation; iterative cycle checks only.

---

## 15. Runtime caches: trace, reasoning cache and KV cache (sections 104–113)

All runtime cache sections are optional; when any member of a group is present
it must be self-consistent with its companions. Cache data sections are BLOB
payloads with 64-byte-aligned referenced slices and zero padding.

### 15.1 Trace (sections 104–106)

`TraceConfigRec` (section 104, 64 bytes, `count = 1`):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QTRC"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 captures tensors, bit1 captures graph, bit2 ring_buffer; bits3..15 zero |
| 8 | 4 | `event_count` | MUST equal section 105 `count` |
| 12 | 4 | `schema_hash` | CRC32C of a known trace schema or 0 |
| 16 | 4 | `mode` | 0 off, 1 events, 2 tensors, 3 full |
| 20 | 4 | `max_events` | 0 = unbounded else >= event_count |
| 24 | 8 | `start_unix_ns` | informational nanoseconds |
| 32 | 8 | `end_unix_ns` | >= start_unix_ns |
| 40 | 8 | `data_size` | MUST equal section 106 `size` |
| 48 | 8 | `reserved0` | 0 |
| 56 | 8 | `reserved1` | 0 |

`TraceEventRec` (section 105, 64 bytes, `count = event_count`):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `seq` | strictly increasing sequence number, unique |
| 8 | 8 | `timestamp_ns` | nondecreasing timestamp |
| 16 | 4 | `event_type` | 1 graph node, 2 kernel, 3 alloc, 4 cache, 5 sample, 6 custom |
| 20 | 4 | `node_id` | graph node ID or `UINT32_MAX` |
| 24 | 4 | `tensor_id` | tensor ID or `UINT32_MAX` |
| 28 | 4 | `kernel_id` | fused kernel ID or `UINT32_MAX` |
| 32 | 8 | `data_offset` | section 106 relative, multiple of 64; ignored if data_size 0 |
| 40 | 8 | `data_size` | payload bytes (0 allowed) |
| 48 | 4 | `flags` | bit0 error, bit1 truncated, others 0 |
| 52 | 4 | `payload_crc32c` | CRC32C over `data_size` bytes in section 106 (0 if none) |
| 56 | 4 | `thread_id` | informational |
| 60 | 4 | `reserved0` | 0 |

Data slices must lie inside section 106, not overlap, and be 64-byte aligned.
Events are sorted by ascending `seq`; `timestamp_ns` must be nondecreasing
within a thread (or globally when the writer chooses; validation checks global
nondecreasing as written in record order). If `mode` captures tensors, any
event with `data_size > 0` must reference an existing tensor when `tensor_id`
is not `UINT32_MAX`. Section 106 is optional when every `data_size == 0`.

### 15.2 Reasoning cache (sections 107–109)

`ReasoningCacheConfigRec` (section 107, 64 bytes, `count = 1`):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QRCC"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 persistent, bit1 ordered, bit2 lru; bits3..15 zero |
| 8 | 4 | `entry_count` | MUST equal section 108 `count` |
| 12 | 4 | `bucket_count` | > 0 (hash buckets, informational) |
| 16 | 4 | `cache_format` | 1 = exact-key residue cache; other values reserved |
| 20 | 4 | `max_entry_bytes` | > 0 per-entry cap |
| 24 | 4 | `model_config_crc32c` | ModelConfig payload CRC or 0 |
| 28 | 4 | `key_hash_seed` | 0 for FNV-1a default; must be 0 in v3.0 |
| 32 | 8 | `total_data_size` | MUST equal section 109 `size` |
| 40 | 8 | `created_unix` | informational |
| 48 | 8 | `reserved0` | 0 |
| 56 | 8 | `reserved1` | 0 |

`ReasoningCacheRec` (section 108, 64 bytes, `count = entry_count`):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `key_hash` | FNV-1a 64 of key bytes (`key_str`); MUST match |
| 8 | 4 | `key_str` | key string ID (non-empty) |
| 12 | 4 | `flags` | bit0 valid, bit1 pinned, bit2 lru, bits3..31 zero |
| 16 | 8 | `value_offset` | section 109 relative, multiple of 64 |
| 24 | 8 | `value_len` | > 0 and <= max_entry_bytes |
| 32 | 4 | `value_crc32c` | CRC32C over value bytes |
| 36 | 4 | `ref_count` | informational reference count |
| 40 | 8 | `created_unix` | informational |
| 48 | 8 | `last_used_unix` | informational |
| 56 | 8 | `reserved0` | 0 |

Entries sorted by ascending `(key_hash, key bytes unsigned)`; unique pairs;
keys unique. Value slices non-overlapping inside section 109 and 64-byte
aligned. `key_hash` uses offset basis `0xcbf29ce484222325`, prime
`0x100000001b3` over raw `key_str` bytes. Section 109 is optional only when
`entry_count == 0`.

### 15.3 KV-cache serialization (sections 110–113)

`KVCacheConfigRec` (section 110, 64 bytes, `count = 1`):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QKVC"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 paged, bit1 quantized, bit2 fp8_storage, bit3 persistent, bit4 shared_prefix; bits5..15 zero |
| 8 | 4 | `layer_count` | MUST equal section 111 `count`; 1..4096 |
| 12 | 4 | `head_count` | > 0; attention query heads (informational for KV) |
| 16 | 4 | `kv_head_count` | > 0 and `<= head_count` |
| 20 | 4 | `head_dim` | > 0, `<= 2048` |
| 24 | 4 | `max_seq_len` | > 0 |
| 28 | 4 | `page_size` | if paged: power of two in `[1,1024]`; if not paged: MUST be 0 |
| 32 | 4 | `dtype` | storage dtype code for K/V (typically f16, f32, bf16, f8_e4m3/f8_e5m2) |
| 36 | 4 | `quant_scheme` | 0 or scheme 1..8 (section 11) |
| 40 | 4 | `quant_group_size` | scheme 3/5/6 group size; 0 otherwise |
| 44 | 4 | `reserved0` | 0 |
| 48 | 8 | `index_size` | MUST equal section 112 `size` (0 if not paged and no index section) |
| 56 | 8 | `data_size` | MUST equal section 113 `size` |

`KVLayerRec` (section 111, 96 bytes, `count = layer_count`). Records sorted by
ascending `layer_id`; layer IDs unique in `0..layer_count-1` (v3.0 requires
dense 0-based layer IDs).

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `layer_id` | dense layer index |
| 4 | 4 | `dtype` | per-layer dtype; 0 = inherit config |
| 8 | 4 | `quant_scheme` | per-layer scheme; 0 = inherit config (0 when config unquantized) |
| 12 | 4 | `flags` | bit0 paged, bit1 has_k, bit2 has_v, bit3 quantized; bits4..31 zero |
| 16 | 8 | `k_offset` | section 113 relative, multiple of 64 |
| 24 | 8 | `k_size` | bytes |
| 32 | 8 | `v_offset` | section 113 relative, multiple of 64 |
| 40 | 8 | `v_size` | bytes |
| 48 | 8 | `scales_offset` | section 113 relative, multiple of 64; 0 if absent |
| 56 | 8 | `scales_size` | bytes, 0 if absent |
| 64 | 8 | `zp_offset` | section 113 relative, multiple of 64; 0 if absent |
| 72 | 8 | `zp_size` | bytes, 0 if absent |
| 80 | 4 | `k_crc32c` | CRC32C over K region bytes |
| 84 | 4 | `v_crc32c` | CRC32C over V region bytes |
| 88 | 4 | `page_table_off` | first `KVPageRec` index for this layer when paged, else `UINT32_MAX` |
| 92 | 4 | `reserved0` | 0 |

`KVPageRec` (section 112, 24 bytes, `count = page_count`):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `layer_id` | owning layer |
| 4 | 4 | `page_id` | page index within layer, `0..page_count_per_layer-1` |
| 8 | 4 | `token_start` | first token position |
| 12 | 4 | `token_count` | 1..page_size (or max_seq_len non-paged) |
| 16 | 4 | `flags` | bit0 valid, bit1 shared, bits2..31 zero |
| 20 | 4 | `crc32c` | CRC32C over concatenation of K page bytes then V page bytes |

Records sorted by ascending `(layer_id, page_id)` unique. If paged:
`page_count_per_layer = block_count / layer_count` (config `index_size`
implicitly determines `page_count = index_size / 24`; MUST divide evenly by
layer_count, and `page_count_per_layer > 0`). Per-page bytes:

```text
elem_size = byte width of layer dtype (section 11.3)
raw_page_bytes = kv_head_count * page_size * head_dim * elem_size
page_stride = align64(raw_page_bytes)
k_size = v_size = page_count_per_layer * page_stride
```

Each layer's K region and V region each hold `page_count_per_layer` pages at
`k_offset + page_id * page_stride` / `v_offset + page_id * page_stride`.
Within a page, token slot `t` (`0 <= t < token_count`) and KV head `h`
(`0 <= h < kv_head_count`) occupy `token_slot = t` at element offset
`((h * page_size) + t) * head_dim * elem_size` (elements packed in dtype).
`KVPageRec.token_start` must equal page_id * page_size and tokens per layer
must be non-overlapping and `< max_seq_len`. For non-paged cache (`flags` bit0
clear): exactly one page per layer with `token_start = 0`, `token_count =
max_seq_len`; `raw_page_bytes = kv_head_count * max_seq_len * head_dim *
elem_size`; `k_size = v_size = align64(raw_page_bytes)`; section 112 may be
absent (page_table_off = `UINT32_MAX`) or contain one record per layer.
`k_crc32c`/`v_crc32c` cover the full K/V region; page CRCs cover the raw K
bytes (up to `raw_page_bytes`, not padding) concatenated with raw V bytes.
Padding bytes are zero.

Quantized KV: `flags` bit3 and config `quant_scheme` must agree; `dtype` is
the raw storage dtype of K/V (e.g. i8 for int8 KV), `scales`/`zp` regions are
laid out per layer as K scales then V scales (each 64-byte aligned), with
grouping per section 11 over logical K/V shape `[kv_head_count, page_size,
head_dim]` per page (flattened over pages as rows) for paged caches, or
`[kv_head_count, max_seq_len, head_dim]` for non-paged. Scale/zero counts and
sizes must match section 11 formulas; `scales_size` covers K and V scales (each
64-byte aligned internally), `zp_size` similarly. In v3.0 there is no per-layer
scale/zero-point CRC field beyond the directory CRC of section 113; the
`scales_offset`/`zp_offset` regions MUST be validated for range, 64-byte
alignment, non-overlap, and formula-derived sizes matching `scales_size`/
`zp_size`, and are covered by the section 113 directory CRC. Readers reject
inconsistent layouts (`bad_kv_cache`).

---

## 16. Instant-train state, checkpoints, deltas and rollback (sections 120–127)

Training state forms a resumable snapshot plus optional optimizer state,
delta patches and rollback segments. All referenced tensor payload bytes live
in section 122 (checkpoint data) or 125 (delta data), 64-byte aligned,
non-overlapping, zero-padded. Tensor IDs refer to TensorDirectory.

### 16.1 TrainState (section 120, `TrainStateRec`, 128 bytes)

`count = 1`, `payload_version = 1`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QTRN"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 has_optimizer, bit1 has_checkpoint, bit2 has_delta, bit3 has_rollback, bit4 resumable, bit5 deterministic; bits6..15 zero |
| 8 | 8 | `step` | > 0 training step |
| 16 | 8 | `epoch` | epoch index |
| 24 | 8 | `sample_offset` | samples consumed in epoch |
| 32 | 8 | `tokens_seen` | total tokens |
| 40 | 8 | `learning_rate` | f64 finite >= 0 |
| 48 | 4 | `loss_scale` | f32 finite > 0 |
| 52 | 4 | `warmup_steps` | <= total_steps if total_steps > 0 |
| 56 | 4 | `total_steps` | 0 = unbounded |
| 60 | 2 | `optimizer_kind` | 0 none, 1 adamw, 2 sgd, 3 adafactor, 4 lion, 5 custom |
| 62 | 2 | `precision` | 0 f32, 1 f16, 2 bf16, 3 mixed |
| 64 | 8 | `rng_seed` | initial seed |
| 72 | 8 | `rng_state_offset` | section 122 offset of RNG bytes, or 0 if absent |
| 80 | 4 | `model_hash` | ModelConfig model_fingerprint or 0 |
| 84 | 4 | `checkpoint_dir_crc32c` | CRC32C of section 121 payload, or 0 if absent |
| 88 | 4 | `checkpoint_record_count` | MUST equal section 121 `count` if present |
| 92 | 4 | `optimizer_record_count` | MUST equal section 123 `count` if present |
| 96 | 4 | `delta_count` | MUST equal section 124 `count` if present |
| 100 | 4 | `rollback_count` | MUST equal section 126 `count` if present |
| 104 | 8 | `checkpoint_data_size` | MUST equal section 122 `size` if present |
| 112 | 8 | `delta_data_size` | MUST equal section 125 `size` if present |
| 120 | 8 | `created_unix` | informational |

Presence flags must match section presence: bit0 ↔ section 123, bit1 ↔
sections 121+122, bit2 ↔ 124+125, bit3 ↔ 126. A section present without its
flag (or vice versa) is invalid. `rng_state_offset` must lie within section
122 and leave at least 16 bytes (or 0). If `model_hash != 0` and ModelConfig
is present, it must equal `ModelConfig.model_fingerprint`.

### 16.2 TrainCheckpointDirectory (section 121, `CheckpointTensorRec`, 64 bytes)

`count = record_count`; records sorted by ascending `(tensor_id, storage_kind,
optimizer_id)` unique.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `tensor_id` | tensor ID in TensorDirectory |
| 4 | 2 | `storage_kind` | 0 full/parameter, 1 optimizer_m, 2 optimizer_v, 3 master, 4 rng, 5 other |
| 6 | 2 | `flags` | bit0 present, bit1 fp16_stored, bit2 bf16_stored, bit3 quantized, bits4..15 zero |
| 8 | 4 | `optimizer_id` | optimizer record ID for optimizer storage; 0 otherwise |
| 12 | 4 | `dtype` | stored dtype code |
| 16 | 8 | `data_offset` | section 122 relative, multiple of 64 |
| 24 | 8 | `data_size` | bytes |
| 32 | 8 | `scales_offset` | section 122 relative, multiple of 64; 0 if absent |
| 40 | 8 | `scales_size` | bytes |
| 48 | 4 | `data_crc32c` | CRC32C over data bytes |
| 52 | 4 | `scales_crc32c` | CRC32C over scales bytes (0 if absent) |
| 56 | 8 | `reserved0` | 0 |

Data/scales regions must fit inside section 122, be aligned/non-overlapping,
and have size consistent with the tensor's element count/dtype (full/parameter
storage must match tensor dims; optimizer/master storage must match tensor
dims with its own dtype). `tensor_id` must exist; `rng` kind must use tensor_id
`UINT32_MAX`. For optimizer records `optimizer_id` must exist in section 123
when that section is present. If bit3 quantized, scales layout matches its
dtype/codec rules and layers may be quantized; readers validate ranges/CRCs.

### 16.3 TrainCheckpointData (section 122)

Raw BLOB section, `count = 0`, `size = TrainState.checkpoint_data_size` when
section 120 present. Holds all regions referenced by section 121 and section
123 (m/v/master buffers), 64-byte aligned, zero padding, plus optional RNG
state bytes.

### 16.4 TrainOptimizerState (section 123, `OptimizerStateRec`, 112 bytes)

`count = optimizer_record_count`; sorted by ascending `optimizer_id` unique.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `optimizer_id` | unique optimizer state ID |
| 4 | 4 | `tensor_id` | parameter tensor ID |
| 8 | 4 | `kind` | 0 adamw, 1 sgd, 2 adafactor, 3 lion, 4 lora, 5 custom |
| 12 | 4 | `flags` | bit0 has_m, bit1 has_v, bit2 has_master, bit3 has_scales, bits4..31 zero |
| 16 | 4 | `lr` | f32 finite >= 0 |
| 20 | 4 | `beta1` | f32 finite in [0,1) |
| 24 | 4 | `beta2` | f32 finite in [0,1) |
| 28 | 4 | `eps` | f32 finite > 0 |
| 32 | 4 | `weight_decay` | f32 finite >= 0 |
| 36 | 4 | `step` | optimizer step |
| 40 | 8 | `m_offset` | section 122 relative, multiple of 64; 0 if absent |
| 48 | 8 | `m_size` | bytes |
| 56 | 8 | `v_offset` | section 122 relative, multiple of 64; 0 if absent |
| 64 | 8 | `v_size` | bytes |
| 72 | 8 | `master_offset` | section 122 relative, multiple of 64; 0 if absent |
| 80 | 8 | `master_size` | bytes |
| 88 | 4 | `m_crc32c` | CRC32C over m bytes |
| 92 | 4 | `v_crc32c` | CRC32C over v bytes |
| 96 | 4 | `master_crc32c` | CRC32C over master bytes |
| 100 | 4 | `reserved0` | 0 |
| 104 | 8 | `reserved1` | 0 |

Flags must match nonzero offsets/sizes; references lie within section 122,
64-byte aligned, non-overlapping with each other and other checkpoint regions.
`tensor_id` must exist. `kind`/flags combinations are validated for
consistency (e.g. adamw requires m and v; sgd requires at least m or v).

### 16.5 TrainDeltaDirectory and TrainDeltaData (sections 124–125)

`DeltaRec` (section 124, 64 bytes), `count = delta_count`, sorted by ascending
`delta_id` unique:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `delta_id` | unique delta ID |
| 4 | 4 | `tensor_id` | target tensor ID |
| 8 | 2 | `kind` | 0 replace, 1 add, 2 scale, 3 lora_patch, 4 optimizer_reset, 5 value_replace |
| 10 | 2 | `dtype` | delta patch storage dtype |
| 12 | 4 | `flags` | bit0 rollbackable, bit1 sparse, bit2 quantized, bits3..31 zero |
| 16 | 8 | `base_step` | source training step |
| 24 | 8 | `target_step` | destination step; `> base_step` |
| 32 | 8 | `data_offset` | section 125 relative, multiple of 64 |
| 40 | 8 | `data_size` | bytes (nonzero unless sparse template) |
| 48 | 4 | `data_crc32c` | CRC32C over data bytes |
| 52 | 4 | `sparse_entry` | SparseDirectory index if bit1 set, else `UINT32_MAX` |
| 56 | 8 | `reserved0` | 0 |

Patch semantics: `replace`/`value_replace` replace target values with patch
values; `add` adds patch to target; `scale` multiplies target by scalar(s);
`lora_patch` applies low-rank `A*B` patch stored in the data region;
`optimizer_reset` resets optimizer buffers for target. Delta payload dtype and
shape are either identical to the target tensor (replace/add/scale) or carry
low-rank dimensions validated against target when `lora_patch`. If sparse,
`sparse_entry` must be valid in SparseDirectory (section 34–36) and its dims
must match the target tensor; `data_size`/offset then refer to any optional
dense patch or must be 0. `data_offset`/`data_size` must lie inside section
125, aligned/non-overlapping with other delta regions, CRC checked. Deltas form
a chain per tensor ordered by `base_step -> target_step`; for a given tensor
each next delta's `base_step` equals previous `target_step`, and rolls form
`delta_id` ascending. `rollbackable` bit marks deltas that can participate in
section 126 rollback.

Section 125 `TrainDeltaData` is a BLOB, `count = 0`, `size =
TrainState.delta_data_size` when section 120 exists.

### 16.6 TrainRollback (section 126, `RollbackRec`, 64 bytes)

`count = rollback_count`; sorted by ascending `segment_id` unique.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `segment_id` | unique segment ID |
| 4 | 4 | `flags` | bit0 valid, bit1 has_checkpoint_ref, bit2 rollbackable, bits3..31 zero |
| 8 | 8 | `step` | training step at segment end |
| 16 | 4 | `delta_off` | first delta record index in section 124 |
| 20 | 4 | `delta_count` | number of contiguous deltas (may be 0) |
| 24 | 4 | `parent_segment` | previous segment ID or `UINT32_MAX` for root |
| 28 | 4 | `checkpoint_off` | first record index in section 121, or `UINT32_MAX` |
| 32 | 4 | `checkpoint_count` | checkpoint records, 0 if none |
| 36 | 4 | `state_crc32c` | CRC32C of serialized TrainStateRec at this segment or 0 |
| 40 | 8 | `created_unix` | informational |
| 48 | 8 | `reserved0` | 0 |
| 56 | 8 | `reserved1` | 0 |

Rules: `parent_segment` must be `< segment_id` or `UINT32_MAX`, forming a
DAG forest (no cycles, iterative check); a segment's deltas must be contiguous
in section 124, sorted by `delta_id`, within `[delta_off, delta_off +
delta_count)`, and each delta must have bit0 rollbackable set. If
`checkpoint_off != UINT32_MAX`, the referenced checkpoint slice must lie within
section 121 and have valid records; `flags` bit1 must match. Rollback to a
segment restores the nearest ancestor checkpoint (or tensor baseline) and
either applies inverse deltas in reverse order or restores the checkpoint copy
per `has_checkpoint_ref`. A rollback chain may not reference a segment whose
`step` exceeds its own; per-tensor base/target steps must stay consistent.

### 16.7 TrainHistory (section 127, `TrainHistoryRec`, 32 bytes)

`count = step_count`; sorted by ascending `step` unique.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `step` | training step |
| 8 | 4 | `loss` | f32 finite >= 0 (or NaN? require finite) |
| 12 | 4 | `lr` | f32 finite >= 0 |
| 16 | 8 | `tokens_seen` | cumulative tokens |
| 24 | 4 | `grad_norm` | f32 finite >= 0 |
| 28 | 4 | `flags` | bit0 checkpointed, bit1 rolled_back, others 0 |

Steps must be strictly ascending; `tokens_seen` nondecreasing.

---

## 17. Adapters (sections 136–138)

Adapters are low-rank / patch overlays applied to a base model without
rewriting base tensor payloads. Sections 136–138 are optional as a group;
when any is present, all three are required by the writer for files that
contain adapters, and cross-section references are validated. Adapter payload
regions live in section 138 and are read zero-copy like tensor regions.

### 17.1 AdapterConfig (section 136, `AdapterConfigRec`, 64 bytes)

`count = 1`, `payload_version = 1`, `kind = 13`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QADC"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 lora, bit1 qlora, bit2 prefix, bit3 control_vector, bit4 embedding_patch, bit5 trained_metadata, bits6..15 zero |
| 8 | 4 | `adapter_count` | MUST equal section 137 `count` |
| 12 | 4 | `model_config_crc32c` | CRC32C of section 3 payload, or 0 if absent |
| 16 | 4 | `model_fingerprint` | MUST equal `ModelConfig.model_fingerprint` when section 3 present, else 0 |
| 20 | 2 | `default_rank` | default LoRA rank, `1..256` when any lora/qlora adapter exists, else 0 |
| 22 | 2 | `reserved0` | 0 |
| 24 | 4 | `default_alpha` | f32 finite > 0 (default 1.0) |
| 28 | 4 | `default_dropout` | f32 finite in [0,1] |
| 32 | 8 | `data_size` | MUST equal section 138 `size` |
| 40 | 4 | `data_crc32c` | CRC32C of section 138 payload |
| 44 | 4 | `reserved1` | 0 |
| 48 | 8 | `created_unix` | informational |
| 56 | 8 | `reserved2` | 0 |

### 17.2 AdapterDirectory (section 137, `AdapterDesc`, 128 bytes)

`count = adapter_count`; records sorted by ascending `adapter_id` unique and
dense (`adapter_id == record index`). `kind` 13.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `adapter_id` | unique adapter ID = record index |
| 4 | 4 | `name_str` | non-empty unique string ID |
| 8 | 2 | `kind` | 0 lora, 1 qlora, 2 prefix, 3 control_vector, 4 embedding_patch, 5 custom |
| 10 | 2 | `flags` | bit0 active, bit1 frozen, bit2 mergeable, bit3 has_quant_scales, bit4 per_expert, bits5..15 zero |
| 12 | 2 | `rank` | 0 = inherit `AdapterConfig.default_rank`; else 1..256 |
| 14 | 2 | `reserved0` | 0 |
| 16 | 4 | `alpha` | f32 finite > 0; 0 = inherit default |
| 20 | 4 | `dropout` | f32 finite in [0,1]; 0 = inherit default |
| 24 | 4 | `target_count` | number of `AdapterTargetRec` records embedded at `data_offset`; > 0 |
| 28 | 1 | `quant_scheme` | default scheme for target patches (section 11.4), 0 = none |
| 29 | 1 | `dtype` | default storage dtype code for target patches |
| 30 | 1 | `scale_format` | default scale format (0 f32, 1 f16, 2 e8m0 for block-fp) |
| 31 | 1 | `zero_format` | default zero-point format (0 none, 1 i8, 2 i16, 3 i32) |
| 32 | 4 | `quant_group_size` | default group size for scheme 3/5/6, else 0 |
| 36 | 4 | `reserved1` | 0 |
| 40 | 8 | `data_offset` | section 138 relative, multiple of 64; start of this adapter's `AdapterTargetRec` table |
| 48 | 8 | `data_size` | bytes of this adapter region including target table, patches, scales, zero padding |
| 56 | 4 | `data_crc32c` | CRC32C over `data_size` bytes at `data_offset` |
| 60 | 4 | `reserved2` | 0 |
| 64 | 64 | `reserved3[8]` | 0 |

Adapter regions in section 138 MUST be 64-byte aligned, non-overlapping, and
inside `[0, section 138 size)`. Patch/target payload regions inside an adapter
region are non-overlapping, 64-byte aligned relative to section 138, and
zero-padded.

Immediately at `data_offset` are `target_count` `AdapterTargetRec` records
(96 bytes each), sorted by ascending `(tensor_id, slot)` unique and 8-byte
aligned; any padding after the table is zero. Patch regions referenced by
target records follow the table and are 64-byte aligned.

`AdapterTargetRec` (96 bytes; embedded in section 138, not a separate section):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `tensor_id` | target tensor in TensorDirectory |
| 4 | 2 | `rank` | target rank (0 = inherit adapter/default) |
| 6 | 2 | `flags` | bit0 is_lora, bit1 is_bias, bit2 has_scales, bit3 quantized, bit4 per_expert, bit5 is_delta, bit6 inherit_quant_defaults, bits7..15 zero |
| 8 | 4 | `alpha` | f32 finite > 0; 0 = inherit adapter/default |
| 12 | 1 | `dtype` | patch storage dtype code (section 11.3); ignored/0 when bit6 set |
| 13 | 1 | `quant_scheme` | scheme code (section 11.4); ignored/0 when bit6 set |
| 14 | 1 | `scale_format` | 0 f32, 1 f16, 2 e8m0 (block-fp only); ignored/0 when bit6 set |
| 15 | 1 | `zero_format` | 0 none, 1 i8, 2 i16, 3 i32; ignored/0 when bit6 set |
| 16 | 4 | `quant_group_size` | group size for scheme 3/5/6; ignored/0 when bit6 set |
| 20 | 4 | `reserved0` | 0 |
| 24 | 8 | `a_offset` | section 138 relative, multiple of 64 |
| 32 | 8 | `a_size` | bytes of A/primary patch payload |
| 40 | 8 | `b_offset` | section 138 relative, multiple of 64; 0 if absent |
| 48 | 8 | `b_size` | bytes of B/secondary payload; 0 if absent |
| 56 | 8 | `scales_offset` | section 138 relative, multiple of 64; 0 if absent |
| 64 | 8 | `scales_size` | bytes, 0 if absent |
| 72 | 8 | `zp_offset` | section 138 relative, multiple of 64; 0 if absent |
| 80 | 8 | `zp_size` | bytes, 0 if absent |
| 88 | 4 | `a_crc32c` | CRC32C over A/primary bytes |
| 92 | 4 | `b_crc32c` | CRC32C over B bytes (0 if absent) |

Patch semantics by adapter/target kind:

- **lora/qlora**: for a target weight of logical shape `[out, in]` (from the
  target tensor descriptor; rank-2, or rank > 2 with trailing two dims
  `out, in`), delta is `alpha / rank * B * A`; A is `[rank, in]`, B is
  `[out, rank]` in `dtype`, packed row-major. `a_size`/`b_size` MUST match
  the packed byte size for those shapes (section 11.3), using the target's
  quantization layout and scale/zero count rules when quantized. `b_offset`
  and `b_size` are required.
- **prefix**: A payload holds prefix key/value state, B absent; validated
  against the target graph/cache tensor dimensions and section 15.3 K/V dtype.
- **control_vector**: A is a vector broadcast over the target tensor; size
  matches one row/element group; B absent or optional bias vector.
- **embedding_patch**: A is a full `[vocab, hidden]` delta table for the
  target embedding tensor; B absent.
- **custom**: A/B meanings are defined by the custom op/extension referenced
  through SectionGraph; a reader without that extension MUST reject if the
  adapter is {REQUIRED} or marked active with unknown kind semantics.

`rank` is `1..256` for lora/qlora and MUST divide/agree with A/B shapes.
`alpha` finite > 0. Quantized patches obey section 11.4 scale/zero counts,
sizes, alignment, CRC and range rules. Scale values must be finite positive
normal and zero points in storage range. `data_crc32c` covers exactly the
adapter region; `a_crc32c`/`b_crc32c` cover patch payload bytes. Target tensor
IDs must exist; adapter tensor descriptors (`storage_flags` bit7) SHOULD be
absent unless referenced by graph metadata. An adapter's `data_offset` must
not overlap any other adapter's region or any TensorDirectory-referenced
region in section 138.

### 17.3 AdapterData (section 138)

Raw BLOB (`count = 0`, `kind = 13`, `payload_version = 1`), holding all
adapter target tables and patch payloads. Section 138 is optional when
`adapter_count == 0`. Directory CRC covers the whole blob; nested CRCs are
additional. Writers SHOULD set directory flag `STREAMING` on section 138 when
adapter bytes are large.

---

## 18. Fast weights (sections 144–146)

Fast weights are ephemeral or pinned overrides of base tensors produced by
online learning, test-time training, memory edits or speculative branches.
They live separately from base model payloads and are applied at runtime in
ascending `(step_id, entry_id)` order after adapters; base tensors on disk
are never modified by applying them.

### 18.1 FastWeightConfig (section 144, `FastWeightConfigRec`, 64 bytes)

`count = 1`, `payload_version = 1`, `kind = 14`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QFWC"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 ephemeral, bit1 quantized_default, bit2 per_expert, bit3 has_expiry, bit4 deterministic, bits5..15 zero |
| 8 | 4 | `entry_count` | MUST equal section 145 `count` |
| 12 | 4 | `model_config_crc32c` | CRC32C of section 3 payload, or 0 |
| 16 | 4 | `model_fingerprint` | ModelConfig fingerprint when section 3 present, else 0 |
| 20 | 4 | `default_dtype` | dtype code for fast-weight payloads |
| 24 | 4 | `default_quant_scheme` | scheme code (section 11.4), 0 default |
| 28 | 4 | `default_group_size` | group size for scheme 3/5/6, else 0 |
| 32 | 8 | `data_size` | MUST equal section 146 `size` if present, else 0 |
| 40 | 4 | `data_crc32c` | CRC32C of section 146 payload, or 0 |
| 44 | 4 | `reserved0` | 0 |
| 48 | 8 | `created_unix` | informational |
| 56 | 8 | `reserved1` | 0 |

### 18.2 FastWeightDirectory (section 145, `FastWeightRec`, 160 bytes)

`count = entry_count`; sorted by ascending `(step_id, entry_id)`? Records are
addressed by `entry_id`; the directory order is ascending `entry_id` unique
and dense (`entry_id == record index`). Runtime application order is
ascending `(step_id, entry_id)`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `entry_id` | unique ID = record index |
| 4 | 4 | `tensor_id` | target tensor in TensorDirectory |
| 8 | 4 | `name_str` | non-empty string ID |
| 12 | 2 | `flags` | bit0 active, bit1 ephemeral, bit2 pinned, bit3 quantized, bit4 has_scales, bit5 has_zp, bit6 per_expert, bit7 trainable, bits8..15 zero |
| 14 | 2 | `dtype` | storage dtype code; 0 = inherit config default |
| 16 | 1 | `quant_scheme` | 0 = inherit default; else scheme 1..8 |
| 17 | 1 | `scale_format` | 0 f32, 1 f16, 2 e8m0 (block-fp only) |
| 18 | 1 | `zero_format` | 0 none, 1 i8, 2 i16, 3 i32 |
| 19 | 1 | `rank_override` | 0 = target tensor rank; else must equal target rank |
| 20 | 4 | `quant_group_size` | 0 = inherit default; else group size for scheme 3/5/6 |
| 24 | 8 | `step_id` | producing step/version |
| 32 | 8 | `expiry_unix` | 0 = no expiry; else informational expiry timestamp |
| 40 | 8 | `data_offset` | section 146 relative, multiple of 64 |
| 48 | 8 | `data_size` | bytes; MUST equal packed size for target tensor dims/dtype |
| 56 | 8 | `scales_offset` | section 146 relative, multiple of 64; 0 if absent |
| 64 | 8 | `scales_size` | bytes |
| 72 | 8 | `zp_offset` | section 146 relative, multiple of 64; 0 if absent |
| 80 | 8 | `zp_size` | bytes |
| 88 | 4 | `data_crc32c` | CRC32C over data bytes |
| 92 | 4 | `scales_crc32c` | CRC32C over scales bytes (0 if absent) |
| 96 | 4 | `zp_crc32c` | CRC32C over zp bytes (0 if absent) |
| 100 | 4 | `expert_id` | target expert ID when bit6 set or MoE tensor, else `UINT32_MAX` |
| 104 | 4 | `moe_layer_id` | target MoE layer when bit6 set, else `UINT32_MAX` |
| 108 | 4 | `reserved0` | 0 |
| 112 | 8 | `reserved1` | 0 |
| 120 | 8 | `reserved2` | 0 |
| 128 | 8 | `reserved3` | 0 |
| 136 | 8 | `reserved4` | 0 |
| 144 | 8 | `reserved5` | 0 |
| 152 | 8 | `reserved6` | 0 |

Rules: target `tensor_id` MUST exist; `rank_override` must agree; payload
shape/dtype/quantization MUST match the target tensor's logical shape and
section 11.4 rules (including scales/zero points, alignment, CRC, finite
positive scales and zero-point range). Entry regions must not overlap each
other or other referenced regions inside section 146. `step_id` must be
unique per tensor entry chain? Multiple fast-weight entries may target the
same tensor at different steps; the highest `step_id` wins and entries with
the same `(tensor_id, step_id)` are invalid. If `flags` bit6 is set, expert/
layer IDs must match a valid MoE expert record (section 42) and target tensor
must carry `moe_weight`. Expiry/metadata are informational; runtime applies
expiry and pin policy. Section 146 is optional only when `entry_count == 0`.

### 18.3 FastWeightData (section 146)

Raw BLOB (`count = 0`, `kind = 14`, `payload_version = 1`). All referenced
payload regions are 64-byte aligned, non-overlapping, and zero-padded between
regions. No inner header.

---

## 19. Streaming plan, bandwidth hints and tensor layout (sections 152–154)

These sections refine the normative streaming/zero-copy contract of section 8.
All are optional; when present they must agree with TensorDirectory
descriptors and with each other. Section 152 is required when header flag
`STREAMING_PLAN` (bit6) is set; if absent, readers synthesize a plan per 8.3.

### 19.1 StreamingPlan (section 152, `StreamingPlanHeader` 48 bytes + `StreamEntryRec[count]` 96 bytes)

`kind = 12`, `payload_version = 1`, directory `count = entry_count`.
Payload layout: header at offset 0, entries beginning at offset 48, each
96 bytes, no padding between header and entries.

`StreamingPlanHeader` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QSPL"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 prefetch_enabled, bit1 layer_major, bit2 allow_reorder, bit3 mandatory_plan, bits4..15 zero |
| 8 | 4 | `entry_count` | MUST equal directory `count` |
| 12 | 4 | `tensor_count` | number of distinct tensor IDs covered by entries; > 0 if entries exist |
| 16 | 8 | `max_memory_bytes` | maximum resident streamed bytes; > 0 |
| 24 | 4 | `max_inflight_chunks` | > 0 |
| 28 | 4 | `queue_depth` | > 0 default per-entry queue depth |
| 32 | 4 | `plan_crc32c` | CRC32C over the payload bytes `[0, section.size)` with this field zeroed |
| 36 | 4 | `reserved0` | 0 |
| 40 | 8 | `reserved1` | 0 |

`StreamEntryRec` (96 bytes). Entries are sorted by ascending
`(priority, stream_order, tensor_id)`; `stream_order` MUST be unique. A
tensor may appear in multiple entries only if the covered `[data_offset,
data_offset + data_size)` ranges are disjoint.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `stream_order` | unique deterministic order tie-break |
| 8 | 4 | `tensor_id` | valid tensor ID |
| 12 | 4 | `priority` | lower runs first |
| 16 | 4 | `chunk_bytes` | chunk size multiple of 64; 0 = default derived from descriptor |
| 20 | 4 | `queue_depth` | 0 = inherit header; else > 0 |
| 24 | 4 | `layer_id` | layer hint or `UINT32_MAX` |
| 28 | 4 | `expert_id` | expert hint or `UINT32_MAX` |
| 32 | 4 | `flags` | bit0 required_first_token, bit1 prefetch, bit2 skippable, bit3 sequential, bit4 pin_resident, bit5 layer_major, bit6 reorderable, bits7..31 zero |
| 36 | 4 | `reserved0` | 0 |
| 40 | 8 | `estimated_bytes` | bytes expected to be read (informational); 0 if unknown |
| 48 | 4 | `bandwidth_class` | 0 default or class in BandwidthHints |
| 52 | 4 | `reserved1` | 0 |
| 56 | 8 | `data_offset` | 0 when `data_size == 0`; else offset relative to the tensor's `data_offset` (see partial-range rule) |
| 64 | 8 | `data_size` | bytes covered; 0 = whole tensor `data_size` |
| 72 | 4 | `min_chunk_bytes` | 0 = inherit descriptor/default; else multiple of 64 |
| 76 | 4 | `max_chunk_bytes` | 0 = inherit descriptor/default; else multiple of 64 >= min |
| 80 | 8 | `reserved2` | 0 |
| 88 | 8 | `reserved3` | 0 |

Partial-range rule: when `data_size != 0`, `data_offset` is interpreted as an
offset **relative to the tensor's `data_offset`** in its data section, must
be 64-byte aligned, and satisfy `data_offset + data_size <= tensor.data_size`.
When `data_size == 0`, `data_offset` MUST be 0 and the entry covers the whole
tensor. Each chunk boundary is 64-byte aligned except the final chunk of a
tensor/range; all `chunk_bytes`/min/max must be multiples of 64 and
`min <= max`. Effective chunk size is `chunk_bytes` if nonzero, else
`clamp(descriptor.min_chunk_bytes or 65536, effective_min, effective_max)`
where effective min/max resolve entry → descriptor → defaults (65536 /
4194304); chunk size must lie within `[min_chunk_bytes, max_chunk_bytes]`.
`max_memory_bytes` must be >= largest chunk and >= 64. Every `tensor_id`
must exist; layer/expert hints (when not `UINT32_MAX`) must exist in MoE/graph
when those sections are present. Entries flagged `required_first_token` must
collectively be schedulable within `max_memory_bytes` at initial residency
(reader may reject impossible plans as `bad_streaming_plan`).

### 19.2 BandwidthHints (section 153, `BandwidthHeader` 48 bytes + `BandwidthHintRec[count]` 48 bytes)

`kind = 12`, `payload_version = 1`, directory `count = hint_count`. Payload:
header at 0, records at 48, each 48 bytes.

`BandwidthHeader` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QBWH"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 measured, bit1 calibrated_defaults, bits2..15 zero |
| 8 | 4 | `hint_count` | MUST equal directory `count` |
| 12 | 4 | `reserved0` | 0 |
| 16 | 8 | `measured_unix` | informational timestamp |
| 24 | 8 | `host_mem_bytes_per_sec` | 0 = unknown; else > 0 |
| 32 | 8 | `device_mem_bytes_per_sec` | 0 = unknown; else > 0 |
| 40 | 8 | `reserved1` | 0 |

`BandwidthHintRec` (48 bytes), sorted by ascending `bandwidth_class` unique;
classes `1..31` are valid (`0` is the implicit default class and MUST NOT be
listed):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `bandwidth_class` | 1..31 unique |
| 4 | 4 | `flags` | bit0 host_memory, bit1 device_memory, bit2 unified_memory, bit3 storage, bits4..31 zero |
| 8 | 8 | `bytes_per_sec` | > 0 effective read bandwidth |
| 16 | 4 | `latency_ns` | >= 0 access latency |
| 20 | 4 | `alignment` | power of two in `[64, 2^20]` or 0 if unspecified |
| 24 | 8 | `read_bytes_per_sec` | 0 = use `bytes_per_sec` |
| 32 | 8 | `write_bytes_per_sec` | 0 = use `bytes_per_sec` |
| 40 | 8 | `reserved0` | 0 |

Duplicate classes, class 0, zero `bytes_per_sec`, invalid alignment or
overlapping/unsorted records are invalid. Any `bandwidth_class` referenced
by `TensorDescV3` or `StreamEntryRec` (when nonzero) MUST exist in section
153 when the section is present; if section 153 is absent, readers treat all
classes as unknown and use the default scheduling policy. Runtime schedulers
MAY derive prefetch timing from `bytes_per_sec`, `latency_ns` and chunk size;
file semantics never depend on timing values.

### 19.3 TensorLayout (section 154, `TensorLayoutHeader` 32 bytes + `LayoutChunkRec[count]` 64 bytes)

Optional alternate chunk ordering/physical layout for large weights. `kind =
12`, `payload_version = 1`, directory `count = chunk_count`. Payload: header
at 0, records at 32, each 64 bytes.

`TensorLayoutHeader` (32 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QTLH"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 layer_contiguous, bit1 chunk_interleaved, bit2 duplicate_payload, bits3..15 zero |
| 8 | 4 | `chunk_count` | MUST equal directory `count` |
| 12 | 4 | `tensor_count` | number of distinct tensor IDs covered |
| 16 | 4 | `storage_section` | section ID holding chunk bytes (e.g. 33 or another blob section) |
| 20 | 4 | `reserved0` | 0 |
| 24 | 8 | `reserved1` | 0 |

`LayoutChunkRec` (64 bytes). Sorted by ascending `(tensor_id, chunk_index)`;
pairs unique. For each tensor, chunks MUST be numbered contiguously from 0 in
record order.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `tensor_id` | valid tensor ID |
| 4 | 4 | `chunk_index` | 0..N-1 contiguous per tensor |
| 8 | 4 | `layer_id` | layer hint or `UINT32_MAX` |
| 12 | 4 | `expert_id` | expert hint or `UINT32_MAX` |
| 16 | 4 | `section_id` | MUST equal header `storage_section` |
| 20 | 4 | `reserved0` | 0 |
| 24 | 8 | `data_offset` | section-relative offset, multiple of 64 |
| 32 | 8 | `data_size` | bytes > 0; sum over tensor chunks equals tensor `data_size` |
| 40 | 8 | `tensor_offset` | logical byte offset in tensor packed payload; first chunk 0, each next equals prior `tensor_offset + data_size` |
| 48 | 4 | `crc32c` | CRC32C over this chunk's bytes |
| 52 | 4 | `flags` | bit0 last_chunk, bits1..31 zero |
| 56 | 8 | `reserved1` | 0 |

Rules: each tensor's chunks form a contiguous partition of `[0,
tensor.data_size)`: `tensor_offset` monotonic and contiguous, last chunk
size ends at tensor `data_size`, exactly the last chunk has bit0 set. Chunk
regions in `storage_section` are 64-byte aligned, non-overlapping, and in
bounds; if `storage_section` equals the tensor's `data_section`, the union of
chunk byte ranges must equal the tensor's `[data_offset, data_offset +
data_size)` range (reordering descriptors only, no duplicate storage) and
`flags` bit2 MUST be 0. If `storage_section` differs, bit2 MUST be 1 and
section 154 describes a duplicate/reordered physical copy whose total chunk
bytes equal the tensor size; the original tensor data remains valid. Chunks
must not overlap across tensors unless the identical range is referenced only
by one tensor. Layout is a scheduling/streaming aid; dequantization semantics
follow the tensor descriptor.

---

## 20. Kernel selection hints, fused kernels and offload map (sections 155–157)

These sections are optional execution descriptors. They never change model
mathematics: fused kernels must be semantics-preserving rewrites of graph
nodes, kernel hints are selection guidance with fallbacks, and offload maps
describe placement/streaming metadata for iGPU/device memory.

### 20.1 KernelSelectionHints (section 155, `KernelHintsHeader` 48 bytes + `KernelHintRec[count]` 64 bytes)

`kind = 17`, `payload_version = 1`, directory `count = hint_count`.
Payload: header at 0, records at 48, each 64 bytes.

`KernelHintsHeader` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QKSH"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 architecture_hints, bit1 calibrated, bit2 strict_preferred, bits3..15 zero |
| 8 | 4 | `hint_count` | MUST equal directory `count` |
| 12 | 4 | `target_arch_str` | string ID (e.g. `"x86_64_avx2"`, `"igpu:...`) or 0 = generic |
| 16 | 4 | `model_config_crc32c` | CRC32C of section 3 payload, or 0 |
| 20 | 4 | `backend_str` | string ID naming backend (e.g. `"cpu"`, `"igpu-opencl"`, `"vulkan"`) or 0 |
| 24 | 4 | `reserved0` | 0 |
| 28 | 4 | `created_unix` | informational (u32 low bits; 0 if unknown) |
| 32 | 8 | `reserved1` | 0 |
| 40 | 8 | `reserved2` | 0 |

`KernelHintRec` (64 bytes), sorted by ascending `(priority, op_id, key_str,
tensor_id)` unique; records with `flags` bit0 (`required`) must not conflict.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `op_id` | built-in op ID (14.2) or custom op ID from OpRegistry |
| 4 | 4 | `node_kind` | 0 any, 1 matmul, 2 attention, 3 norm, 4 activation, 5 moe, 6 conv, 7 custom |
| 8 | 4 | `key_str` | non-empty string ID (e.g. `"kernel"`, `"tile"`, `"accum"`, `"layout"`) |
| 12 | 4 | `value_str` | string ID (may be empty) |
| 16 | 4 | `tensor_id` | valid tensor ID or `UINT32_MAX` for op-level hint |
| 20 | 4 | `layer_id` | layer hint or `UINT32_MAX` |
| 24 | 4 | `expert_id` | expert hint or `UINT32_MAX` |
| 28 | 4 | `flags` | bit0 required, bit1 fallback_allowed, bit2 lower_is_better, bit3 per_layer, bit4 per_expert, bits5..31 zero |
| 32 | 4 | `backend_id` | 0 auto, 1 cpu, 2 cuda, 3 metal, 4 vulkan, 5 opencl, 6 igpu, 7 custom (string in header/backend_str) |
| 36 | 4 | `kernel_variant_str` | string ID naming variant or 0 |
| 40 | 4 | `tile_m` | > 0 or 0 = unspecified |
| 44 | 4 | `tile_n` | > 0 or 0 = unspecified |
| 48 | 4 | `tile_k` | > 0 or 0 = unspecified |
| 52 | 4 | `workgroup_size` | > 0 or 0 = unspecified |
| 56 | 4 | `occupancy_target` | percent 1..100 or 0 = unspecified |
| 60 | 4 | `priority` | lower preferred; equal priorities sorted by op/key for determinism |

Rules: string IDs must be valid; `op_id` must be a known built-in op ID or a
custom op defined in section 53 when present (unknown op hint with bit0
required is invalid); `node_kind` must agree with op mapping when known;
`tensor_id`, `layer_id`, `expert_id` references must exist when not
`UINT32_MAX`; `occupancy_target` <= 100; `required` hints with conflicting
values for the same selector/key are invalid. Hints are advisory unless
bit0; a backend that cannot satisfy a required hint must reject or report
`unsupported_feature` rather than silently change semantics.

### 20.2 FusedKernels (section 156, `FusedKernelsHeader` 48 bytes + `FusedKernelDesc[count]` 128 bytes)

`kind = 17`, `payload_version = 1`, directory `count = kernel_count`.
Required when header flag `FUSED_PLANS` (bit7) is set. Payload: header at 0,
descriptors at 48, each 128 bytes.

`FusedKernelsHeader` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QFKS"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 strict_plans, bit1 fallback_allowed, bit2 fused_attention, bit3 fused_mlp, bits4..15 zero |
| 8 | 4 | `kernel_count` | MUST equal directory `count` |
| 12 | 4 | `covered_node_count` | sum/union count of graph nodes covered by descriptors (informational/validated) |
| 16 | 4 | `model_config_crc32c` | CRC32C of section 3 payload, or 0 |
| 20 | 4 | `graph_nodes_crc32c` | CRC32C of section 49 payload, or 0 if no graph |
| 24 | 8 | `reserved0` | 0 |
| 32 | 8 | `reserved1` | 0 |
| 40 | 8 | `reserved2` | 0 |

`FusedKernelDesc` (128 bytes), sorted by ascending `kernel_id` unique and
dense (`kernel_id == record index`). Each descriptor replaces the contiguous
graph node slice `[node_off, node_off + node_count)` in section 49 (GraphNodes
v3) with one fused launch. Slices MUST be non-empty, in bounds, and node
slices of `required` kernels MUST be pairwise disjoint; nested/overlapping
optional kernels are invalid in v3.0.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `kernel_id` | unique ID = record index |
| 4 | 4 | `name_str` | non-empty string ID |
| 8 | 2 | `kind` | 0 fused_attention, 1 fused_mlp, 2 fused_norm_act, 3 fused_qkv, 4 fused_router, 5 fused_conv, 6 custom |
| 10 | 2 | `flags` | bit0 required, bit1 fallback_ok, bit2 supports_i8, bit3 supports_i4, bit4 supports_fp8, bit5 supports_bf16, bit6 supports_igpu, bits7..15 zero |
| 12 | 4 | `node_off` | first node index in section 49 |
| 16 | 4 | `node_count` | number of contiguous nodes > 0 |
| 20 | 4 | `op_id` | fused op ID (built-in or OpRegistry custom) or 0 for plan-only |
| 24 | 4 | `backend_id` | 0 auto, 1 cpu, 2 cuda, 3 metal, 4 vulkan, 5 opencl, 6 igpu, 7 custom |
| 28 | 4 | `input_count` | number of inputs consumed by the fused group (>= 1) |
| 32 | 4 | `output_count` | number of outputs produced (>= 1) |
| 36 | 4 | `max_tokens` | 0 = unbounded; else > 0 |
| 40 | 8 | `workspace_bytes` | required scratch bytes, multiple of 64 if > 0 |
| 48 | 4 | `min_batch` | 0 = 1; else > 0 and <= max_tokens if bounded |
| 52 | 4 | `expected_launch_count` | informational > 0 or 0 |
| 56 | 4 | `arch_str` | string ID naming target arch or 0 |
| 60 | 4 | `variant_str` | string ID naming variant/kernel symbol or 0 |
| 64 | 8 | `reserved0` | 0 |
| 72 | 8 | `reserved1` | 0 |
| 80 | 8 | `reserved2` | 0 |
| 88 | 8 | `reserved3` | 0 |
| 96 | 8 | `reserved4` | 0 |
| 104 | 8 | `reserved5` | 0 |
| 112 | 8 | `reserved6` | 0 |
| 120 | 8 | `reserved7` | 0 |

Rules: section 49 GraphNodes MUST exist whenever section 156 is present;
every `node_off + node_count <= graph_node_count`. Nodes covered by a fused
descriptor must form a valid contiguous topological slice whose inputs are
produced outside the slice or by earlier nodes in the slice, and whose
outputs are not consumed inside later nodes except through the slice. The
fused launch's declared `op_id` (if nonzero) must exist in built-in op
registry or OpRegistry and describe semantics equivalent to the replaced
slice; writers MUST only emit plans they verified. Slice nodes MUST be
covered by a SectionGraph dependency edge from section 156 to sections 48/49
(relation `KERNEL_FOR`) and section 54 when subgraphs are involved. Graph
node IDs referenced by slice are exactly nodes `[node_off, node_off +
node_count)` in GraphNodes order, which must match graph topological order.
`covered_node_count` MUST equal the number of unique nodes covered by
required descriptors (or all descriptors when no required flag? define: unique
covered nodes across all descriptors). If `flags` bit0 required and runtime
cannot implement the plan, the loader rejects with `unsupported_feature`.
`workspace_bytes` and `input_count`/`output_count` are checked for nonzero
when mandated above. Reserved bits must be zero.

### 20.3 OffloadMap (section 157, `OffloadHeader` 48 bytes + `OffloadRec[count]` 64 bytes)

`kind = 17`, `payload_version = 1`, directory `count = entry_count`. Payload:
header at 0, records at 48, each 64 bytes.

`OffloadHeader` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QOFL"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 igpu_target, bit1 unified_memory, bit2 zero_copy_host, bit3 pinned_host, bit4 streaming_offload, bits5..15 zero |
| 8 | 4 | `entry_count` | MUST equal directory `count` |
| 12 | 4 | `device_count` | number of target devices/address spaces; 0 = single default |
| 16 | 4 | `target_arch_str` | string ID naming target architecture (e.g. `"igpu:apple-m2"`, `"igpu:adreno"`) or 0 |
| 20 | 4 | `model_config_crc32c` | CRC32C of section 3 payload, or 0 |
| 24 | 8 | `total_offload_bytes` | sum of resolved bytes of entries with device residency (see below) |
| 32 | 8 | `device_budget_bytes` | 0 = unknown; else > 0 recommended/required device budget |
| 40 | 8 | `host_reserved_bytes` | 0 = unknown; else bytes kept host-resident |

`OffloadRec` (64 bytes), sorted by ascending `(tensor_id, layer_id,
expert_id, data_offset)` unique; byte ranges for the same tensor must not
overlap.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `entry_id` | unique ID = record index |
| 4 | 4 | `tensor_id` | valid tensor ID |
| 8 | 4 | `layer_id` | layer hint or `UINT32_MAX` |
| 12 | 4 | `expert_id` | expert hint or `UINT32_MAX` |
| 16 | 4 | `flags` | bit0 pinned, bit1 streamable, bit2 prefetch, bit3 shareable, bit4 read_only, bit5 zero_copy_eligible, bits6..31 zero |
| 20 | 2 | `residency` | 0 host, 1 device, 2 unified_shared, 3 disk_stream, 4 auto |
| 22 | 2 | `priority` | lower preferred |
| 24 | 8 | `data_offset` | 0 = tensor start; else tensor-relative byte offset, multiple of 64, `<= tensor.data_size` |
| 32 | 8 | `data_size` | 0 = whole tensor/from offset to end; else bytes > 0 and in bounds |
| 40 | 4 | `device_id` | 0 default; else `< device_count` when device_count > 0 |
| 44 | 4 | `bandwidth_class` | 0 default or class in section 153 |
| 48 | 4 | `alignment` | 0 unspecified; else power of two in `[64, 2^20]` |
| 52 | 4 | `reserved0` | 0 |
| 56 | 8 | `reserved1` | 0 |

Rules: tensor IDs/hints must exist; ranges inside tensor data and 64-byte
aligned starts; per-tensor ranges non-overlapping; device IDs valid. Resolved
size: if `data_size == 0`, `tensor.data_size - data_offset`; else `data_size`.
`total_offload_bytes` MUST equal sum of resolved sizes of entries with
`residency` in {1 device, 2 unified_shared, 3 disk_stream} and `data_size` or
whole tensor resolved; entries with host residency (0) do not count. If
`device_budget_bytes != 0`, `total_offload_bytes <= device_budget_bytes`.
`zero_copy_eligible` requires the referenced range start offset be 64-byte
aligned in its section (which is guaranteed by validation). Offload is
metadata for execution; correctness of a reader that ignores section 157 is
unaffected.

---

## 21. Integrity manifest and signing hooks (sections 6–7)

Sections 6 and 7 are optional integrity layers over the v3 container. They
never replace the per-section CRC32C/CRC32 checks (section 5); they add
SHA-256 coverage and optional cryptographic signatures. Readers MUST validate
both layers when present as required by header flags.

### 21.1 IntegrityManifest (section 6, `ManifestHeader` 48 bytes + `ManifestEntryRec[count]` 96 bytes)

`kind = 9`, `payload_version = 1`, directory `count = entry_count`. Payload:
header at offset 0, entries at offset 48, each 96 bytes. `flags` bit1
(`BLOB`) is clear (fixed records). Header flag bit8 group is informational;
the manifest is identified by section ID 6.

`ManifestHeader` (48 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QIMH"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 covers_all_sections, bit1 covers_file_anchor, bit2 canonical_ranges, bit3 verified_by_writer, bits4..15 zero |
| 8 | 4 | `entry_count` | MUST equal directory `count` |
| 12 | 2 | `hash_alg` | MUST be `1` (SHA-256) |
| 14 | 2 | `reserved0` | 0 |
| 16 | 4 | `directory_crc32c` | copy of header/footer directory CRC32C |
| 20 | 4 | `reserved1` | 0 |
| 24 | 4 | `file_crc32c` | copy of footer `file_crc32c` |
| 28 | 4 | `reserved2` | 0 |
| 32 | 8 | `created_unix` | informational |
| 40 | 8 | `reserved3` | 0 |

`ManifestEntryRec` (96 bytes). Records are sorted by ascending `(section_id,
segment_kind, record_index, offset)`; the tuple is unique. Hashed ranges must
not overlap each other, except that a whole-section range and sub-ranges of
that same section MUST NOT both be present in v3.0 (use one or the other).

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `section_id` | directory section ID, or `UINT32_MAX` for whole-file/non-section anchors |
| 4 | 2 | `segment_kind` | 0 full section payload, 1 tensor data region, 2 tensor scales region, 3 tensor zero-points region, 4 arbitrary blob slice, 5 file anchor (header/directory/footer), 6 whole file content; 7..65535 reserved/invalid |
| 6 | 2 | `flags` | bit0 optional, bit1 anchor, bits2..15 zero |
| 8 | 4 | `record_index` | descriptor/record index for segment kinds 1–3 (tensor ID), else 0 |
| 12 | 4 | `reserved0` | 0 |
| 16 | 8 | `offset` | absolute file offset of hashed range |
| 24 | 8 | `size` | length of hashed range in bytes |
| 32 | 4 | `section_crc32c` | CRC32C over exactly the hashed range |
| 36 | 4 | `reserved1` | 0 |
| 40 | 32 | `sha256[32]` | SHA-256 over exactly the hashed range |
| 72 | 24 | `reserved2[3]` | 0 |

Rules:

- Ranges must lie inside `[0, footer_offset]` and not overflow. For
  `segment_kind == 0`, `section_id` MUST exist, `record_index == 0`, and
  `offset`/`size` MUST equal the directory entry's payload offset/size.
- For kinds 1–3, `section_id` MUST be the owning tensor's data/scales/zp
  section, `record_index` MUST be a valid tensor ID, and `offset`/`size` must
  equal that descriptor's corresponding region (offset absolute = section
  offset + descriptor field).
- For kind 4, `section_id` must exist and the range must lie inside its
  payload; `record_index` is 0.
- For kind 5, `offset`/`size` must describe header (`[0,128)`), directory
  (`[128, 128+directory_size)`), or footer (`[footer_offset, file_size)`) or a
  contiguous combination of those anchors; `section_id` MUST be
  `UINT32_MAX` and `record_index == 0`.
- For kind 6, `section_id` MUST be `UINT32_MAX`, `record_index == 0`,
  `offset == 0`, and `size` MUST equal `footer_offset` (whole file content
  excluding the footer, since the footer contains the directory CRC and is
  itself small and CRC-verified). The footer is covered by kind 5 anchor
  entries and is optional in v3.0.
- Entries MUST NOT reference section 6 (the manifest itself) or section 7
  (signatures) for `segment_kind == 0`; sub-ranges inside sections 6/7 are
  also forbidden in v3.0 to avoid circular digests. If header flags bit0
  (`covers_all_sections`) is set, every directory section other than 6 and 7
  MUST have a `segment_kind == 0` entry; if bit1 is set, header, directory and
  footer anchor entries (kind 5) MUST be present. Optional entries (`flags`
  bit0) may be skipped by readers that do not need the referenced content, but
  mandatory entries (bit0 clear) MUST be verified before exposing the covered
  bytes. If a section's full payload is listed, directory CRC32C and entry
  CRC32C must both match the actual bytes; SHA-256 MUST match.
- `directory_crc32c` and `file_crc32c` copies in the header must match the
  container anchors.

### 21.2 Signatures (section 7, `SignaturesHeader` 64 bytes + key/signature records and blobs)

`kind = 9`, `payload_version = 1`, directory `count = sig_count`. Header flag
`SIGNED` (bit5) MUST be 1 if and only if section 7 is present with
`sig_count > 0`; if section 7 is present it MUST have `sig_count > 0`.

Payload layout:

```text
SignaturesHeader (64 bytes)            offset 0
SignatureKeyRec[key_count] (64 B each) offset keys_offset == 64
zero padding to sigs_offset (8-byte)
SignatureRec[sig_count] (64 B each)    offset sigs_offset == align8(64 + key_count*64)
zero padding to blob_base (8-byte)
public key / signature byte blobs      offset >= blob_base, 8-byte aligned
```

`SignaturesHeader` (64 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QSIG"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 manifest_bound, bit1 file_anchor_bound, bit2 require_trusted_keys, bits3..15 zero |
| 8 | 4 | `key_count` | number of key records, `1..1024` |
| 12 | 4 | `sig_count` | MUST equal directory `count`, `1..4096` |
| 16 | 32 | `signed_digest[32]` | expected SHA-256 digest bound by the signatures (definition below) |
| 48 | 8 | `keys_offset` | MUST be `64` |
| 56 | 8 | `sigs_offset` | MUST be `align8(64 + key_count*64)` |

`blob_base` is implicitly `align8(sigs_offset + sig_count*64)` and is not
stored. All key/signature blob offsets are section-relative, `>= blob_base`,
8-byte aligned, non-overlapping, and inside the section payload.

`signed_digest` definition:

- If `flags` bit0 (`manifest_bound`) is set, section 6 MUST exist and
  `signed_digest = SHA-256(section 6 payload bytes)` (the entire manifest
  section payload). Manifest entries are validated first (step 16 of 5.3).
- Else `signed_digest = SHA-256(header bytes [0,128) || directory bytes
  [128, 128+directory_size))` after header/directory CRCs are finalized.
- If both bit0 and bit1 are set, both bindings are signed by each signature
  via `target_kind` 0 and 1 records; `signed_digest` remains the manifest
  digest, and at least one signature must target the file anchor. Writers
  SHOULD set exactly one of bit0/bit1 unless intentionally dual-bound.

`SignatureKeyRec` (64 bytes), sorted by ascending `key_id` unique:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `key_id` | unique key ID, `1..key_count` (0 invalid) |
| 4 | 2 | `algorithm` | 1 ed25519, 2 ecdsa_p256_sha256, 3 rsa_pss_sha256, 4 custom; 5..65535 reserved |
| 6 | 2 | `flags` | bit0 trusted, bit1 embedded, bit2 self_signed, bit3 expired_ok_metadata, bits4..15 zero |
| 8 | 8 | `pubkey_off` | section-relative offset, multiple of 8, `>= blob_base` |
| 16 | 8 | `pubkey_size` | bytes > 0 |
| 24 | 8 | `created_unix` | informational |
| 32 | 8 | `valid_from_unix` | 0 = unspecified; else validity start |
| 40 | 8 | `valid_until_unix` | 0 = no expiry; else MUST be > `valid_from_unix` |
| 48 | 4 | `subject_str` | string ID or 0 |
| 52 | 4 | `reserved0` | 0 |
| 56 | 8 | `reserved1` | 0 |

Key encodings: ed25519 = 32-byte raw public key (RFC 8032); ecdsa_p256_sha256
= 65-byte SEC1 uncompressed point (`0x04 || X || Y`); rsa_pss_sha256 = DER
SubjectPublicKeyInfo (RSA public key) with modulus >= 2048 bits; custom =
extension-defined, MUST be ignored/rejected as unsupported unless implemented.
No private keys are ever stored in the file.

`SignatureRec` (64 bytes), sorted by ascending `sig_id` unique, dense
(`sig_id == record index`):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `sig_id` | unique signature ID = record index |
| 4 | 2 | `algorithm` | MUST match referenced key algorithm |
| 6 | 2 | `target_kind` | 0 manifest digest, 1 container anchor (header+directory), 2 reserved (do not emit; whole-file signing unsupported in v3.0), 3 custom range; 4..65535 reserved |
| 8 | 4 | `key_id` | valid key ID |
| 12 | 2 | `flags` | bit0 required, bit1 verified_cached, bits2..15 zero |
| 14 | 2 | `reserved0` | 0 |
| 16 | 8 | `sig_off` | section-relative offset, multiple of 8, `>= blob_base` |
| 24 | 8 | `sig_size` | bytes > 0 |
| 32 | 8 | `covered_offset` | absolute offset for `target_kind == 3`, else 0 |
| 40 | 8 | `covered_size` | bytes for `target_kind == 3`, else 0 |
| 48 | 8 | `created_unix` | informational |
| 56 | 8 | `reserved1` | 0 |

Signature bytes:

- ed25519: 64-byte raw signature over the target message bytes.
- ecdsa_p256_sha256: DER-encoded ECDSA signature over SHA-256(message),
  `sig_size <= 72` bytes.
- rsa_pss_sha256: RSA-PSS signature with SHA-256, MGF1-SHA-256, salt length
  32, signature length equal to modulus byte length.
- custom: extension-defined; required custom signatures cause
  `unsupported_feature` when unimplemented.

Target messages:

- `target_kind == 0`: the 32-byte `signed_digest` value (signature over the
  digest itself, not over the preimage; writers sign the 32 digest bytes).
- `target_kind == 1`: the concatenation `header[0..128) || directory` bytes.
- `target_kind == 2`: reserved in v3.0; MUST NOT be emitted and readers reject
  it with `unsupported_feature` (whole-file signing is circular with section 7
  bytes; use kinds 0/1/3 or the manifest).

Verification rules:

- `signed_digest` MUST equal the computed digest for the binding flags.
- Every signature record with valid key/algorithm MUST verify over its target
  message; failure yields `bad_signature`. For `target_kind == 3`, the range
  must be inside the file (not overlapping header/directory or section 7
  payload), `(covered_offset, covered_size)` valid, and signature message is
  those bytes.
- If `flags` bit2 (`require_trusted_keys`) is set, each required signature's
  key must have bit0 (`trusted`) set and be trusted by the verifier's external
  trust store; otherwise open fails `bad_signature`/`untrusted_key`.
- A file with `SIGNED` set MUST be rejected if any signature is
  cryptographically invalid or uses an unsupported algorithm
  (`unsupported_feature`); a reader without a crypto backend MUST reject
  opening a `SIGNED` file rather than silently ignoring signatures, unless it
  is an explicit metadata-only inspection mode that reports `signature
  unverified` without exposing model semantics. Header `flags` bit5 and
  section 7 presence are strictly coupled.
- Signatures and manifest cover raw bytes only; no canonicalization beyond
  the exact byte ranges defined. Writers must finalize header/directory CRCs
  before computing anchor/manifest digests; signature section bytes are final
  before computing the footer `file_crc32c` unless a signature signs the
  footer (not supported in v3.0). If flipping signature bytes after footer CRC
  would invalidate `file_crc32c`, writers MUST compute `file_crc32c` after
  signatures are final; `target_kind == 1` only signs header+directory, not
  footer, so this is consistent.

---

## 22. Version negotiation, compatibility and migration

### 22.1 Magic detection and version negotiation

A reader MUST first read at least 8 bytes; shorter input is `truncated`.
Magic values are not modified by endianness (byte sequences):

| bytes | ASCII | route |
|---|---|---|
| `51 57 42 49 4E 33 00 00` | `"QWBIN3\0\0"` | v3 container parser |
| `51 57 42 49 4E 32 00 00` | `"QWBIN2\0\0"` | v2 compatibility parser (read-only) |
| `51 57 41 4E 42 49 4E 00` | `"QWANBIN\0"` | legacy v1; reject `unsupported_version` (use migration-v1-to-v2 then v2→v3) |
| anything else | - | reject `bad_magic` |

For `QWBIN3`:

- `version_major != 3` => `unsupported_version`.
- `version_major == 3`, `version_minor == 0`: full v3.0 validation.
- `version_major == 3`, `version_minor > 0`: a 3.0 reader MUST NOT silently
  misparse newer minor files. It MAY attempt a compatibility read only if
  every set header flag bit, directory kind, payload_version, dtype,
  quantization scheme, op ID and required section ID is understood by the
  reader; any unknown required feature MUST reject with `unsupported_feature`
  (or `unsupported_version` if the container structure itself is unknown).
  Writers targeting 3.0 MUST emit `version_minor = 0`.
- The v3 reader MUST verify header magic, flags mask (only known bits 0..7
  allowed; bits 8..31 nonzero => reject), `HAS_SECTION_GRAPH`/`LE`/
  `ZERO_COPY_CLEAN` required flags, `header_size == 128`, `checksum_alg == 1`,
  and the directory/footer rules of sections 2–6. A v2 magic file bypasses
  SectionGraph/ModelConfig requirements and uses v2 validation rules plus the
  compatibility rules below.

For `QWBIN2`:

- The v2 header/footer/directory rules are exactly `qbin-v2.md`; magic
  `QWBIN2\0\0`, footer `QWFTR2\0\0`, end magic `QEND2\0\0\0`, version 2.0,
  section IDs from the v2 allocation table, payload versions 1, section
  count <= 4096.
- A v3 reader MUST support reading v2 files for sections 1, 2, 16–19,
  32, 33, 48–52, 64–70, 80–84 and 96–103 using their v2 layouts, and reject
  v2 files with unknown required extensions or v3-only section IDs/kinds.
  Section 5 content graph and all v3-only features are absent in v2 files.
- v2 readers encountering `QWBIN3` magic fail with `bad_magic`/
  `unsupported_version`; this spec does not require old readers to parse v3.

### 22.2 Mixed v2/v3 payload compatibility inside v3 files

A v3 container (`QWBIN3`) MAY carry v2-layout sections with
`payload_version = 1` for IDs 1, 2, 16–19, 50–52, 64–70, 80–84 and 96–103
(unchanged layouts). For IDs 32 (TensorDirectory), 33 (TensorData), 48
(GraphMeta), and 49 (GraphNodes), v3 writers SHOULD use `payload_version = 2`
(v3 layouts) and MUST use `payload_version = 2` whenever any v3-only feature
is present. A v3 reader MUST also accept `payload_version = 1` for IDs
32/33/48/49 using the v2 layouts and v2 semantic rules:

- ID 32 pv1 => `TensorDirHeader` 32 bytes + `TensorDesc` 128 bytes, dtypes
  1..6, schemes 0..3, f32 scales, i32 zero points, `flags` bit3 tied must be
  rejected; ID 33 pv1 is the same raw blob. v3-only tensor features
  (schemes 4–8, dtypes 7–19, sparse_view, MoE/fast-weight flags, streaming
  chunk fields, per-region scale/zero-point CRCs) are unavailable, and
  descriptors with `sparse_entry`/`moe`/`adapter`/`fast_weight` storage bits
  are invalid under pv1. pv2 TensorDesc fields are not reinterpreted over pv1
  records.
- ID 48 pv1 => GraphMeta 32 bytes (v2 `version = 1`) and ID 49 pv1 =>
  GraphNode 64 bytes (`op` u16), with sections 50–52 v2 layouts; the v3
  graph state fields (`GraphMetaV3` op/subgraph counts, `GraphNodeV3` op_id
  u32/tensor_ref/subgraph_id/kernel_hint_index, extra flags) are absent.
  Built-in op IDs 1..23 apply. If IDs 48/49 are pv1, sections 53/54 MUST NOT
  be present (or must be treated as inconsistent) and nodes cannot reference
  section 155 hints by index.
- Mixing pv1 and pv2 within a tightly coupled pair is invalid: 32 pv1
  requires 33 pv1 (if 33 present); 48 pv1 requires 49 pv1 (if 49 present).
  A v3 reader MAY upgrade a pv1 pair in memory to its v3 view for consumers
  but MUST validate all pv1 fields with v2 rules first and must not accept
  out-of-range v2 schemes/zero-points.

A v3 writer emitting a v3 file for maximum compatibility MAY keep v2-layout
sections pv1 for IDs that have no v3 changes. Consumers must dispatch on
`payload_version` and the section ID, never on file magic alone.

### 22.3 Migration from v2 to v3 (normative mapping)

Migration reads and fully validates the v2 file first (including v2 CRCs,
ordering, string/tensor/graph rules), then writes a new v3 file; it never
edits a v2 file in place. Migration preserves semantics losslessly when all
features are representable in v3; otherwise it MUST fail with
`unsupported_feature` rather than drop data.

Mapping:

1. **Container**: write 128-byte v3 header with magic `QWBIN3\0\0`, major 3,
   minor 0, `header_size=128`, section_count = number of output sections,
   flags = `LE | ZERO_COPY_CLEAN | HAS_SECTION_GRAPH` plus `STRICT_CHECKSUMS`
   / `DETERMINISTIC_BUILD` as appropriate for the migrated bytes (do not set
   `SIGNED`, `STREAMING_PLAN` or `FUSED_PLANS` unless those sections are
   emitted). Write 64-byte v3 footer (`QWFTR3\0\0`, `QEND3\0\0\0`), recompute
   all CRC32C/CRC32 and `file_size`, `header_crc32c`, `directory_crc32c`,
   `footer_crc32c`, `file_crc32c`. Directory entries are sorted by ascending
   payload offset and written in ascending section-ID order with `alignment
   = 64` (or the v2 entry alignment if >= 64 and required), new v3 kinds per
   section 6.2, and `payload_version` per the table in section 6.3.
2. **Unchanged sections**: copy payloads byte-for-byte and keep
   `payload_version = 1`, `count`, and inner offsets for IDs 1, 2, 16–19,
   50–52, 64–70, 80–84, 96–103. String IDs remain valid because section 2 is
   copied unchanged. All absolute offsets in directory/footer are rewritten
   for the new layout, but section-relative offsets inside payloads are
   unchanged. Preserve section 1 Meta keys/values; add optional Meta key
   `"qbin.migrated_from"` = `"2.0"` only if the tool wants provenance (do not
   alter existing keys).
3. **TensorDirectory/TensorData (32/33)**: prefer upgrading to
   `payload_version = 2`:
   - Use the 48-byte `TensorDirHeaderV3` (`version=2`, `flags` bit0 `LE`,
     `tensor_count` = v2 tensor_count, `descriptor_size=256`,
     `header_crc32c`/`table_crc32c` computed, reserved zero). Freeze the v2
     `data_section_size` field as the new section 33 `size` (already equal by
     v2 validation).
   - For each v2 `TensorDesc` (128 B) in descriptor order, emit a 256-byte
     `TensorDescV3`: `name_str`, `dtype`, `layout`, `rank`, `quant_axis`,
     `dims[0..7]`, `data_offset`, `data_size`, `scales_offset`,
     `zero_points_offset` copied directly. Map `flags` bits 0/1/2 to
     `storage_flags` bits 0/1/2; reject if v2 bit3 (`tied`) set. Set
     `storage_flags` bits 3..7 = 0. Map v2 `quant_scheme`: 0→0, 1→1,
     2→2, 3→3; `quant_group_size` widened u8→u32 (v2 value preserved; v3
     pv2 allows power-of-two 2..4096 and group rule per section 11.4; v2
     values 16..1024 pass). Set `scale_format=0` (f32), `zero_format=3`
     (i32) when zero points present else 0, `codec_flags=0` (affine schemes
     1–3, not symmetric), `tensor_id` = descriptor index,
     `data_section=33`, `scales_section=33 if scales present else 0`,
     `zero_points_section=33 if zero points present else 0`,
     `sparse_entry=UINT32_MAX`. Set `scales_size = v2 scale_count * 4`
     (or `0` if no scales), `zero_points_size = v2 zero_point_count * 4`
     (or `0` if no zero points). Set `storage_stride=0`,
     `bandwidth_class=0`, `prefetch_priority=UINT32_MAX`,
     `min_chunk_bytes=max_chunk_bytes=0`, `stream_order=UINT64_MAX`,
     `expert_id=UINT32_MAX`, `moe_layer_id=UINT32_MAX`, reserved zero.
     Set `data_crc32c` = v2 `data_crc32c`; recompute `scales_crc32c` and
     `zp_crc32c` from the referenced v2 payload bytes (0 if absent). v2 zero
     points are i32 little-endian and map exactly to `zero_format=3`.
   - Copy section 33 payload bytes unchanged, update directory `payload_version
     = 2`, `count = 0`, `BLOB` flag; section-relative offsets stay identical
     so `data_offset`/`scales_offset`/`zero_points_offset` remain valid.
   - If the tool chooses not to upgrade, it MAY emit IDs 32/33 with
     `payload_version = 1` (v2 bytes unchanged); v3 readers accept that only
     for files without v3-only tensor features. Migration tools SHOULD
     upgrade and MUST be deterministic.
4. **Graph (48–54)**: copy sections 50–52 unchanged pv1. Upgrade 48 to
   `GraphMetaV3` 64 B: magic `QGRF`, `version=2`, `flags` = v2 bit0
   `TOPOLOGICALLY_SORTED` and v2 bit1 `HAS_DYNAMIC_SHAPES` preserved, bits
   2..4 = 0 unless the tool emits 53/54/refs; `node_count`, `edge_count`,
   `attr_count`, `attr_data_size`, `input_count`, `output_count` copied;
   `op_count=0`, `subgraph_count=0`, `node_record_size=96`,
   `op_registry_crc32c=0`, `subgraph_crc32c=0`, reserved zero. Upgrade 49 to
   `GraphNodeV3` 96 B: `name_str`, `in_edge_off`, `in_edge_count`,
   `output_count`, `attr_off`, `attr_count` copied; `op_id` = v2 u16 `op`
   zero-extended to u32 (preserve 1..23); `flags` = 0; `tensor_ref` may be
   populated from the node's `tensor` attribute for CONST/INPUT/OUTPUT if
   present and valid, else `UINT32_MAX` (the attribute is still copied and
   authoritative for v2-style nodes); `subgraph_id=UINT32_MAX`,
   `kernel_hint_index=UINT32_MAX`, reserved zero. Upgrade header directory
   payload_version to 2 for 48/49. Alternatively keep 48/49 pv1 with v2
   byte layouts; v3 readers accept both, but pv1 graph cannot use sections
   53/54 or node kernel-hint indices.
5. **Add SectionGraph (ID 5)**: REQUIRED. Header `"QSGR"`, version 1,
   `node_count = section_count` (including section 5), one `SectionNodeRec`
   per directory section sorted by ascending section_id. Emit `dep_off`/
   `dep_count` contiguous slices and sorted edges for real dependencies:
   - sections 32, 48, 49, 50, 51, 52, 53, 54 reference section 2 (strings)
     with relation `REFERENCES`, optional if 2 absent;
   - section 32 references section 33 (`CONTAINS` or `REFERENCES`) when 33
     is present;
   - graph nodes/edges/attrs reference tensor directory (49→32) when 32
     present (relation `REFERENCES`/`CONTAINS` as appropriate);
   - index sections/tokenizer bindings reference section 2/16 as in v2
     dependencies (writer emits at least string, tokenizer, model/index
     structural edges it knows); optional edge flag for absent optional
     sections;
   - section 5's own node has `dep_count=0`. `edge_count`/`ref_count` may be
     0 refs; do not invent invalid self edges or cycles. `HAS_SECTION_GRAPH`
     flag set. Nodes/edges must satisfy section 10 contiguous ordering; no
     cycles.
6. **New optional metadata**: migration MAY emit section 9 `MigrationHints`
   with magic `QMIH`, version 1, flags bit0 lossless, bit1 added_section_graph,
   bit2 upgraded_tensors as applicable, source_major=2, source_minor=0,
   `source_file_crc32c` = source footer `file_crc32c`, `source_meta_crc32c` =
   source section 1 directory CRC32C, target_major 3, target_minor 0,
   `migrated_section_count` = number of copied source sections. It MUST NOT
   emit sections 3–8 unless the source has data for them or the tool can
   derive them; in particular ModelConfig/TokenizerCompat are optional in v3
   and must not be fabricated with wrong CRC/fingerprints. Section 9 is
   optional; files can be valid without it.
7. **Not representable in v2 source**: v2 has no v3-only sections/records;
   migration only creates v3 features if explicitly requested and provided
   with valid source data (for example adding a higher-level ModelConfig from
   metadata). Migration MUST NEVER fabricate tensor quantization metadata,
   signatures, MoE tables or graph ops. Unsupported v2 extension IDs >= 256
   that are REQUIRED make migration fail `unsupported_feature`. Optional
   unknown extensions are not copied by default; a migration tool may copy
   them only with an explicit extension handler that preserves the payload
   byte-for-byte, assigns the matching v3 kind, and marks the SectionGraph
   edge optional. Tools without such a handler skip optional extensions and
   record that decision in their result output, not in the file.
8. **Determinism**: migration output must be deterministic for identical
   input bytes and tool version: same section ordering, same aligned offsets,
   zero padding, stable header `created_unix` handling (copy source or set 0
   when reproducible), same CRCs. The output MUST validate under v3 open and
   round-trip all copied section payloads byte-identically.
9. **Downgrade v3→v2**: only possible when the source uses no v3-only
   sections/features and IDs 32/33/48/49 can be represented as pv1 v2 layouts.
   The tool converts pv2 tensor/graph records back to v2 widths (rejecting
   schemes 4–8, dtypes 7–19, sparse/MoE/streaming/adapter fields, custom ops,
   subgraphs, etc.), removes section 5 (and v3 metadata), writes v2
   magic/footer/header/kind values, and recomputes all CRCs/layout. Lossless
   downgrade is never possible if any v3-only section is present.

### 22.4 Compatibility rules summary

- **Forward**: unknown optional section IDs may be skipped; unknown required
  IDs reject `unknown_required_section`; unknown kinds reject; unknown header
  flag bits reject; unsupported payload_version rejects
  `unsupported_feature`; unknown dtype/quant scheme/op reject when used.
- **Backward**: v3 reader accepts v2 magic files (core sections listed in
  22.1) and v3 files carrying pv1 layouts for 32/33/48/49 with v2 semantic
  restrictions; it accepts v2-layout unchanged sections under pv1.
- **Mixed within v3**: pv1 tensor pair and pv1 graph pair constraints in
  22.2; v3-only sections with pv1 tensor/graph pairs are rejected.
- **Feature flags**: `HAS_SECTION_GRAPH` and section 5 coupled; `SIGNED` and
  section 7 coupled; `STREAMING_PLAN` and section 152 coupled; `FUSED_PLANS`
  and section 156 coupled. Writers MUST keep them consistent; readers reject
  mismatches.
- **Endianness**: only little-endian files are valid; big-endian hosts must
  swap into owned memory or reject `big_endian_unsupported`, never
  reinterpret in place.
- **Extension policy**: IDs `256..65535` may be used by experimental
  sections; required extensions must be rejected if unknown; standard v3.0
  range IDs not in section 6.3 table are reserved and MUST NOT be emitted by
  v3.0 writers (except future minor revisions with version negotiation).

---

## 23. Validation limits and errors

### 23.1 Limits

All v2 limits retain their values for the corresponding v2-layout fields;
v3 adds/extends:

| quantity | limit |
|---|---:|
| file size | `2^48 - 1` bytes |
| section count | `8192` |
| section size | `2^46 - 1` bytes |
| section alignment | power of two, `64 <= alignment <= 2^20` |
| string pool entries | `2^24 - 1` |
| single string length | `2^24 - 1` bytes |
| tokenizer vocab size | `2^20` |
| tokenizer merges | `2^20 - 1` |
| token max byte length | `4096` |
| tensor count | `2^24` |
| tensor rank | `8` |
| tensor elements | `2^48` |
| descriptor table bytes | `tensor_count * 256 <= section size`, checked without overflow |
| quantization group size | power of two `2..4096` (scheme 3/5/6); pv1 `16..1024` |
| scale/zero-point count per tensor | `2^32 - 1` and `count * width <= section size` |
| scale/zero width | 1, 2 or 4 bytes per format table (section 11.4) |
| sparse entries | `2^24` |
| sparse `nnz` per entry | `2^32 - 1` |
| sparse block dims | each `1..2^16`, block element count bounded by section size |
| MoE layers | `4096` |
| MoE experts total | `2^20` |
| MoE top-k | `1..64` and `<=` layer expert count |
| MoE tensor map records | `8 * expert_count_total` (bounded `2^23`) |
| graph nodes | `2^24` |
| graph edges | `2^26` |
| node attributes | `2^16` per node |
| attribute array elements | `2^24` per attribute |
| custom ops | `2^16`; attr schema per op `2^12`; total schema `2^20` |
| subgraphs | `2^16` |
| trace events | `2^24` |
| reasoning cache entries | `2^24` |
| reasoning cache entry bytes | `<= max_entry_bytes <= 2^32 - 1` |
| KV layers | `1..4096` |
| KV head_dim | `1..2048` |
| KV max_seq_len | `2^24` |
| KV page_size | power of two `1..1024` (paged) |
| KV total pages | `2^28` |
| training checkpoints records | `2^24` |
| training optimizer records | `2^24` |
| training deltas | `2^24` |
| training rollback segments | `2^24` |
| training history records | `2^24` |
| adapters | `2^16`; targets per adapter `2^20`; total targets `2^20` |
| adapter rank | `1..256` (lora/qlora) |
| fast-weight entries | `2^24` |
| streaming entries | `2^24` |
| streaming distinct tensors | `2^24` |
| streaming min/max/effective chunk bytes | multiple of 64, `64..2^30`, `min <= max`, `max_memory_bytes <= 2^46` |
| bandwidth classes | `1..31` unique (class 0 reserved) |
| layout chunks | `2^26` total per section; `2^24` per tensor |
| kernel hints | `2^24` |
| fused kernels | `2^24`; node slice in bounds |
| offload entries | `2^24`; device_count `<= 64` |
| manifest entries | `2^24` |
| signature keys | `1024` |
| signatures | `4096` |
| meta records | `2^20` |
| documents / terms | `2^28` |
| postings per term / total postings | `2^32 - 1` / `2^36 - 1` |
| posting block size | `1..64` |
| validation recursion | none; iterative DAG/cycle/graph traversal only |

Any count or byte size above a limit is `limit_exceeded`. All arithmetic
(count * record_size, offset + size, align_up, CRC range, dims products,
group counts, page counts) MUST be checked for unsigned overflow before use;
overflow is `overflow`. Checks that would require scanning unbounded loops
must stop at the first violation, and nested section validation uses
iterative stacks/queues with explicit visited state, never recursion.

### 23.2 Error codes

Stable machine-readable codes extend the v2 set:

`bad_magic`, `unsupported_version`, `unsupported_feature`, `truncated`,
`bad_header_crc`, `bad_footer`, `bad_file_crc`, `bad_directory_crc`,
`bad_section_crc`, `bad_section_bounds`, `section_overlap`,
`misaligned_section`, `duplicate_section`, `unknown_required_section`,
`bad_record_size`, `bad_string_id`, `bad_string_pool`, `bad_meta`,
`bad_tokenizer`, `bad_tokenizer_compat`, `bad_model_config`, `bad_model_spec`,
`bad_provenance`, `bad_migration_hints`, `bad_section_graph`,
`bad_section_ref`, `bad_tensor`, `bad_quant`, `bad_codec`, `bad_sparse`,
`bad_moe`, `bad_graph`, `bad_op_registry`, `bad_subgraph`, `bad_attr`,
`bad_index`, `bad_index_binding`, `bad_postings`, `bad_docmap`,
`bad_pattern`, `bad_reasoning`, `bad_trace`, `bad_reasoning_cache`,
`bad_kv_cache`, `bad_adapter`, `bad_fast_weight`, `bad_streaming_plan`,
`bad_bandwidth_hints`, `bad_layout`, `bad_kernel_hints`,
`bad_fused_kernels`, `bad_offload`, `bad_training`, `bad_manifest`,
`bad_signature`, `untrusted_key`, `bad_section_order`, `big_endian_unsupported`,
`overflow`, `limit_exceeded`.

Checks not specific to one section report `bad_directory_crc`,
`bad_section_bounds`, `misaligned_section`, `section_overlap`,
`duplicate_section`, `unknown_required_section`, or `bad_section_crc` as
appropriate; uncovered/unknown flags bits use `unsupported_feature`;
out-of-range reserved bit patterns in flags reject the same way as unknown
features.

---

## 24. Worked byte-layout examples

All multi-byte integers below are little-endian unless written as byte
sequences. CRC values are omitted or placeholders; readers compute them per
section 5.

### 24.1 Minimal v3 container layout (Strings + SectionGraph)

Two sections: ID 2 `Strings` (kind 2) and ID 5 `SectionGraph` (kind 9,
REQUIRED). String pool count = 1 (only empty string at ID 0): header 40 B +
entry 16 B = 56 B, `data_off = align8(56) = 56`, `data_size = 0`, payload size
56. SectionGraph has 2 nodes, 0 edges, 0 refs: header 48 + 2*24 = 96; padding
to edges_off = 96; refs_off = 96; payload size 96. Both sections have
`alignment = 64`.

```text
offset 0..127     header (magic QWBIN3\0\0 at 0, version 3.0 at 8/10,
                  section_count=2 at 16, flags=0x13 at 20,
                  directory_offset=128, directory_size=128,
                  first_section_offset=256 at 88)
offset 128..191   directory entry 0: id=2, kind=2, flags=0,
                  offset=256, size=56, count=1, alignment=64, pv=1
offset 192..255   directory entry 1: id=5, kind=9, flags=REQUIRED(1),
                  offset=320, size=96, count=2, alignment=64, pv=1
offset 256..311   Strings payload (40-byte header + 16-byte entry);
                  [312..319] zero gap
offset 320..415   SectionGraph payload: header(48) + nodes:
                  node0: id=2, kind=2, pv=1, dep_off=0, dep_count=0
                  node1: id=5, kind=9, pv=1, dep_off=0, dep_count=0
                  edges_off=96, refs_off=96, no edges/refs
offset 416..447   zero gap to 64-byte alignment
offset 448..511   footer (64 bytes)
```

Section 5 ends at `320 + 96 = 416`; `align64(416) = 448`; footer occupies
`[448, 512)`, so `file_size = 512`, `footer_offset = 448`. Header `file_size =
512`, `footer_offset = 448`. Directory entries are sorted by ascending payload
offset (256 then 320), which also equals ascending ID order here. Header
`flags` = bit0 LE (1) | bit1 ZERO_COPY_CLEAN (2) | bit4 HAS_SECTION_GRAPH
(16) = `0x13`; bits 2/3 may be added by the writer if set. `feature_bits` =
bit1 Strings (2) and bit8 Control/integrity (256) = `0x102` (informational).
Footer magic `QWFTR3\0\0`, end magic `QEND3\0\0\0`, footer_size 64, copies of
directory offset/size/CRC, file_size and file_crc32c.

### 24.2 Header magic and footer anchors

```text
Bytes 0..7:    51 57 42 49 4E 33 00 00   "QWBIN3\0\0"
Bytes 8..9:    03 00                     version_major = 3
Bytes 10..11:  00 00                     version_minor = 0
Footer 0..7:   51 57 46 54 52 33 00 00   "QWFTR3\0\0"
Footer 56..63: 51 45 4E 44 33 00 00 00   "QEND3\0\0\0"
```

Header CRC example recipe: serialize 128 bytes with bytes 28..31 zeroed,
compute CRC32C over exactly 128 bytes, store result at offset 28; do not
recompute after inserting the CRC for validation (zero bytes 28..31 before
checking). Footer CRC uses bytes 0..63 with bytes 36..39 zeroed.

### 24.3 Packed integer dtypes

- **i4**, values `[-1, 2, -8]` (elements 0,1,2): nibble codes `F`, `2`, `8`.
  Element 0 low nibble, element 1 high nibble → byte 0 = `0x2F`; element 2
  low nibble of byte 1, high nibble zero → byte 1 = `0x08`.
  Bytes: `2F 08` (`ceil(3/2) = 2`).
- **i2**, values `[-2, -1, 0, 1, -2]`: codes `2, 3, 0, 1, 2` (two's
  complement in 2 bits: `-2=10`, `-1=11`, `0=00`, `1=01`). Byte 0 packs
  elements 0..3 low bits first: `2 | (3<<2) | (0<<4) | (1<<6) = 0x4E`;
  byte 1 low bits hold element 4 = `0b10`, unused high bits zero -> `0x02`.
  Bytes: `4E 02` (`ceil(5/4) = 2`).
- **i3**, values `[-4, -1, 0, 3]`: codes `4, 7, 0, 3` in 3 bits two's
  complement. Bitstream little-endian: bits value = `4 | (7<<3) | (0<<6) |
  (3<<9) = 4 + 56 + 0 + 1536 = 1596 = 0x06_3C`; byte 0 = `0x3C`, byte 1 =
  `0x06`. Bytes: `3C 06` (`ceil(3*4/8) = 2`).
- **i8** values `[-128, -2, 0, 127]`: bytes `80 FE 00 7F`.

For all packed types unused high bits/nibbles in the final byte MUST be zero.

### 24.4 Per-group affine i4 tensor and scales/zero points

Tensor: rank 2, dims `[1, 8]` (8 elements), dtype i4 (code 4),
`quant_scheme = 3` (per-group affine), `quant_axis = 1`,
`quant_group_size = 4`, `scale_format = 0` (f32), `zero_format = 1` (i8),
`storage_flags = 0x04` (has_zero_points), `codec_flags = 0`.

- `elems = 8`, `data_size = ceil(8/2) = 4`.
- `rows = 1`, `cols = 8`, `groups_per_row = ceil(8/4) = 2`,
  `group_count = 2`; `scale_count = zero_count = 2`.
- `scales_size = 2 * 4 = 8`, `zero_points_size = 2 * 1 = 2`.

Example values: data bytes `12 34 56 78`; scales f32 `[0.5, 0.25]` → bytes
`00 00 00 3F 00 00 80 3E`; zero points i8 `[0, -3]` → bytes `00 FD`.
Layout in section 33: `data_offset = 0` (or any 64-aligned base, e.g. 1024),
size 4; pad to next 64 -> `scales_offset = 64`, size 8; pad to next 64 ->
`zero_points_offset = 128`, size 2; section ends at 130 but is padded/next
region to 64 alignment. `data_crc32c = CRC32C(12 34 56 78)`,
`scales_crc32c = CRC32C(00 00 00 3F 00 00 80 3E)`,
`zp_crc32c = CRC32C(00 FD)`. Descriptor offsets (relative to descriptor
start): `dtype` at 4 = `04 00`; `rank` at 8 = `02`; `quant_scheme` at 9 = `03`;
`quant_axis` at 10 = `01`; `storage_flags` at 11 = `04`;
`quant_group_size` at 12 = `04 00 00 00`; `scale_format` at 16 = `00`;
`zero_format` at 17 = `01`; `codec_flags` at 18 = `00 00`;
`data_offset` at 104, `data_size` at 112, `scales_offset` at 120,
`scales_size` at 128, `zero_points_offset` at 136, `zero_points_size` at 144,
`data_crc32c` at 184, `scales_crc32c` at 188, `zp_crc32c` at 192 (section
11.1).

### 24.5 Block-fp example (`block_fp`, e8m0 scales)

Tensor: rank 1 or `[1, 8]` flattened, dtype i8 (code 3), `quant_scheme = 5`,
`quant_axis = rank - 1`, `quant_group_size = 4`, `scale_format = 2` (e8m0),
`zero_format = 0` (no zero points), `codec_flags` bit1 `block_fp` set
(`0x0002`). `elems = 8`, `rows = 1`, `cols = 8`, `groups_per_row = 2`,
`group_count = 2`.

- Data i8 bytes: `04 FE 00 02 03 FF 01 00` → signed values
  `[4, -2, 0, 2, 3, -1, 1, 0]` (`FE = -2`, `FF = -1`).
- Scales e8m0 bytes: `7D 7F` → exponents 125, 127 → factors `2^(125-127) =
  2^-2 = 0.25` and `2^(127-127) = 1.0`.
- Group 0 dequant: `[4, -2, 0, 2] * 0.25 = [1.0, -0.5, 0.0, 0.5]`.
- Group 1 dequant: `[3, -1, 1, 0] * 1.0 = [3.0, -1.0, 1.0, 0.0]`.
- `data_size = 8`, `scales_size = 2`, `zero_points_size = 0`,
  `scales_offset`/`zp_offset = 0` when absent. E8M0 byte `0xFF` (255) is
  always invalid; `0x00` = `2^-127` is valid finite.

### 24.6 Sparse COO example (section 34–36)

Sparse entry: `id = 0`, `name_str = 5`, dtype f32 (code 1), rank 2, format 0
(COO), flags `3` (`sorted_indices | unique_indices`), dims `[2, 3]`, `nnz =
2`, `index_width = 2` (u16 coordinates), `index_section = 35`,
`value_section = 36`.

Coordinates `(0,1)` and `(1,2)`:

```text
section 35 index blob (8 bytes):
00 00 01 00   record 0: row 0, col 1 (u16 LE each)
01 00 02 00   record 1: row 1, col 2
section 36 value blob (8 bytes):
00 00 A0 40   5.0f32  (0x40A00000 LE)
00 00 00 C0  -2.0f32  (0xC0000000 LE)
```

With `index_offset = 0`, `index_size = 8`, `value_offset = 0`,
`value_size = 8`, `nnz = 2`. A `TensorDescV3` representing this sparse tensor
sets `storage_flags` bit4 (`sparse_view`, `0x10`), `sparse_entry = 0`,
`data_section = 0`, all data/scale/zp sizes/offsets zero, `quant_scheme = 0`,
and matching dtype/rank/dims. `index_crc32c = CRC32C(index bytes)`,
`value_crc32c = CRC32C(value bytes)`; sparse value regions in section 36 need
not be sorted beyond COO coordinate ordering flags.

### 24.7 SectionGraph layout example

Five sections could be IDs 2 (Strings), 5 (SectionGraph), 32
(TensorDirectory), 33 (TensorData), 49 (GraphNodes), with nodes sorted by
ID: `[2, 5, 32, 33, 49]`, `node_count = 5`, edges:
`(src=32, dst=2, relation=2 REFERENCES)`, `(src=32, dst=33, relation=1
CONTAINS)`, `(src=49, dst=2, relation=2)`, `(src=49, dst=32, relation=2)`,
and maybe `(src=49, dst=50, ...)` if present.

```text
nodes_off = 48
edges_off = align8(48 + 5*24) = align8(168) = 168
edges (16 B each, sorted by src, dst, relation):
  node0 id=2  kind=2 pv=1 dep_off=0 dep_count=0
  node1 id=5  kind=9 pv=1 dep_off=0 dep_count=0   (section 5 has no deps)
  node2 id=32 kind=4 pv=2 dep_off=0 dep_count=2
  node3 id=33 kind=4 pv=2 dep_off=2 dep_count=0
  node4 id=49 kind=5 pv=2 dep_off=2 dep_count=2
edge[0] = (32, 2, 2, 0, 0)
edge[1] = (32, 33, 1, 0, 0)
edge[2] = (49, 2, 2, 0, 0)
edge[3] = (49, 32, 2, 0, 0)
refs_off = align8(168 + 4*16) = align8(232) = 232
```

Each node's `dep_off` counts edges in node-index order; total edges 4. If
`query/load` starts at section 49, its non-optional closure is {49, 2, 32,
33} (assuming edge 49→32 and 32→2/33), so a selective reader validates those
before exposing graph nodes. `SectionRefRec` example: `from=49, to=32,
kind=1 (tensor), flags=0, ref_index=0, aux=0` (node 0 refers to tensor 0),
24 bytes; `refs_off = 232`, payload size `232 + 24 = 256`, already 64-aligned.

### 24.8 KV page stride example

KVCacheConfig: `head_count = 2`, `kv_head_count = 1`, `head_dim = 5`,
`max_seq_len = 6`, `page_size = 3`, `dtype = f16` (2 bytes), not quantized,
paged (`flags` bit0). `index_size` determines e.g. `page_count = 4` over
`layer_count = 2` → 2 pages per layer; `section 112 size = 4 * 24 = 96`.

```text
elem_size = 2
raw_page_bytes = kv_head_count * page_size * head_dim * elem_size
               = 1 * 3 * 5 * 2 = 30 bytes
page_stride = align64(30) = 64
k_size = v_size = 2 pages * 64 = 128 bytes per layer
```

Layer 0 page 0 K at `k_offset + 0`, page 1 K at `k_offset + 64`; V similarly
at `v_offset + page_id*64`. For KV head `h=0`, token slot `t=2`, element
offset within page = `((0*3) + 2) * 5 * 2 = 20` bytes. Only bytes `[0,30)` of
each 64-byte page stride are raw K/V data; bytes `[30,64)` are zero padding
and excluded from page CRC (page CRC covers 30 raw K bytes concatenated with
30 raw V bytes). `KVPageRec` for layer 0 page 0: `layer_id=0, page_id=0,
token_start=0, token_count=3, flags=1, crc32c=CRC32C(K_raw||V_raw)`.

### 24.9 Adapter LoRA example

AdapterDesc: `kind = 0` lora, `rank = 2`, `alpha = 4.0`, target tensor
`[out=8, in=4]` f32-like patch dtype f16 for example; target table 1 record
(`target_count = 1`). `A = [2, 4]` f16 → `2*4*2 = 16` bytes; `B = [8, 2]`
f16 → `8*2*2 = 32` bytes. Scale `alpha / rank = 2.0`. Delta for weight `W`
is `W' = W + 2.0 * B*A`. `AdapterTargetRec`: `tensor_id = target`,
`rank = 2`, `flags = 0x0001` (`is_lora`), `alpha = 4.0`,
`dtype = 2` (f16), `quant_scheme = 0`, `a_offset` after the 96-byte target
table at 64-aligned offset, `a_size = 16`, `b_offset` at next 64-aligned
offset, `b_size = 32`; CRC fields over each region. Adapter region
`data_size` includes table + patches + alignment padding; `data_crc32c`
covers the entire region.

### 24.10 Streaming and layout fields example

For a tensor with `data_size = 300000`, `min_chunk_bytes = 65536`,
`max_chunk_bytes = 262144`, a StreamEntry with `chunk_bytes = 131072`
(semantically effective chunk = 131072, multiple of 64) yields chunks of
131072, 131072, and 37856 bytes for the final chunk (final chunk need not be
multiple of 64). If instead `chunk_bytes = 0`, effective chunk defaults to
`clamp(65536, 65536, 262144) = 65536`. A `LayoutChunkRec` partition of the
same tensor into two chunks would be: chunk 0 `tensor_offset=0,
data_size=131072, chunk_index=0, flags=0`; chunk 1
`tensor_offset=131072, data_size=168928, chunk_index=1, flags=1
(last_chunk)`; both `data_offset`s 64-aligned, each record CRC over its own
chunk bytes.

---

## 25. Determinism and canonical ordering

A writer with header flag `DETERMINISTIC_BUILD` set MUST follow these rules;
all writers SHOULD follow them. A deterministic writer given the same
semantic input and options produces byte-identical output: same section
ordering, offsets, padding, counts, string IDs, table order and CRCs.

### 25.1 Canonical ordering

- **Directory**: entries sorted by ascending payload offset, emitted in
  ascending section-ID order with 64-byte alignment unless a section requires
  more; gaps and tail padding zero.
- **Strings (section 2)**: entry 0 is the empty string; remaining entries
  sorted by strictly ascending raw byte order (unsigned lexicographic), no
  duplicates; string data concatenated in ID order at `data_off`; identical
  strings share one ID.
- **Tensors (section 32)**: descriptors sorted by ascending tensor name bytes;
  tensor IDs are descriptor indices. Regions in section 33 allocated in
  descriptor order with each data/scales/zp region 64-byte aligned; padding
  zero.
- **Sparse (section 34)**: records sorted by ascending `id` (`id == index`).
  COO indices sorted lexicographically with unique coordinates and flags
  bits0/1 set; CSR/CSC offsets monotonic; BLOCK_COO block coordinates sorted.
- **MoE (sections 41–43)**: layers ascending `layer_id`, experts ascending
  `(layer_id, local_index)`, tensor map ascending `(expert_id, slot)`.
- **Graph (sections 49–54)**: nodes topologically sorted (v2 rule), incoming
  edges sorted by `(dst_node, dst_slot)`, attrs sorted by `(node, key bytes)`,
  OpRegistry ops ascending `op_id` with schema sorted by `(op_id, attr name)`,
  subgraphs ascending `subgraph_id`. Custom op/attr assignment and IDs must be
  deterministic for identical registrations.
- **Index/pattern/reasoning**: retain v2 canonical ordering rules unchanged.
- **Caches**: trace events ascending `seq`; reasoning cache ascending
  `(key_hash, key bytes)`; KV layers ascending `layer_id`, pages ascending
  `(layer_id, page_id)`.
- **Training**: checkpoints ascending `(tensor_id, storage_kind,
  optimizer_id)`; optimizers ascending `optimizer_id`; deltas ascending
  `delta_id` per tensor chain; rollback ascending `segment_id`; history
  ascending `step`.
- **Adapters/fast weights**: adapters ascending `adapter_id`, targets
  ascending `(tensor_id, slot)`, fast weights ascending `entry_id` (runtime
  application order `(step_id, entry_id)`).
- **Streaming/execution**: streaming entries ascending
  `(priority, stream_order, tensor_id)` with unique stream_order; bandwidth
  hints ascending class; layout chunks ascending `(tensor_id, chunk_index)`;
  kernel hints ascending `(priority, op_id, key_str, tensor_id)`; fused
  kernels ascending `kernel_id`; offload entries ascending `(tensor_id,
  layer_id, expert_id, data_offset)`.
- **Integrity**: manifest entries ascending `(section_id, segment_kind,
  record_index, offset)`; keys ascending `key_id`; signatures ascending
  `sig_id`; blobs laid out in record order at 8-byte alignment.

### 25.2 Canonical bytes

- Reserved zeros, alignment gaps, intra-row padding, trailing section padding
  and unused packed integer bits are all zero.
- No uninitialized struct padding is ever written; records have no implicit
  padding (explicit field offset tables are authoritative).
- Timestamps (`created_unix`, `trace timestamps`, `expiry_unix`) MUST be 0,
  copied, or an explicitly chosen deterministic value when
  `DETERMINISTIC_BUILD` is promised; otherwise they are informational and
  excluded from semantic equality.
- CRCs are computed over exact payload bytes; SHA-256 signatures are computed
  over exact byte ranges. If `SIGNED`, signature generation must be
  deterministic for deterministic keys (ed25519/P-256 deterministic signing;
  RSA-PSS salt handling documented by writer) or the file is not deterministic.
- ID assignment for records without fixed dense IDs uses sorted order as
  above; no hash-map iteration order may leak into output. Floating-point
  metadata is written as exact IEEE bits; runtime float values never enter
  deterministic structural tables.

### 25.3 Validation determinism

Validation MUST be order-independent in acceptance: any error detected yields
one of the documented machine codes; implementations SHOULD report the first
error in the section 5.3 check order and may stop at the first failure.
Iterative graph/cycle/closure traversal uses deterministic sorted node/edge
order; no recursion is allowed. Validation MUST NOT mutate the mapping or any
file bytes.

---

## 26. Cross-document compatibility and implementation checklist

### 26.1 neural-ir.md and op registry

- Built-in op IDs are exactly 1..23 from `neural-ir.md` (INPUT through
  DEQUANTIZE); v3 `GraphNodeV3.op_id` is a u32 zero-extended compatibility
  field. IDs 24..999 are invalid/reserved; custom ops start at 1000 and MUST
  have a matching section 53 `OpDescRec`/`AttrSchemaRec`.
- Node semantics, arity, attribute names/types and required/optional status
  follow `neural-ir.md` plus OpRegistry for custom ops. GraphAttrs/AttrData
  layouts stay v2 byte-for-byte.
- Graph topo order, edge slot rules, input/output counts and no-name-collision
  rules remain v2 rules applied to `GraphNodeV3`. Subgraphs (section 54) are
  node slices in section 49 with forward-only cross-boundary edges and the
  entry-node rule in section 14.5.

### 26.2 tokenizer.md and tokenizer/index sections

- Tokenizer sections 16–19 keep v2 layouts and semantics defined in
  `tokenizer.md`/`qbin-v2.md`; v3 adds section 20 `TokenizerCompat` to bind
  tokenizer fingerprints to model config and index.
- Section 71 `IndexBinding` binds index sections 64–70 to tokenizer/model;
  index sections keep v2 layouts, varint posting format, doc maps, skip
  records and term ordering unchanged.
- Token IDs in ModelConfig special tokens, vocab/index term token IDs and
  IndexBinding counts MUST be mutually consistent when both groups are
  present. `vocab_size` matches across ModelConfig, TokenizerConfig and
  TokenizerCompat; tokenizer fingerprint uses the FNV-1a 64 definition in
  section 9.3 over exact payload bytes.

### 26.3 model-spec-language.md

- Section 4 ModelSpec carries `language_version = 1` referencing
  `model-spec-language.md` v1; header/content CRC and UTF-8 validation apply.
- ModelConfig fields (sizes, heads, rope, normalization, MoE counts, quant
  default) are the canonical numeric declaration; if ModelSpec content is
  present and declares parameters, implementations SHOULD cross-check them and
  report `bad_model_config`/`bad_model_spec` on contradiction. The binary
  layout never depends on parsing prose unless a consumer requests it.

### 26.4 Tensor/quantization kernels and qbin-v2

- Dtype and quantization code meanings, packing, affine/symmetric/block-fp
  formulas and scale/zero-point formats align with
  `src/qbin/tensors/dtype.hpp` and `src/qbin/tensors/quant.hpp` conventions
  and section 11; kernels perform all dequantization/quantization, loaders
  expose raw mapped spans.
- v2 layout sections retained byte-for-byte are also the compatibility
  contract for v2 readers of downgraded files; v3 readers must implement pv1
  compatibility for 32/33/48/49 as in section 22.2.
- `qbin-v2.md` remains the source of truth for v2-only field semantics not
  restated here; this document is the source of truth for v3 files and all
  v3 layouts/IDs. `migration-v1-to-v2.md` covers v1→v2; section 22.3 covers
  v2→v3.

### 26.5 Implementation checklist for consumers

A conforming v3 reader/writer implementation should cover, in order:

1. Container parse: header/footer/directory checks, magic/version dispatch,
   directory sorting/alignment/overlap/bounds, required flag coupling
   (section 5, 6/7, 152, 156).
2. Section lookup/dispatch by ID + `payload_version`, with unknown optional
   skip and required rejection; pv1/pv2 tensor and graph layouts.
3. String pool validation and ID resolution; ModelConfig/ModelSpec/
   TokenizerCompat/IndexBinding/BuildProvenance/MigrationHints records.
4. Tensor directory, codecs/dtypes, packed sizes, quant schemes and scale/zp
   validation; sparse/MoE cross-check; SectionGraph closure/cycle checks.
5. Graph v3/op registry/subgraphs, index/pattern/reasoning v2 sections.
6. Lazy/zero-copy accessors over mmap; streaming scheduler honoring
   StreamingPlan/BandwidthHints/TensorLayout budgets and order; never
   materializing all weights.
7. Runtime cache/training/adapters/fast-weight sections with range, CRC,
   alignment and cross-reference validation.
8. Execution descriptors (kernel hints/fused kernels/offload), verifying fused
   slices and offload totals; advisory vs required handling.
9. IntegrityManifest SHA-256 coverage/range checks and Signatures
   cryptographic verification/binding; reject invalid signed files.
10. Deterministic writer path (canonical ordering, zero padding/reserved,
    recomputed CRCs, sorted directory), migration v2→v3 tooling, validation
    limits/overflow safety, and iterative traversal only.

### 26.6 Non-goals for v3.0

Compression (`COMPRESSED` flag reserved and MUST be 0), whole-file
`target_kind = 2` signatures, mutable training in-place edits, unconverted v1
reading, encrypted sections, and non-little-endian in-place mmap interpretation
are out of scope for v3.0. Unknown features are rejected rather than guessed.

