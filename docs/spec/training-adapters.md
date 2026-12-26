# QWAN Training Adapters and Artifacts

Status: normative, Run 3 schema `training.adapters.v1`.
Authority for the thesis, budgets and acceptance language is
[`training-thesis.md`](training-thesis.md); method contracts are in
[`training-methods.md`](training-methods.md); the one-pass workflow is in
[`training-onepass.md`](training-onepass.md); C++ interfaces and progress
hooks are in [`training-api.md`](training-api.md).

This document defines the persisted bytes and lifecycle of instant-training
artifacts: adapter packages (`QADP`), fast-weight snapshots (`QFWP`),
knowledge deltas (`QKND`) and resumable job checkpoints (`QJOB`). All are
carried in one common `QTRAIN1` package container. Base banks remain
immutable; no artifact in this document modifies a base file in place.

Normative keywords are MUST, MUST NOT, SHOULD, SHOULD NOT and MAY. All
multi-byte integers are little-endian; `f32` is IEEE 754 binary32, `f16` is
IEEE 754 binary16, `u8/u16/u32/u64` are unsigned. Record offsets in tables are
exact byte offsets from the start of the record or payload named in that
section. CRC32C, CRC32 and SHA-256 algorithms and test vectors are those of
`qbin-v3.md` section 5.1. Reserved fields MUST be written zero and rejected
when nonzero unless a later minor version defines them. All count, size,
offset, product and alignment arithmetic MUST be overflow-checked before use.

---

## 0. Relationship to qbin v3 and non-allocated IDs

`qbin-v3.md` is the byte-layout authority for `.qbin` files and already
defines training state (sections 120-127), adapter tables (sections 136-138),
fast-weight tables (sections 144-146), and index/pattern/reasoning tables
(sections 64-71, 80-84, 96-103). This specification allocates **no new qbin
section IDs**. In particular the reserved ranges 158-255 and any unlisted ID
above 157 MUST NOT be used by training artifacts. An earlier draft idea of
training-specific section IDs in the 512 range is deliberately withdrawn: a
v3.0 reader would reject those IDs as reserved.

QTRAIN1 packages are standalone sidecar files. When an artifact must live
inside a qbin v3 file, section 8 defines a strict projection onto the existing
qbin v3 sections. Payloads that cannot be represented by those sections stay
in the QTRAIN1 sidecar and are never silently dropped during projection.

A base file may be qbin v2.0 (read through the v3 compatibility reader) or qbin
v3.0/v3.x as described in `qbin-v3.md` section 22. Instant jobs open it
read-only and record its `BaseFingerprint` (section 1).

Package file naming conventions are informative: `.qadp`, `.qfwp`, `.qknd`,
`.qjob`. Readers MUST dispatch on the `QTRAIN1` header `primary_kind`, never
on the filename extension.

---

## 1. BaseFingerprint

`BaseFingerprint` is a 32-byte SHA-256 digest identifying the semantic base a
training artifact binds to. It is not a signature and not a trust decision.
The CRC32C `ModelConfig.model_fingerprint` is a model-config checksum only and
MUST NOT be substituted for `BaseFingerprint`.

### 1.1 Included semantic content

Compute the digest by streaming the following present sections in ascending
section-id order:

| group | section IDs | semantic content |
|---|---|---|
| model configuration | 3, 4 | `ModelConfig`, `ModelSpec` source bytes |
| tokenizer | 16-20 | tokenizer tables and `TokenizerCompat` |
| tensors | 32-36 | tensor descriptors, data/scales/zero-point bytes, sparse descriptors/blobs |
| MoE | 40-43 | MoE config, layer/expert tables and tensor map |
| graph | 48-54 | graph metadata, nodes, edges, attrs/data, op registry, subgraphs |
| index | 64-71 | index config, docs, content, terms, postings, skip lists, doc map, index binding |
| patterns | 80, 82-84 | pattern table, aliases, pins, cues |
| reasoning | 96-103 | symbols, symbol edges/offsets, rules/conditions, evidence links, type schema, intent seeds |

Sections 1 (Meta), 2 (Strings), 5 (SectionGraph), 6-9 (integrity, signing,
build provenance, migration hints), 104-113 (runtime caches), 120-127
(training state), 136-138 (adapters), 144-146 (fast weights) and 152-157
(streaming/kernel/offload hints) are excluded. String bytes are not excluded:
every string ID referenced by an included section is resolved through section
2 and included as described next.

### 1.2 Semantic normalization

For each included section, parse and validate it with qbin-v3 rules, then
emit a normalized byte stream:

1. Emit section `id` (u32), `payload_version` (u32), `record_count` (u32,
   or 0 for a BLOB), and normalized byte length (u64).
2. Emit records in canonical semantic order: for fixed tables, the on-disk
   canonical record order (tensor name order, term ID order, graph order,
   doc ID order, symbol ID order, rule order, etc.); for BLOBs, the regions in
   canonical descriptor/record order.
3. Replace every string-ID field with `S(str) = u32 length || raw string
   bytes`, where the bytes come from section 2. A zero string ID maps to
   `S("")`. This makes the digest independent of how many unrelated strings
   exist or where they sort in the string pool.
4. Drop physical offsets, byte sizes derivable from offsets, CRC32C/CRC32
   fields, reserved fields, alignment padding, and `created_unix`-style
   informational timestamps. Keep every semantic flag, dimension, dtype,
   quantization code, scale/zero-point byte and tensor/index content byte in
   exactly the order defined by qbin-v3.
5. Tensor data regions are fed as raw stored bytes (including f16/i8/i4
   packing) with their canonical descriptor fields; dequantized values are not
   recomputed for the digest.

The digest input is:

```text
SHA-256( ASCII("QWAN-BASE-FP-V1\0")
       || group_stream )
```

No text encoding, newline or key order is added. `BaseFingerprint` is the
64-character lowercase hexadecimal rendering of the 32 digest bytes.

Validation: a reader that cannot parse any included section MUST fail the base
binding rather than hash unknown bytes. Two bases with equal fingerprints are
treated as the same semantic base; a mismatch yields `BASE_MISMATCH`.

---

## 2. QTRAIN1 common package container

### 2.1 Header (64 bytes)

All offsets are from byte 0 of the package file.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `magic` | bytes `51 54 52 41 49 4E 31 00` = `"QTRAIN1\0"` |
| 8 | 2 | `version_major` | MUST be `1` |
| 10 | 2 | `version_minor` | MUST be `0` for this revision; newer minor follows section 2.5 |
| 12 | 4 | `header_size` | MUST be `64` |
| 16 | 2 | `primary_kind` | payload kind `1..4` for a typed package; `0` only for a generic inspection bundle |
| 18 | 2 | `flags` | see below |
| 20 | 4 | `entry_count` | number of payload directory entries, `1..256` |
| 24 | 4 | `reserved0` | 0 |
| 28 | 4 | `table_crc32c` | CRC32C over exactly `entry_count * 96` directory bytes |
| 32 | 8 | `table_offset` | MUST be `64` |
| 40 | 8 | `total_size` | exact file size in bytes, `<= 2^40` |
| 48 | 4 | `header_crc32c` | CRC32C over bytes `0..63` with bytes `48..51` zeroed |
| 52 | 4 | `reserved1` | 0 |
| 56 | 8 | `created_unix` | informational; MUST be `0` when bit2 of `flags` is set |

Header `flags`:

| bit | name | meaning |
|---:|---|---|
| 0 | `LE` | MUST be 1 (little-endian) |
| 1 | `SHA256_ALL` | every directory entry has flag bit1 set and a nonzero SHA-256 |
| 2 | `DETERMINISTIC` | writer used canonical ordering and zero informational timestamps |
| 3 | `SIGNED` | exactly one payload kind 7 is present and MUST verify |
| 4 | `HAS_META` | optional payload kinds 5 or 6 are present |
| 5-15 | reserved | MUST be zero; readers reject any set unknown bit |

### 2.2 Payload directory entry (96 bytes)

Entries begin at offset 64 and are sorted ascending by `(kind, payload_id)`,
unique, with payload bytes beginning at `align64(64 + 96 * entry_count)` or
later, each offset a multiple of 64.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 2 | `kind` | payload kind from section 2.3 |
| 2 | 2 | `flags` | bit0 `REQUIRED`, bit1 `SHA256_PRESENT`, bits2..15 zero |
| 4 | 4 | `payload_version` | MUST be `1` for kinds 1-7 |
| 8 | 4 | `payload_id` | unique within `kind`, dense `0..n-1` in canonical order |
| 12 | 4 | `reserved0` | 0 |
| 16 | 8 | `offset` | absolute file offset, multiple of 64, `>= align64(64 + 96*entry_count)` |
| 24 | 8 | `size` | payload byte length, `> 0` |
| 32 | 4 | `crc32c` | CRC32C over exactly `size` payload bytes |
| 36 | 4 | `crc32` | CRC32 over exactly `size` payload bytes |
| 40 | 32 | `sha256` | SHA-256 over payload bytes when bit1 set; all zero when clear |
| 72 | 8 | `reserved1` | 0 |
| 80 | 8 | `reserved2` | 0 |
| 88 | 8 | `reserved3` | 0 |

Rules:

- Payloads MUST NOT overlap, MUST lie below `total_size`, and all gaps and
  trailing bytes between `align64(last_payload_end)` and `total_size` MUST be
  zero; `total_size` MUST equal `align64(last_payload_end)` (or `total_size`
  may include zero padding to the next 64 boundary only).
- `primary_kind` MUST match exactly one payload entry of that kind with
  `payload_id == 0`, and that entry MUST have `REQUIRED` set.
- Each kind 1-4 may appear at most once per package. Kinds 5, 6 and 7 may
  appear at most once each. A package with `primary_kind == 0` has no kind 1-4
  payload.
- The header `SIGNED` flag is set iff a kind 7 entry is present. A `SIGNED`
  package is invalid if signature verification fails.
- Readers MUST verify header CRC, table CRC, every entry's CRC32C and CRC32,
  and any present SHA-256 before exposing payload bytes. Lazy readers may
  defer per-payload SHA-256 until first access but MUST verify it before
  trusting that payload.
- A reader that does not implement a payload kind MUST reject the package when
  that entry is `REQUIRED` or when `kind == primary_kind`; a non-required
  unknown kind may be skipped only if its `kind > 7` and `payload_version`
  is known-compatible. In v1.0 an unknown kind `> 7` with `REQUIRED` clear is
  skipped and reported in diagnostics.

### 2.3 Payload kinds

| kind | name | primary package | body specification |
|---:|---|---|---|
| 1 | `ADAPTER_SET` | `.qadp` | section 3 |
| 2 | `FAST_WEIGHT` | `.qfwp` | section 4 |
| 3 | `KNOWLEDGE_DELTA` | `.qknd` | section 5 |
| 4 | `JOB_STATE` | `.qjob` | section 6 |
| 5 | `PROVENANCE` | optional | section 6.3 |
| 6 | `EVALUATION` | optional | section 6.4 |
| 7 | `SIGNATURE` | optional | section 2.6 |

A `.qadp` package MAY also carry optional kind 5/6/7 payloads; a `.qknd`
package MAY carry one kind 1 adapter payload in addition to its primary kind 3
(composition for `ONEPASS_COMPILE` + adapter); a `.qjob` package MAY carry
kind 1 and/or kind 2 payloads referenced by its header. No package may contain
a second primary kind.

### 2.4 Canonical deterministic build

With `DETERMINISTIC` set and the same semantic inputs:

- payload entries are sorted by `(kind, payload_id)`;
- payloads are allocated in table order at 64-byte alignment with zero gaps;
- all string pools and record tables use the canonical orders named in their
  sections;
- `created_unix` and every other informational timestamp are zero;
- optional signatures, if present, are produced deterministically (section
  2.6); otherwise the writer MUST clear `SIGNED` for deterministic builds or
  report `deterministic=false`.

Package bytes are then byte-identical across conforming builds on the same
architecture. `sha256` entry flags and CRCs do not affect identity beyond
their deterministic values.

### 2.5 Version negotiation

Readers accept major `1`, minor `0`; a newer minor is accepted only if every
header flag bit, entry flag bit, payload kind in use and payload_version is
known and no unknown entry is `REQUIRED`. Otherwise fail with
`unsupported_feature`. Major versions other than 1 fail
`unsupported_version`.

### 2.6 Signatures (payload kind 7)

A kind 7 payload binds the semantic payloads of the package. Its body is:

```text
QSIGHeader (64 bytes)
QSigKeyRec[key_count] (64 bytes each) at keys_off = 64
QSigRec[sig_count] (64 bytes each) at sigs_off = align8(64 + 64*key_count)
key public-key blobs then signature blobs at blob_base = align8(sigs_off + 64*sig_count)
```

`QSIGHeader` (64 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QSIG"` |
| 4 | 2 | `version` | 1 |
| 6 | 2 | `flags` | bit0 `REQUIRE_TRUSTED`, bits1..15 zero |
| 8 | 4 | `key_count` | 1..1024 |
| 12 | 4 | `sig_count` | 1..4096 |
| 16 | 32 | `signed_digest` | expected package digest defined below |
| 48 | 8 | `keys_off` | MUST be 64 |
| 56 | 8 | `sigs_off` | MUST be `align8(64 + key_count*64)` |

`QSigKeyRec` (64 bytes), sorted ascending `key_id`, unique and dense
`1..key_count`:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `key_id` | 1..key_count |
| 4 | 2 | `algorithm` | 1 ed25519, 2 ecdsa_p256_sha256, 3 rsa_pss_sha256, 4 custom; 5..65535 reserved |
| 6 | 2 | `flags` | bit0 trusted, bit1 embedded, bits2..15 zero |
| 8 | 8 | `pubkey_off` | payload-relative offset, multiple of 8, `>= blob_base` |
| 16 | 8 | `pubkey_size` | bytes `> 0` |
| 24 | 8 | `valid_from_unix` | 0 unspecified |
| 32 | 8 | `valid_until_unix` | 0 no expiry, else > valid_from |
| 40 | 8 | `reserved0` | 0 |
| 48 | 8 | `reserved1` | 0 |
| 56 | 8 | `reserved2` | 0 |

`QSigRec` (64 bytes), sorted ascending `sig_id`, dense `0..sig_count-1`:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `sig_id` | record index |
| 4 | 2 | `algorithm` | MUST equal referenced key algorithm |
| 6 | 2 | `flags` | bit0 required, bits1..15 zero |
| 8 | 4 | `key_id` | valid key ID |
| 12 | 4 | `reserved0` | 0 |
| 16 | 8 | `sig_off` | payload-relative, multiple of 8, `>= blob_base` |
| 24 | 8 | `sig_size` | bytes `> 0` |
| 32 | 8 | `created_unix` | informational |
| 40 | 8 | `reserved1` | 0 |
| 48 | 8 | `reserved2` | 0 |
| 56 | 8 | `reserved3` | 0 |

Key encodings and signature sizes are exactly qbin-v3 section 21.2:
ed25519 32-byte public key / 64-byte signature; ecdsa_p256_sha256 65-byte SEC1
uncompressed point / DER signature <= 72 bytes; rsa_pss_sha256 DER
SubjectPublicKeyInfo (modulus >= 2048 bits) / RSA-PSS-SHA256 signature with
salt length 32 equal to modulus byte length. Custom algorithm 4 is unsupported
unless the reader implements it; a required custom signature fails
`unsupported_feature`.

Package digest over which signatures are made:

```text
SHA-256( ASCII("QTRAIN1-SIG-V1\0")
       || u16 primary_kind || u16 version_major || u16 version_minor
       || for each entry in ascending (kind,payload_id) with kind != 7:
            u16 kind || u32 payload_version || u32 payload_id
            || u64 payload_size || payload bytes )
```

Signatures sign the 32-byte `signed_digest` value itself (not its preimage).
`QSIGHeader.signed_digest` MUST equal the computed value. If
`REQUIRE_TRUSTED` is set, every required signature key MUST have `trusted` set
and be present in the verifier's external trust store. An implementation
without a crypto backend MUST reject opening a `SIGNED` package for execution
(metadata-only inspection may report `signature=unverified` without exposing
model semantics). CRC32C/CRC32 are integrity checks only and MUST NOT be
described as authenticity.

---

## 3. QADP adapter packages (payload kind 1)

### 3.1 Body layout

The QADP payload begins with a 128-byte header. All QADP-internal offsets are
relative to the first byte of this payload.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QADP"` |
| 4 | 2 | `version` | 1 |
| 6 | 2 | `flags` | bit0 LORA, bit1 VECTORS, bit2 RETRIEVAL_SPARSE, bit3 FEWSHOT, bit4 DISTILLED, bit5 STACKED, bit6 HAS_PROVENANCE, bits7..15 zero |
| 8 | 32 | `base_fingerprint` | section 1 digest |
| 40 | 8 | `strpool_off` | MUST be 128 |
| 48 | 8 | `strpool_size` | bytes of string pool |
| 56 | 4 | `entry_count` | 1..65536 |
| 60 | 4 | `reserved0` | 0 |
| 64 | 8 | `entry_off` | multiple of 8, `>= 128 + strpool_size` |
| 72 | 4 | `entry_size` | MUST be 128 |
| 76 | 4 | `tensor_count` | number of tensor descriptors, `0..2^20` |
| 80 | 8 | `tensor_off` | `align8(entry_off + entry_count*128)` |
| 88 | 4 | `aux_count` | number of aux records, `0..2^20` |
| 92 | 4 | `aux_size` | MUST be 48 |
| 96 | 8 | `aux_off` | `align8(tensor_off + tensor_count*80)` |
| 104 | 8 | `blob_off` | `align64(aux_off + aux_count*48)` |
| 112 | 8 | `blob_size` | bytes in payload blob region, 64-byte aligned end |
| 120 | 4 | `blob_crc32c` | CRC32C over `blob_size` bytes at `blob_off` |
| 124 | 4 | `reserved1` | 0 |

The header is 128 bytes. `blob_off` MUST be 64-aligned, and the payload ends at
`blob_off + blob_size` (no trailing bytes beyond zero padding to 64).
Every tensor/aux region MUST lie inside `[blob_off, blob_off + blob_size)`,
be 64-byte aligned relative to QADP payload start, non-overlapping, and have
its own recorded CRC32C. Blob gaps are zero.

Header flags MUST agree with contents: bit0 set iff any entry has LoRA A/B
tensors; bit1 set iff any entry has bias/norm vector tensors; bit2 iff any
retrieval-sparse aux exists; bit3 iff any entry `method_id == 3`; bit4 iff
any `method_id == 4`; bit5 iff a stack manifest aux exists; bit6 iff a
provenance aux exists. Inconsistent flags fail `bad_adapter`.

### 3.2 String pool (`TStrPool`)

Used by QADP and QFWP. It starts at `strpool_off`.

Header (24 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QSP1"` |
| 4 | 2 | `version` | 1 |
| 6 | 2 | `flags` | 0 |
| 8 | 4 | `count` | number of strings, `1..2^20-1` |
| 12 | 4 | `reserved0` | 0 |
| 16 | 8 | `data_size` | total string data bytes |

Then `count` entries of 16 bytes:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `offset` | offset from start of string data, no overflow |
| 8 | 4 | `length` | bytes, `> 0` |
| 12 | 4 | `crc32c` | CRC32C over that string's bytes |

String data begins at `align8(24 + 16*count)` relative to the pool start and
has length `data_size`. Entries are sorted strictly ascending by raw unsigned
byte order, unique, with ID `index + 1`; string ID `0` is always the empty
string. Concatenated data is in ID order with no terminators; padding zero.
Bytes may be arbitrary (token terms are bytes), but text fields intended for
display SHOULD be UTF-8. A string ID outside `0..count` fails
`bad_string_id`.

### 3.3 Entry records (`QADPEntryRec`, 128 bytes)

Sorted ascending `entry_id` dense starting at 0.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `entry_id` | record index |
| 4 | 4 | `method_id` | 1 `ADAPTER_LORA`, 2 `RETRIEVAL_SPARSE`, 3 `ADAPTER_FEWSHOT`, 4 `DISTILLED_ADAPTER` |
| 8 | 4 | `flags` | bit0 active, bit1 frozen, bit2 mergeable, bit3 has_bias, bit4 has_norm, bit5 sparse_retrieval, bit6 fewshot, bit7 distilled, bits8..31 zero |
| 12 | 2 | `rank` | 1..32 for LoRA entries; 0 for non-parameter retrieval entry |
| 14 | 2 | `reserved0` | 0 |
| 16 | 4 | `alpha` | f32 finite `> 0`, `<= 4*rank`; default `rank` |
| 20 | 4 | `dropout` | f32 finite in `[0,1)` |
| 24 | 4 | `name_str` | nonzero string ID; unique per entry |
| 28 | 4 | `first_tensor` | index into descriptor table; `first_tensor + tensor_count <= tensor_count` |
| 32 | 4 | `tensor_count` | 1..1024 for parameter entries, 0 allowed for retrieval-sparse entry |
| 36 | 4 | `first_aux` | index into aux table |
| 40 | 4 | `aux_count` | contiguous aux records for this entry |
| 44 | 4 | `reserved1` | 0 |
| 48 | 8 | `seed` | training/session seed u64 |
| 56 | 4 | `step_count` | optimizer steps completed |
| 60 | 4 | `token_count` | valid tokens/examples processed (examples for few-shot) |
| 64 | 32 | `support_digest` | SHA-256 of support examples (kinds 3/4) or all-zero |
| 96 | 4 | `provenance_str` | optional string ID or 0 |
| 100 | 4 | `reserved2` | 0 |
| 104 | 8 | `data_offset` | optional entry-private blob offset or 0 |
| 112 | 8 | `data_size` | bytes, 0 if absent |
| 120 | 4 | `data_crc32c` | CRC32C over private blob (0 if size 0) |
| 124 | 4 | `reserved3` | 0 |

Entry flags MUST agree with `method_id` and descriptors: entries with
`method_id == 1||3||4` have rank 1..32 and at least one A/B tensor pair;
entries with `method_id == 2` have rank 0, zero tensor_count or retrieval
tensor descriptors, and an aux kind 1 record. `alpha`/`dropout` zero is
invalid for parameter entries (writers SHOULD write defaults explicitly).
Entries are additive deltas; same `(target_node, tensor role, rank)` inside
one entry is invalid; across entries they stack per section 3.6.

Method IDs map to the normative method names as follows: 1 is
`ADAPTER_LORA` (or the adapter parameterization of a wrapped method), 3 is
`FEWSHOT_GRAD` persisted shape, 4 is `DISTILL_TINY` adapter/student delta
shape. `SECOND_ORDER_HF` does not add a method_id; it is recorded in
provenance/evaluation as an optimizer modifier of 1/3/4.

### 3.4 Tensor descriptors (`QADPTensorDesc`, 80 bytes)

Shared verbatim by QADP and QFWP. Sorted ascending `desc_id` dense; no
duplicate `(target_tensor_id, role)` within the same entry.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `desc_id` | descriptor index |
| 4 | 4 | `target_tensor_id` | base tensor ID in TensorDirectory; must exist |
| 8 | 4 | `target_node_str` | graph node name string ID; 0 only when unused by method |
| 12 | 1 | `role` | 0 A, 1 B, 2 bias, 3 norm_weight, 4 norm_bias, 5 retrieval_table, 6 student_delta |
| 13 | 1 | `dtype` | 1 f32, 2 f16 only in v1 |
| 14 | 1 | `rank` | 1..4 |
| 15 | 1 | `reserved0` | 0 |
| 16 | 32 | `dims[4]` | u64 dimensions; `dims[i] > 0` for `i < rank`, rest 0 |
| 48 | 8 | `data_offset` | payload-relative, multiple of 64, inside blob |
| 56 | 8 | `data_size` | packed byte size = product(dims) * (4 for f32, 2 for f16) |
| 64 | 4 | `data_crc32c` | CRC32C over `data_size` bytes |
| 68 | 4 | `reserved1` | 0 |
| 72 | 4 | `reserved2` | 0 |
| 76 | 4 | `reserved3` | 0 |

Validation for a LoRA target node: resolve the base node named by
`target_node_str` (or the tensor referenced by target_tensor_id when string is
0); it MUST be a `LINEAR` graph node whose frozen weight is shape `[out,in]`
(row-major). Role A shape MUST be `[rank, in]`, role B shape `[out, rank]`;
optional bias role 2 is `[out]`; norm roles 3/4 are 1-D vectors matching the
named norm node width. Every f32/f16 element MUST be finite when loaded and
after cast to f32; f16 NaN/Inf fails `bad_adapter`. No weight quantization is
performed by QADP v1. Descriptor bytes are stored row-major little-endian.
Target tensor bytes are never referenced by QADP as writable.

### 3.5 Aux records (`QADPAuxRec`, 48 bytes) and bodies

Aux records are sorted ascending `(entry_id, kind, data_offset)`, unique per
`(entry_id, kind)`, and each references a 64-byte-aligned blob region:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `entry_id` | valid entry ID |
| 4 | 2 | `kind` | 1 retrieval_sparse, 2 fewshot_support, 3 distill_meta, 4 stack_manifest, 5 provenance_digest, 6 optimization_meta |
| 6 | 2 | `flags` | bit0 required, bits1..15 zero |
| 8 | 8 | `data_offset` | payload-relative, multiple of 64, in blob |
| 16 | 8 | `data_size` | bytes `>= 8` (exact per kind below) |
| 24 | 4 | `data_crc32c` | CRC32C over the aux blob |
| 28 | 4 | `count` | record count for this aux body (0 if N/A) |
| 32 | 4 | `reserved0` | 0 |
| 36 | 4 | `reserved1` | 0 |
| 40 | 8 | `reserved2` | 0 |

Aux kind 1 `retrieval_sparse` blob:

```text
QRSPHeader (64 bytes)
TermBoostRec[term_count] (16 bytes each)
```

`QRSPHeader`: 0 magic `"QRSP"` (4), 4 version u16=1, 6 flags u16=0,
8 `index_fingerprint[32]` = SHA-256 over base index binding semantica
(qbin v3 sections 64-71 + tokenizer 16-20 normalized as section 1), 40 `k1`
f32 in `[0.2,4.0]`, 44 `b` f32 in `[0,1]`, 48 `max_boost` f32 finite in
`(0,8]`, 52 `term_count` u32 `<= 4096`, 56 `reserved0` u64=0.

`TermBoostRec`: 0 `term_str` u32 (nonzero string ID holding raw term bytes),
4 `boost` f32 finite `abs(boost) <= max_boost`, 8 `reserved0` u32=0,
12 `reserved1` u32=0. Records sorted strictly ascending by term bytes
(equivalently ascending raw string order); no duplicate term; term string
must resolve. The aux `count` MUST equal `term_count`. Runtime semantics:
before ranking, add `boost * idf(term)` to each candidate document score when
the query contains that term, exactly as `training-methods.md` section 4.2;
runtime without capability `retrieval_boost` rejects binding.

Aux kind 2 `fewshot_support` blob: 16-byte header magic `"QFSH"` (4),
version u16=1, flags u16=0, digest_count u32; followed by `digest_count`
32-byte SHA-256 digests sorted ascending. `count == digest_count`, nonzero,
`<= 256`; entry.support_digest MUST equal SHA-256 of the concatenated sorted
digest bytes with ASCII prefix `"QFSH-V1\0"`. Raw example text is never stored
in this aux; optional provenance payload may hold digests only by default.

Aux kind 3 `distill_meta` blob (96 bytes): 0 magic `"QDST"` (4), 4 version
u16=1, 6 flags u16 (bit0 teacher_is_base, bit1 template_student,
bit2 topk_mode), 8 `teacher_fingerprint[32]`, 40 `tau` f32 `>0`, 44
`lambda_ce` f32 `>=0`, 48 `lambda_kd` f32 `>0`, 52 `kd_mode` u32 (0 full,
1 topk), 56 `topk_k` u32 (8..512 when topk, else 0), 60 `reserved0` u32,
64 `student_fingerprint[32]` (template fingerprint or all-zero), 96 end.
Require teacher fingerprint equals base fingerprint when bit0 set; template
student requires bit1 and nonzero student fingerprint.

Aux kind 4 `stack_manifest` blob (QAST): 16-byte header magic `"QAST"` (4),
version u16=1, flags u16 (bit0 explicit order; must be 1), count u32; then
`count` records of 16 bytes: 0 `entry_id` u32, 4 `order` u32, 8 `weight` f32
finite in `(0,4]`, 12 `flags` u32 (bit0 enabled, bit1 freeze_after_merge,
bits2..31 zero). Requirements: `count == entry_count`; every entry appears
exactly once; `order` is dense `0..count-1`; `entry_id` valid; weight defaults
1.0; any weight other than 1.0 is kept in the manifest and reported.

Aux kind 5 `provenance_digest` blob (40 bytes): magic `"QPRV"` (4), version
u16=1, flags u16=0, `digest[32]` = SHA-256 of the canonical provenance payload
(kind 5) or all-zero if none. `count` 0.

Aux kind 6 `optimization_meta` blob (48 bytes): magic `"QOPT"` (4), version
u16=1, flags u16 (bit0 second_order_hf, bit1 central_fd_hvp, bit2 fallback
used, others 0), 8 `hvp_count` u32, 12 `cg_iters` u32, 16 `line_evals` u32,
20 `fallback_steps` u32, 24 `max_step_norm` f32, 28 `damping` f32, 32
`damping_retries` u32, 36 `reserved0` u32, 40 `reserved1` u64. This is
diagnostic provenance only; it never changes parameter semantics.

### 3.6 Stacking, ordering and merge rules (QAST)

- If no aux kind 4 is present, entries apply in ascending `entry_id` order
  with weight 1.0. If present, the QAST `order` defines application order and
  MUST cover all entries.
- For a given target tensor node and role, all enabled entries contribute
  additive deltas. LoRA contribution for entry `i` is
  `w_i * (alpha_i / rank_i) * B_i A_i` mapped onto the frozen `W`.
  Bias/norm contributions are `w_i * vector_i` added elementwise.
- Within one entry target, A and B pair exactly once; a B without an A (or
  vice versa) is invalid except vector roles 2-4.
- Evaluation order affects only floating-point accumulation/rounding and
  quantization at commit, recorded in manifest (`stack_order`). With identical
  build/toolchain deterministic bytes follow canonical order.
- **Merge/consolidation** (explicit operation, not implicit at load): for
  each target/role in canonical target-node order, concatenate rank blocks
  after scaling each source B (or vector) by `w_i * (alpha_i/rank_i)`, and
  construct a new entry with `alpha_new = rank_total` (so scale is 1). If the
  combined rank exceeds 32, or trainable parameter/state caps exceed the job
  budget, fail `PARAM_LIMIT`/`MERGE_RANK_LIMIT`; no SVD/truncation is silently
  invented. Merged package recomputes support/provenance digests and CRCs.
- Stacking two adapters on the same target requires explicit QAST or separate
  registry activation; concurrent optimizer updates to the same target in one
  job are forbidden (`training-methods.md` section 9.3).
- `RETRIEVAL_SPARSE` entries do not contribute weight deltas; their QRSP aux
  is applied by retrieval runtime in entry order; at most one sparse
  retrieval entry per QADP package in v1 (additional ones fail
  `DUPLICATE_RETRIEVAL_CALIBRATION`).

### 3.7 QADP failure and validation summary

`bad_adapter` covers magic/version, header/table bounds, sparse flags, rank
range, nonfinite parameters, shape/dtype mismatch, missing target node/tensor,
duplicate descriptors/aux, blob overlap/alignment/CRC, string ID errors and
stack/manifest inconsistency. Base fingerprint mismatch is `BASE_MISMATCH`.
Retrieval index fingerprint mismatch is `INDEX_FINGERPRINT_MISMATCH`.
Unsupported extra method semantics are `UNSUPPORTED_CAPABILITY` at bind.

---

## 4. QFWP fast-weight snapshots (payload kind 2)

### 4.1 Header (160 bytes)

QFWP-internal offsets are relative to the payload start.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QFWP"` |
| 4 | 2 | `version` | 1 |
| 6 | 2 | `flags` | bit0 EPHEMERAL, bit1 DETERMINISTIC, bit2 RESUMABLE, bit3 HAS_PROVENANCE, bits4..15 zero |
| 8 | 32 | `base_fingerprint` | section 1 digest |
| 40 | 4 | `session_str` | nonzero string ID naming session scope |
| 44 | 4 | `entry_count` | 1..65536 |
| 48 | 4 | `tensor_count` | number of descriptors |
| 52 | 4 | `reserved0` | 0 |
| 56 | 8 | `strpool_off` | MUST be 160 |
| 64 | 8 | `strpool_size` | bytes |
| 72 | 8 | `entry_off` | `align8(160 + strpool_size)` |
| 80 | 4 | `entry_size` | MUST be 64 |
| 84 | 4 | `reserved1` | 0 |
| 88 | 8 | `tensor_off` | `align8(entry_off + entry_count*64)` |
| 96 | 8 | `blob_off` | `align64(tensor_off + tensor_count*80)` |
| 104 | 8 | `blob_size` | bytes |
| 112 | 4 | `blob_crc32c` | CRC32C over blob |
| 116 | 4 | `state_norm_cap` | f32 finite in `[0.1,32]` |
| 120 | 4 | `lr_ttt` | f32 finite in `[1e-4,0.1]` |
| 124 | 4 | `decay` | f32 finite in `[0.9,0.999]` |
| 128 | 8 | `session_seed` | u64 |
| 136 | 8 | `update_total` | sum of entry update counts |
| 144 | 8 | `created_unix` | 0 when deterministic |
| 152 | 4 | `header_crc32c` | CRC32C over bytes 0..159 with this field zeroed |
| 156 | 4 | `reserved2` | 0 |

String pool `TStrPool` starts at 160. Tensor descriptors are `QADPTensorDesc`
(80 bytes) with roles 0 A and 1 B only; pairs are consecutive and referenced
by an entry's `first_tensor`, `tensor_count == 2`. Role A is `[rank,in]`,
role B `[out,rank]` for the named LINEAR target; dtype f32 or f16 as section
3.4. Flags agree with contents; bit0 EPHEMERAL SHOULD be set for snapshots
that are not intended for resume; bit2 may be set only when snapshot was
captured at a safe segment boundary and carries update counters.

### 4.2 Entry records (`QFWPEntryRec`, 64 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `entry_id` | dense index |
| 4 | 4 | `target_tensor_id` | base LINEAR weight tensor ID |
| 8 | 4 | `target_node_str` | target node name string ID |
| 12 | 2 | `rank` | 1..32 |
| 14 | 2 | `flags` | bit0 active, bit1 clamped, bit2 reset_pending, bit3 snapshot_verified, bits4..15 zero |
| 16 | 4 | `alpha` | f32 finite `>0`, `<= 4*rank` |
| 20 | 4 | `first_tensor` | descriptor index of A; B is next |
| 24 | 4 | `tensor_count` | MUST be 2 |
| 28 | 4 | `update_count` | updates applied in session, `>0` |
| 32 | 4 | `norm_a` | f32 finite `>=0`, Frobenius norm at snapshot |
| 36 | 4 | `norm_b` | f32 finite `>=0` |
| 40 | 4 | `reserved0` | 0 |
| 44 | 4 | `reserved1` | 0 |
| 48 | 8 | `reserved2` | 0 |
| 56 | 8 | `reserved3` | 0 |

Adjacent entries MUST be different targets (`(target_tensor_id, target_node)`
unique) in one snapshot. `norm_a`/`norm_b` MUST agree with the decoded
matrices within `1e-3` relative tolerance; a mismatch fails `bad_fast_weight`.
`update_total` MUST equal the sum of entry `update_count` values when no
skipped entries; if fewer entries than live state because of an explicit
filter, `RESUMABLE` MUST be clear and provenance records the omitted targets.

### 4.3 Snapshot semantics and limits

- A QFWP package is **session state**, not an active model artifact. Loading
  it never changes base or active-registry pointers. `session_str` plus base
  fingerprint is the session key; a session with a different user/session ID
  MUST reset or start fresh (`training-methods.md` section 2.6).
- State bytes cap default 8 MiB for active session; QFWP payload itself MUST
  be `<= 8 MiB + 64 KiB` metadata under default budget, and parameter count is
  subject to the session state cap. Larger fails `STATE_LIMIT`.
- Validation checks base fingerprint, node/linear shape, ranks, finite values,
  norm caps (norm <= `state_norm_cap`; at snapshot a clamped state may set
  bit1), and that no raw stream tokens or gradients are present. A `RESUMABLE`
  snapshot also requires `update_count > 0`, exact update_total consistency,
  and no `reset_pending` flag.
- Deterministic snapshot bytes for a given base, session seed, target schema
  and update sequence; snapshot timing/informational timestamp excluded when
  `DETERMINISTIC` set.

### 4.4 Activation and freeze conversion

1. Runtime may bind a QFWP only as session overlay on top of base + active
   persistent adapters; it is disabled on session end/reset and is not visible
   to other sessions.
2. To persist its effect, run a separate `FREEZE_FAST_WEIGHT` conversion job:
   create a new QADP primary package with one entry per snapshot target,
   `method_id=1`, `alpha_new=rank`, `A_new=A_t`, `B_new=(alpha_old/rank) *
   B_t` (preserving `scale*B_t*A_t`), copy target metadata/support digests,
   add optimization/provenance metadata, and set provenance marking source
   QFWP digest. Rank must be `<=32`; otherwise fail `MERGE_RANK_LIMIT`.
3. The converted QADP is NOT automatically active. It must pass validation,
   guard evaluation and registry commit as a normal adapter artifact. A raw
   QFWP file MUST NOT be accepted by the adapter loader as a model adapter.

---

## 5. QKND knowledge deltas (payload kind 3)

### 5.1 Header (96 bytes)

All QKND offsets are relative to the first byte of the QKND payload.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QKND"` |
| 4 | 2 | `version` | 1 |
| 6 | 2 | `flags` | bit0 OVERLAY, bit1 COMPLETE_INDEX, bit2 HAS_PATTERNS, bit3 HAS_REASONING, bit4 HAS_PROVENANCE, bits5..15 zero |
| 8 | 32 | `base_fingerprint` | section 1 digest; all-zero only for standalone complete index not bound to a base |
| 40 | 4 | `section_count` | 2..24 |
| 44 | 4 | `reserved0` | 0 |
| 48 | 8 | `table_off` | MUST be 96 |
| 56 | 4 | `table_entry_size` | MUST be 64 |
| 60 | 4 | `table_crc32c` | CRC32C over `section_count*64` table bytes |
| 64 | 8 | `blob_off` | `align64(96 + section_count*64)` |
| 72 | 8 | `blob_size` | bytes from blob_off to payload end |
| 80 | 4 | `blob_crc32c` | CRC32C over blob_size bytes |
| 84 | 4 | `reserved1` | 0 |
| 88 | 8 | `created_unix` | 0 when deterministic |

Exactly one of OVERLAY/COMPLETE_INDEX is set. OVERLAY requires nonzero base
fingerprint and applies over the base's index/pattern/reasoning state without
modifying it. COMPLETE_INDEX is a standalone replacement index (requires
zero base fingerprint and tokenizer binding semantics); it is outside the
base overlay path but uses the same section table.

### 5.2 Section table entry (64 bytes)

Entries sorted ascending `id`, unique, and payload offsets non-overlapping,
64-byte aligned relative to QKND payload start, `>= blob_off`:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `id` | allowed qbin v3 section ID (below) |
| 4 | 2 | `kind` | qbin v3 section kind for that ID (1..14) |
| 6 | 2 | `flags` | bit0 REQUIRED, bit1 BLOB, bits2..15 zero |
| 8 | 8 | `payload_offset` | QKND-relative, multiple of 64 |
| 16 | 8 | `payload_size` | bytes `> 0` unless empty BLOB |
| 24 | 4 | `crc32c` | CRC32C over payload bytes |
| 28 | 4 | `crc32` | CRC32 over payload bytes |
| 32 | 4 | `record_count` | must equal qbin record count for that ID (0 for BLOB) |
| 36 | 4 | `payload_version` | MUST be 1 |
| 40 | 24 | `reserved` | 0 |

Allowed IDs and bodies retain their qbin v3/v2 layouts byte-for-byte:
index config 64, docs 65, doc content 66, terms 67, postings 68, skip lists 69,
doc-id map 70, IndexBinding 71; pattern table 80, aliases 82, pins 83, cues 84;
reasoning symbols 96, symbol edge offsets 97, symbol edges 98, rules 99, rule
conditions 100, evidence links 101, type schema 102, intent seeds 103. The
payload of each is validated exactly as the corresponding qbin v3 section
payload with the same `payload_version=1` and record rules; local offsets in
those payloads are relative to their own payload start as defined by qbin-v2/v3.

Required ID sets:

- Index delta: `64, 65, 66, 67, 68, 70` REQUIRED; `69` SHOULD be present when
  skipped postings are emitted; `71` REQUIRED when the base has tokenizer
  sections 16-19 or the delta includes tokenizer-bound content.
- Any pattern section 82/83/84 requires 80; 80 alone may be empty count 0.
- Any reasoning section requires 96 and 98, plus 97 when symbols exist;
  99 and 100 must be present together; 101 requires 96/98.
- Sections outside the allowed set fail `bad_delta`.

Flags bit0/1 in the directory entry mirror qbin `REQUIRED`/`BLOB` based on the
ID class (non-BLOB tables REQUIRED, BLOB sections 66/68 maybe BLOB). All BLOB
region CRC fields embedded in records (doc content CRC, postings etc.) are
validated against the section payload.

### 5.3 Overlay semantics on a base

At bind time, with `base_fp` equal and a readable base index (or no base index
when creating one):

1. **Documents.** Local doc IDs `0..D_delta-1` map to global IDs
   `D_base + local` without changing base doc IDs. The delta doc map (section
   70) external IDs are checked against base doc map: if an external ID
   already exists in base with identical normalized content bytes, the delta
   doc is deduplicated (not added) and local references to it map to the
   existing base ID; if content differs, fail `KNOWLEDGE_CONFLICT`. If base
   has no index, global IDs equal local IDs.
2. **Terms/postings.** Merge by tokenizer term bytes (or term IDs as defined
   by qbin-v3 section 15, validated under the same tokenizer). Posting doc IDs
   are shifted by `D_base` (or remapped by dedup); block and skip offsets are
   rebuilt in memory/derived artifacts, never copied as absolute offsets.
   Existing term document frequency and average doc length are recomputed from
   the merged document set. The overlay is a read-only view; base bytes are
   unchanged.
3. **Tokenizer/index binding.** QKND section 71 and section 64 tokenizer CRC
   MUST agree with base tokenizer sections 16-20 and base IndexBinding. Any
   mismatch fails `TOKENIZER_MISMATCH` or `INDEX_FINGERPRINT_MISMATCH`.
4. **Patterns.** Pattern tables/aliases/pins/cues are appended to base tables
   in canonical key order; duplicate identical records are deduplicated,
   conflicting definitions with the same lookup key fail
   `KNOWLEDGE_CONFLICT` unless the base schema explicitly permits multiple
   weighted entries. All offsets are recomputed for the merged view.
5. **Reasoning.** Delta symbol IDs become `S_base + local_id`, with the
   reserved unknown symbol 0 unchanged; local references in edges, rules,
   rule conditions and evidence links are shifted accordingly. If base
   symbols exist, an exact duplicate symbol (same key/name/kind/dedup fields)
   is mapped to the existing base symbol and delta references remap to it;
   otherwise append in canonical ID order. Edge sets are unioned by
   `(src,dst,rel)` with duplicate triples merged only when weight agrees,
   else fail `KNOWLEDGE_CONFLICT`. Rules dedup by semantic match of
   conditions (after remap)/conclusion/relation and keep the maximum weight
   flag in report; conflicting cond/premise layout is rejected. Evidence
   links shift chunk/doc and symbol IDs; conflicts on `(chunk,premise,support)`
   with differing strength are reported and the lower strength retained
   unless policy says reject; the report MUST list any dropped/adjusted links.
6. **Provenance.** If provenance payload kind 5 is present, its canonical bytes
   are validated and its digest recorded; raw corpus text is not stored by
   default beyond the documents the index requires.

Overlay merge MUST be deterministic for a fixed base+QKND pair. A runtime
lacking `knowledge_overlay` capability MUST report the artifact unsupported
and MUST NOT claim answer improvement; it may expose docs through an explicit
derived-bank export instead.

### 5.4 Derived qbin v3 bank export

A separate explicit export writes a new qbin v3 file atomically from base +
validated QKND: read base read-only, merge index sections 64-71 and optional
pattern/reasoning sections 80-84/96-103 using qbin-v3 canonical ordering, keep
all unrelated base sections unchanged, recompute section directory/CRCs and
footer, validate whole file, then rename atomically. The base file is never
modified. If the base is v2.0, export either writes a v2-compatible merged
bank under v2 rules or upgrades via the normative v2→v3 migration; it MUST
NOT emit a partially upgraded file. Export output has its own BaseFingerprint
(section 1). QKND remains the portable delta; export is for runtimes that
require a single qbin file.

---

## 6. QJOB, provenance and evaluation payloads

### 6.1 QJOB job state header (224 bytes)

QJOB is the primary kind 4 payload for resumable instant jobs. It is never an
active model artifact.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QJOB"` |
| 4 | 2 | `version` | 1 |
| 6 | 2 | `flags` | bit0 TIMED_RESUME, bit1 DETERMINISTIC_INPUTS, bit2 HAS_PARTIAL_ADAPTER, bit3 HAS_FAST_WEIGHT, bit4 HAS_CURSOR, bit5 RESUMABLE, bits6..15 zero |
| 8 | 32 | `base_fingerprint` | section 1 digest |
| 40 | 32 | `job_digest` | SHA-256 of UTF-8 job_id bytes |
| 72 | 32 | `config_digest` | SHA-256 of canonical job config (section 6.3 rules) |
| 104 | 2 | `stage` | 0 plan, 1 bind, 2 read, 3 adapt, 4 eval, 5 commit |
| 106 | 2 | `stop_reason` | 0 none, 1 budget_exceeded, 2 canceled, 3 quality_gate_failed, 4 complete, 5 validation_failed, 6 degraded_ok |
| 108 | 4 | `completed_steps` | optimizer steps completed |
| 112 | 8 | `tokens_seen` | valid tokens/pseudo examples consumed |
| 120 | 8 | `budget_elapsed_ns` | consumed non-paused budget |
| 128 | 8 | `source_bytes_read` | bytes read from corpus/stream |
| 136 | 32 | `source_cursor_digest` | SHA-256 of canonical cursor state or zero |
| 168 | 4 | `partial_adapter_id` | payload_id of kind 1 partial adapter in this package, or `UINT32_MAX` |
| 172 | 4 | `fastweight_id` | payload_id of kind 2 snapshot in this package, or `UINT32_MAX` |
| 176 | 8 | `section_table_off` | MUST be 224 |
| 184 | 4 | `section_count` | 0..16 embedded qbin section payloads |
| 188 | 4 | `reserved0` | 0 |
| 192 | 8 | `cursor_offset` | QJOB-relative, 8-aligned, 0 absent |
| 200 | 8 | `cursor_size` | bytes, 0 absent |
| 208 | 8 | `reserved1` | 0 |
| 216 | 8 | `reserved2` | 0 |

Header flags agree with presence: bit2 iff partial_adapter_id != UINT32_MAX
and that kind1 payload exists; bit3 iff fastweight_id != UINT32_MAX and that
kind2 payload exists; bit4 iff cursor_size > 0. `source_cursor_digest` is zero
when no cursor bytes; otherwise SHA-256 over `cursor_size` cursor bytes.
QJOB table entries (64 bytes each, same layout as section 5.2) may reference
embedded qbin-v3 section payloads with IDs 120 (TrainState), 121 (checkpoint
directory), 122 (checkpoint data), 123 (optimizer state), 124 (delta
directory), 125 (delta data), 126 (rollback), 127 (history), each at most once.
They are validated under qbin-v3 section 16 rules as if their payloads formed
a v3 file (cross-payload offsets for 122/125 resolve inside those embedded
payloads). If section 120 is present, its step/tokens/optimizer/delta
counts/CRCs MUST agree with QJOB header and embedded section graphs; reader
validates both. Embedding these sections is optional: a QJOB can carry only
its header plus partial adapter/fast-weight and cursor blob for a minimal
resume when full optimizer state is not retained; `RESUMABLE` MUST then be
clear unless the wrapped method needs no optimizer state (e.g. pure TTT
segment boundary).

Resume rules: require equal base fingerprint, `config_digest`, schema/version
and compatible toolchain; `TIMED_RESUME` MUST be set when resume occurs under
a wall-clock budget whose remaining time may change the step horizon. A timed
resume is not byte-identical to an uninterrupted run; deterministic fixed
horizon resumes restore RNG/optimizer/cursor exactly and are not marked timed.
`budget_elapsed_ns` is charged against the same job budget, never reset on
resume. Stale/invalid partial artifacts are never activated.

### 6.2 QFWP/QADP partial payloads in QJOB

The kind 1 payload referenced by `partial_adapter_id` is a normal QADP package
payload (section 3) possibly containing zero-initialized B/vectors and partial
A; validation still enforces shapes/finiteness/base fingerprint but allows
`step_count` equal completed_steps and entries marked frozen/inactive. It is
not loadable as an active artifact without a completed commit. Kind 2 is a
normal QFWP snapshot at a segment boundary. Package `primary_kind` is 4 and
the package may contain only the referenced kind 1/2 payload ids once each.

### 6.3 Canonical metadata (payloads 5 and 6)

Kinds 5 (`PROVENANCE`) and 6 (`EVALUATION`) are UTF-8 canonical JSON v1
documents describing job provenance/budget/evaluation. They are informational
for model execution but required for honest reporting; readers validate and
record their SHA-256.

Canonical JSON v1 rules: encoding UTF-8 without BOM; top-level object; object
keys sorted ascending by UTF-8 bytes, unique, no whitespace outside strings;
arrays preserve semantic order (canonical sorted where schemas say sorted);
strings use shortest valid JSON escapes (only `"`, `\`, and control chars
`U+0000..U+001F`; non-ASCII emitted directly as UTF-8); booleans/null literal;
integers only in JSON number syntax within `±(2^53-1)`; any non-integer or
non-integer-valued number (including all f32/f64 values) MUST be encoded as a
string matching `"~" + 16 lowercase hex digits` of its IEEE 754 binary64 bit
pattern (f32 converted exactly then encoded). Implementations must not depend
on locale, map iteration order, or shortest-float printing. Schema names:
`qwan.train.provenance.v1` and `qwan.train.evaluation.v1`; required fields are
those used by `training-methods.md` section 10.4 and `training-onepass.md`
section 8, with timing fields encoded by the canonical numeric-string rule
and clearly marked measured or estimated. A kind 6 payload that is pure
diagnostic may be omitted from deterministic identity; it is never allowed to
replace required CLI report fields.

### 6.4 Provenance content

A kind 5 provenance document MUST include: job_id, base fingerprint, selected
method and rejected alternatives, seed, deterministic flag, budget seconds and
limits, data source canonical identifiers/digests and byte counts, toolchain
description, artifact digests, and hypotheses status array (`H1..H8` each with
`unverified` unless cited measurement). It MUST NOT include private keys,
network endpoints, or raw example text unless an explicit `store_provenance`
flag was set. Absence of provenance fails `HAS_META` consistency only when
required by policy; normal packages may omit it and rely on registry metadata.

---

## 7. Registry, lifecycle, rollback and integrity

### 7.1 Artifact identity and validation

- `artifact_digest = SHA-256` of the exact QTRAIN1 file bytes. The digest is
  content-addressed identity; packages storing different semantic payloads
  have different digests.
- On import/activation the registry MUST run full structural validation of the
  QTRAIN1 container, the primary payload, base fingerprint binding, optional
  signatures (if `SIGNED`), and compatibility with requested runtime
  capabilities. Unknown required payloads or unsupported capabilities fail
  without changing the active pointer.
- CRC32C/CRC32 detect accidental corruption only; they are never a
  cryptographic authenticity claim. Trust comes from external registry policy
  and verified signatures (section 2.6).
- Artifact bytes are immutable once stored; updates create a new digest and
  new file. In-place edits are forbidden.

### 7.2 Transaction and active pointers

A job writes artifacts and registry updates through a transaction:

1. Create a temporary directory/file on the same filesystem as the store.
2. Write the full QTRAIN1 package (and optional sidecars), fsync best effort,
   re-read/validate, compute artifact digest.
3. Atomically rename the package into the content-addressed store path (if the
   digest already exists, verify bytes match and discard temp; if bytes
   differ, fail `INTEGRITY_CONFLICT`).
4. Update registry metadata/active pointer via atomic temp+rename; previous
   pointer remains recorded as rollback generation.
5. fsync registry directory best effort.

Readers open a snapshot of the active pointer; a commit is visible only after
the pointer rename. Failed, cancelled, over-budget or gate-failed jobs MUST
leave the previous active pointer and files unchanged and remove temp files.
An artifact may be validated and stored as inactive (candidate) only when the
manifest explicitly marks `active=false`; activation is a separate pointer
update after gates pass.

### 7.3 Scopes, rollback and garbage collection

- Active pointer scope is at least `(base_fingerprint, purpose/scope_id,
  artifact_kind)`, where `scope_id` separates users/models/sessions. A single
  job may commit a QADP and its optional QKND atomically as one generation.
- Rollback restores the previous generation's active pointer if every artifact
  in that generation still validates and matches the base fingerprint; else
  fail `ROLLBACK_UNAVAILABLE`. Rollback never mutates base, artifact bytes or
  the failed newer generation; the failed generation remains unreferenced and
  can be inspected.
- Garbage collection is explicit; it removes only artifacts with no active,
  previous-rollback or pinned reference. Artifacts used by active sessions or
  pending QJOB resume are pinned and MUST NOT be deleted.
- Registry corruption: A job record/pointer that fails validation is not loaded
  as active; the loader may fall back to a valid backup/previous pointer and
  reports `REGISTRY_CORRUPT` diagnostics. It MUST NOT scan unrelated files and
  auto-activate the newest file.

### 7.4 Determinism and provenance honesty

- For deterministic fixed-horizon jobs, identical base/corpus/seed/config and
  toolchain produce identical QTRAIN1 bytes excluding optional timestamps
  (which are zero in deterministic mode) and excluding non-deterministic
  measured-time fields in metadata payloads; if measured timings are embedded
  in kind 6, the package MUST clear `DETERMINISTIC` or store them in a clearly
  non-identity field. Timing-budgeted runs MUST NOT claim byte-identical
  artifacts across machines and record `deterministic=false` in provenance.
- Reports MUST preserve the infrastructure/research split from thesis section
  5; QADP/QKND/QFWP/QJOB success proves format/lifecycle infrastructure, not
  hypotheses H1-H8.

---

## 8. qbin v3 compatibility and projection

### 8.1 Standalone artifacts

QTRAIN1 packages are the canonical active artifact format for instant
training. A qbin v3 file can be a base and can contain embedded standard
sections for inspection/export, but standalone QTRAIN1 metadata (method ids,
budget gate report, retrieval boosts, stack ordering) remains authoritative
for whether an artifact is allowed to activate. A qbin file that has been
stripped of its QTRAIN1 package carries only the projected numeric semantics
and MUST be treated as a candidate that still requires registry evaluation
before activation.

### 8.2 Projection rules

| artifact | target qbin v3 sections | exact mapping |
|---|---|---|
| QFWP state | 144-146 | `FastWeightConfig`/`FastWeightDirectory`/`FastWeightData`: one `FastWeightRec` per target with the low-rank branch materialized as a full target-shaped delta matrix `(alpha/rank)*B*A`; output dtype f32/f16/quantized follows qbin v3 rules; session metadata remains in the sidecar |
| QADP LoRA entry | 136-138 | one `AdapterDesc` of kind 0 (LoRA) with `rank`, `alpha`, `target_count`; each A/B descriptor maps to an `AdapterTargetRec` with LoRA flag, A `[rank,in]`, B `[out,rank]`, paired packed f32/f16 data; targets sorted by `(tensor_id, slot)` |
| knowledge delta | 64-71, 80-84, 96-103 in a derived bank | QKND merged overlay materialized by section 5.4; section 71 index binding rebuilt; local IDs shifted/deduped |
| job checkpoint | 120-127 in a derived qbin v3 | QJOB embedded sections copy verbatim; QJOB header/provenance and partial package remain sidecar |

Projection preconditions and rules:

- QADP projection is supported only when every entry is `method_id=1||3||4`
  with an additive LoRA-like delta represented by A/B descriptors, all stack
  weights are 1.0, and no retrieval-sparse/norm/student-only aux is needed for
  runtime semantics. Bias vectors may map to `AdapterTargetRec` bit1 only
  when qbin-v3 target semantics match exactly; norm vectors and retrieval
  boosts are not representable in sections 136-138 and cause
  `UNSUPPORTED_PROJECTION` rather than being dropped. Projection writes a new
  derived qbin file or adds the three sections to a caller-provided v3 writer
  target; required cross-sections (SectionGraph, ModelConfig/strings) follow
  qbin-v3 rules. `AdapterConfig.model_fingerprint` is qbin ModelConfig CRC32C;
  `base_fingerprint` stays in the sidecar/provenance.
- QFWP projection maps each entry to one `FastWeightRec` targeting the same
  base tensor; because qbin v3 fast-weight records store full target-shaped
  payloads rather than `(A,B)` pairs, the low-rank branch is materialized into
  a full delta matrix `(alpha/rank)*B*A` for the target tensor (or the writer
  may emit a custom extension only if qbin v3 explicitly admits it). This
  materialization is a derived file, never a base mutation; f32/f16/quantized
  output follows qbin-v3 dtype rules and is size-checked. If materialized size
  exceeds the projected-file budget, projection fails `BUDGET_INFEASIBLE`.
  Session fields (`session_str`, update_count, norms) remain in sidecar.
- QKND projection is export-only as section 5.4; QKND itself is not a qbin
  file and MUST NOT be parsed by a qbin reader as one.
- When a QADP/QFWP package contains payloads that cannot project (retrieval
  sparse, norm vectors, non-unit stack weights, arbitrary provenance), a
  writer MUST return `UNSUPPORTED_PROJECTION` for full projection; it MAY
  produce an explicitly labeled adapter-only derived qbin while retaining the
  original QTRAIN1 package as the authoritative active artifact, provided the
  caller requested partial projection and the manifest records the omitted
  fields. Silent partial projection is a contract violation.
- qbin v3 readers that encounter embedded adapter/fast-weight/training
  sections validate them with qbin-v3 section 16-18 rules; they never invent
  training method/gate semantics from those sections alone. Conversely a
  QTRAIN1 reader validates the package first and only then uses optional
  projected qbin bytes as derived cache.

### 8.3 Legacy v2 compatibility

Run 1 checkpoints using qbin v2 extension sections 256-259 (CheckpointBridge)
remain legacy training checkpoints and are outside the QTRAIN1 active artifact
path. They MAY be imported only by an explicit offline conversion tool that
validates the v2 file under qbin-v2 rules and emits a new QJOB/QADP package;
instant jobs MUST NOT treat them as adapter/fast-weight artifacts or activate
them implicitly. New training artifacts MUST NOT allocate qbin section IDs
that conflict with qbin-v3's table or reserved ranges.
