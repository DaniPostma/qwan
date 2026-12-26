# QWAN Binary v2 (`.qbin`) — Format Specification

Status: normative, version 2.0.
Audience: A02 (format core), A03 (writer/reader), A04 (index), A05 (tensors),
A06 (graph), A07 (tokenizer), A10 (backend), A14 (loader/scheduler), A15 (train).

This document is the single source of truth for the byte layout of a v2
`.qbin`. Where another specification (for example `neural-ir.md` or
`tokenizer.md`) names a section ID or record layout, the layout defined here
is the one to implement.

---

## 1. Conventions and terminology

- **File**: one `.qbin`, mapped read-only by the runtime.
- **Section**: a named, aligned payload addressed by an entry in the section
  directory. Sections are identified by a numeric `id`, never by position.
- **Record**: a fixed-size little-endian structure inside a section payload.
- **Blob**: an opaque or variable-length byte region inside a section payload.
- **All multi-byte integers are little-endian**, two's complement for signed
  types, IEEE 754 for floats (`f32` = binary32, `f16` = binary16).
- **Section-relative offsets** are relative to the first byte of that section's
  payload unless named `*_file_offset` or explicitly stated otherwise.
- **Absolute file offsets** are byte offsets from byte 0 of the file.
- `u8`, `u16`, `u32`, `u64` are unsigned; `i8`, `i16`, `i32`, `i64` signed.
- Fixed records are shown as offset/size tables. Writers MUST emit exactly
  these bytes. Readers may parse byte-by-byte or use packed structs with
  compile-time size checks. On-disk records have no implicit padding.
- Reserved fields MUST be written as zero and readers MUST ignore them unless
  a later minor version assigns a meaning.
- `UINT32_MAX` is `0xFFFFFFFF`; `UINT64_MAX` is `0xFFFFFFFFFFFFFFFF`.
- Strings are byte strings with explicit length. Text strings SHOULD be valid
  UTF-8; tokenizer byte tokens are single arbitrary bytes and are explicitly
  allowed to be invalid UTF-8. A NUL terminator is never implied.

Normative keywords: MUST, MUST NOT, SHOULD, MAY.

---

## 2. File layout

```text
+--------------------------------------------------------------+ 0
| Header (128 bytes)                                           |
+--------------------------------------------------------------+ 128
| Section directory (section_count * 64 bytes)                 |
+--------------------------------------------------------------+ first_section_offset
| Section payload 0 (64-byte aligned, zero-padded)             |
| Section payload 1 (64-byte aligned, zero-padded)             |
| ...                                                          |
+--------------------------------------------------------------+ footer_offset
| Footer (64 bytes)                                            |
+--------------------------------------------------------------+ file_size
```

Rules:

1. Byte 0..127 is the header (`header_size == 128`).
2. The section directory begins at `directory_offset` and MUST equal 128.
   `directory_size` MUST equal `section_count * 64`.
3. `first_section_offset` MUST equal `align64(128 + directory_size)`.
4. Sections are allocated in directory order by ascending `offset`. Each
   payload starts at an absolute file offset aligned to `max(64, entry.alignment)`.
   Gaps between payloads MUST be zero bytes.
5. A section payload occupies `[offset, offset + size)`. Payloads MUST NOT
   overlap, MUST lie entirely below `footer_offset`, and MUST be 64-byte
   aligned in v2.0 (`entry.alignment` is a power of two >= 64; `align64` means
   round up to the next multiple of 64).
6. `footer_offset` is `align64(last_section_end)` (or `first_section_offset`
   when there are no sections). The footer occupies `[footer_offset, file_size)`
   and `file_size` MUST equal `footer_offset + 64`.
7. The footer MUST end with the 8-byte end magic. Two files with the same
   semantic content and the same build parameters SHOULD be byte-identical;
   writers assign IDs and ordering deterministically as described per section.

`align64(x) = (x + 63) & ~63`.

---

## 3. Header (128 bytes)

All fields little-endian.

| off | size | field | value / meaning |
|---:|---:|---|---|
| 0 | 8 | `magic` | bytes `51 57 42 49 4E 32 00 00` = `"QWBIN2\0\0"` |
| 8 | 2 | `version_major` | `2` |
| 10 | 2 | `version_minor` | `0` for this revision |
| 12 | 4 | `header_size` | MUST be `128` |
| 16 | 4 | `section_count` | number of directory entries; `0..4096` |
| 20 | 4 | `flags` | required-feature bits, see below |
| 24 | 4 | `checksum_alg` | MUST be `1` (CRC32C is the primary checksum) |
| 28 | 4 | `header_crc32c` | CRC32C of header bytes with this field zeroed |
| 32 | 8 | `directory_offset` | MUST be `128` |
| 40 | 8 | `directory_size` | MUST be `section_count * 64` |
| 48 | 4 | `directory_crc32c` | CRC32C over the directory bytes |
| 52 | 4 | `reserved0` | 0 |
| 56 | 8 | `file_size` | total file size in bytes, including footer |
| 64 | 8 | `footer_offset` | `file_size - 64` |
| 72 | 8 | `created_unix` | Unix seconds at compile time (informational) |
| 80 | 8 | `feature_bits` | informational section presence bits |
| 88 | 8 | `first_section_offset` | `align64(128 + directory_size)` |
| 96 | 8 | `reserved1` | 0 |
| 104 | 8 | `reserved2` | 0 |
| 112 | 8 | `reserved3` | 0 |
| 120 | 8 | `reserved4` | 0 |

`flags` bits:

| bit | name | meaning |
|---:|---|---|
| 0 | `LE` | little-endian file; MUST be 1 |
| 1 | `ZERO_COPY_CLEAN` | all payload offsets and table alignments satisfy section 12; MUST be 1 |
| 2 | `STRICT_CHECKSUMS` | writer verified all checksums before writing; informational |
| 3 | `DETERMINISTIC_BUILD` | writer used the deterministic ordering rules; informational |
| 4..31 | reserved | MUST be 0; a reader MUST reject any unknown set bit |

`feature_bits` (informational; readers MUST NOT rely on these instead of the
directory):

| bit | section group |
|---:|---|
| 0 | Meta |
| 1 | Strings |
| 2 | Tokenizer (16–19) |
| 3 | Tensors (32–33) |
| 4 | Graph (48–52) |
| 5 | Index (64–70) |
| 6 | Pattern tables (80–84) |
| 7 | Reasoning/symbol layer (96–103) |

Bits 8..63 are reserved and MUST be zero.

`header_crc32c`: compute CRC32C over bytes 0..127 with bytes 28..31 set to
zero, then store the result at offset 28.

---

## 4. Footer (64 bytes)

| off | size | field | value / meaning |
|---:|---:|---|---|
| 0 | 8 | `magic` | `"QWFTR2\0\0"` |
| 8 | 4 | `footer_size` | MUST be `64` |
| 12 | 4 | `checksum_alg` | MUST be `1` |
| 16 | 8 | `directory_offset` | copy of header field |
| 24 | 8 | `directory_size` | copy of header field |
| 32 | 4 | `directory_crc32c` | copy of header field |
| 36 | 4 | `footer_crc32c` | CRC32C of bytes 0..63 with this field zeroed |
| 40 | 8 | `file_size` | copy of header field |
| 48 | 4 | `file_crc32c` | CRC32C of `[0, footer_offset)` |
| 52 | 4 | `reserved` | 0 |
| 56 | 8 | `end_magic` | `"QEND2\0\0\0"` (bytes `51 45 4E 44 32 00 00 00`) |

The footer is redundant with the header by design so a truncated or
partially-appended file is detectable from either end.

---

## 5. Checksums

Two independent checksums are defined.

### 5.1 CRC32C (Castagnoli)

- Reflected polynomial `0x82F63B78` (normal `0x1EDC6F41`).
- Initial value `0xFFFFFFFF`, final XOR `0xFFFFFFFF`.
- Bitwise reference: for each byte, `crc ^= byte`; repeat 8 times:
  `crc = (crc >> 1) ^ (0x82F63B78 & -(crc & 1))`.
- Test vector: `CRC32C("123456789") = 0xE3069283`.
- Empty input: `0x00000000`.

### 5.2 CRC32 (IEEE 802.3)

- Reflected polynomial `0xEDB88320`.
- Initial value `0xFFFFFFFF`, final XOR `0xFFFFFFFF`.
- Test vector: `CRC32("123456789") = 0xCBF43926`.
- Empty input: `0x00000000`.

### 5.3 Where checksums are stored and verified

- Header: `header_crc32c`.
- Directory: `directory_crc32c`.
- Footer: `footer_crc32c`, `file_crc32c`.
- Each section entry: `crc32c` and `crc32` over exactly `entry.size` payload
  bytes (never over alignment padding).
- String entries: `hash32` is CRC32C over that string's bytes (optional for
  validation but MUST be correct when nonzero).
- Tensor descriptors: `data_crc32c` over `data_size` bytes of the tensor's
  payload (not scales/zero points).
- Document records: `content_crc32c` over `content_len` bytes of section 66.

CRC fields MUST always be populated in v2.0. On open, a reader MUST verify
header, directory, footer, and every known section's `crc32c` and `crc32`.
Lazy readers MAY defer section-body CRC checks until first use, but MUST check
a section's checksum before exposing its contents and MUST check all sections
before reporting a file as fully validated. A mismatch is a hard error.

---

## 6. Section directory entry (64 bytes)

The directory is an array of `section_count` entries immediately after the
header, sorted by ascending `offset` and with unique `id` values.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `id` | section ID from section 7 |
| 4 | 2 | `kind` | grouping kind from section 7 |
| 6 | 2 | `flags` | section flags |
| 8 | 8 | `offset` | absolute file offset of payload |
| 16 | 8 | `size` | payload size in bytes |
| 24 | 8 | `count` | logical record/element count (0 when not applicable) |
| 32 | 4 | `crc32c` | CRC32C over payload |
| 36 | 4 | `crc32` | CRC32 over payload |
| 40 | 4 | `alignment` | power of two, MUST be >= 64 |
| 44 | 4 | `payload_version` | payload schema version; `1` for all v2.0 sections |
| 48 | 8 | `reserved0` | 0 |
| 56 | 8 | `reserved1` | 0 |

`flags` bits:

| bit | name | meaning |
|---:|---|---|
| 0 | `REQUIRED` | reader MUST understand this section; unknown required section => reject |
| 1 | `BLOB` | section has no fixed record count (count may be 0) |
| 2 | `COMPRESSED` | reserved; MUST be 0 in v2.0 |
| 3..15 | reserved | MUST be 0 |

Readers MUST reject: duplicate IDs, unknown kind values, nonzero flags outside
bits 0–1, offset not aligned to `max(64, alignment)`, overlap, payload out of
bounds, `count` inconsistent with the section's defined record layout, or
`payload_version` greater than the version the reader implements for a known
section. Unknown section IDs with `REQUIRED` clear are skipped; unknown IDs
with `REQUIRED` set cause rejection.

---

## 7. Section kinds and IDs

Section `kind` values:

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

Section IDs in v2.0:

| id | kind | name | payload | count | required for |
|---:|---:|---|---|---|---|
| 1 | 1 | Meta | `MetaRec[]` | records | all files |
| 2 | 2 | Strings | `StringPoolHeader` + entries + data | bytes (0) | all files |
| 16 | 3 | TokenizerConfig | `TokenizerConfig` (64 B) | 1 | models with tokenizer |
| 17 | 3 | TokenizerVocab | `TokenizerVocabRec[]` | vocab_size | tokenizer |
| 18 | 3 | TokenizerMerges | `TokenizerMergeRec[]` | merge_count | BPE/unigram training |
| 19 | 3 | TokenizerScores | `TokenizerScoreRec[]` | vocab_size | unigram |
| 32 | 4 | TensorDirectory | `TensorDirHeader` + `TensorDesc[]` | tensor_count | models with tensors |
| 33 | 4 | TensorData | packed tensor payloads | bytes (0) | tensors |
| 48 | 5 | GraphMeta | `GraphMeta` (32 B) | 1 | models with graph |
| 49 | 5 | GraphNodes | `GraphNode[]` | node_count | graph |
| 50 | 5 | GraphEdges | `GraphEdge[]` | edge_count | graph |
| 51 | 5 | GraphAttrs | `GraphAttrRec[]` | attr_count | graph |
| 52 | 5 | GraphAttrData | attribute array blob | bytes (0) | graph |
| 64 | 6 | IndexConfig | `IndexConfig` (64 B) | 1 | models with retrieval index |
| 65 | 6 | IndexDocs | `DocRec[]` | doc_count | index |
| 66 | 6 | IndexDocContent | concatenated document bytes | bytes (0) | index |
| 67 | 6 | IndexTerms | `TermRec[]` | term_count | index |
| 68 | 6 | IndexPostings | block-encoded posting lists | bytes (0) | index |
| 69 | 6 | IndexSkip | `SkipRec[]` | total skip entries | index |
| 70 | 6 | IndexDocMap | `DocIdMapHeader` + `DocIdEntry[]` | doc_map_count | index |
| 80 | 7 | PatternTable | `PatternTableHeader` + `PatternRec[]` | pattern_count | models with patterns |
| 82 | 7 | Aliases | `AliasRec[]` | alias_count | optional |
| 83 | 7 | Pins | `PinRec[]` | pin_count | optional |
| 84 | 7 | Cues | `CueRec[]` | cue_count | optional |
| 96 | 8 | Symbols | `SymbolRec[]` | sym_count | optional reasoning |
| 97 | 8 | SymbolEdgeOff | `u32[sym_count+1]` | sym_count+1 | optional |
| 98 | 8 | SymbolEdges | `SymbolEdgeRec[]` | edge_count | optional |
| 99 | 8 | Rules | `RuleRec[]` | rule_count | optional |
| 100 | 8 | RuleConds | `u32[]` | cond_count | optional |
| 101 | 8 | EvidenceLinks | `EvidenceLinkRec[]` | link_count | optional |
| 102 | 8 | TypeSchema | `TypeSchemaRec[]` | type_count | optional |
| 103 | 8 | IntentSeeds | `IntentSeedRec[]` | seed_count | optional |

Ranges 3–15, 20–31, 34–47, 53–63, 71–79, 85–95, and 104–255 are reserved.
IDs 256–65535 are reserved for experimental extensions. An extension section
MUST set the `REQUIRED` flag if ignoring it would change model semantics.
Within one file there is at most one section of each ID.

A file with no index/tokenizer/tensor/graph sections is still structurally
valid; semantic consumers check the feature groups they need.

---

## 8. Varint encoding

Unsigned LEB128 (`uvarint`) for `u64`:

- Emit 7 payload bits per byte, least-significant group first; set bit 7 when
  more bytes follow.
- Canonical encoding: the encoding MUST be the shortest possible. The last
  byte MUST be nonzero unless the value is 0 (single byte `00`).
- Maximum 10 bytes. The 10th byte may only carry bit 0 (values > 63 bits are
  invalid); payload bits beyond 64 MUST be zero.
- Decoder MUST reject overlong encodings, more than 10 bytes, and overflow.

Examples:

| value | bytes |
|---:|---|
| 0 | `00` |
| 1 | `01` |
| 127 | `7F` |
| 128 | `80 01` |
| 300 | `AC 02` |
| 16384 | `80 80 01` |
| `2^64-1` | `FF FF FF FF FF FF FF FF FF 01` |

Signed `ivarint` uses ZigZag mapping then `uvarint`:

```text
encode: zz = (n << 1) ^ (n >> 63)        // logical shift on u64
decode: n  = (zz >> 1) ^ -(zz & 1)
```

| n | zz | bytes |
|---:|---:|---|
| 0 | 0 | `00` |
| -1 | 1 | `01` |
| 1 | 2 | `02` |
| -2 | 3 | `03` |
| 63 | 126 | `7E` |
| -64 | 127 | `7F` |
| 64 | 128 | `80 01` |

In v2.0 varints are used in posting payloads (section 68). All other tables use
fixed-width little-endian integers.

---

## 9. Alignment and zero-copy rules

1. All section payloads start at a 64-byte aligned absolute offset. Writers
   SHOULD use `alignment = 64` unless a section declares a larger alignment.
2. Tensor element payloads, scale arrays, and zero-point arrays start at
   64-byte aligned offsets inside section 33. The file is mmap-able as a whole;
   the mapping base is page aligned.
3. Fixed record tables MUST be castable at a `alignof` of at most 8 because
   their section starts on 64 bytes and record sizes are multiples of 8.
4. Blobs and string data require no alignment beyond 1 unless a section says
   otherwise. Graph array attributes are aligned as specified in section 15.
5. Zero-copy contract for readers:
   - A string is exposed as `(const char* data + data_off + entry.off, len)`.
     No copy and no NUL byte are added.
   - A tensor payload/scales/zero points are exposed as spans into the mmap;
     no endian swap or dequantization is performed on load.
   - A posting block payload is exposed as a byte span; decoding may stream
     from the mapping and never needs a heap copy of the whole list.
   - Node, edge, attribute, term, and doc tables are exposed as read-only
     spans over their section payloads.
6. Readers MUST NOT write to the mapping. Writers must build in memory or a
   temp file and rename atomically into place.
7. A reader MUST validate all offsets, lengths, counts, products, and
   additions before dereferencing mapped memory. Arithmetic that would
   overflow `u64` is a hard validation error.
8. Host endianness: v2.0 targets little-endian hosts. A big-endian host MUST
   either perform explicit byte-swapping copies (disabling zero-copy for the
   affected tables) or reject the file; it MUST NOT reinterpret bytes in place.
9. The file MUST NOT contain raw pointers, host addresses, or uninitialized
   padding. Every padding byte between sections and inside record tails is 0.
10. All section sizes, record counts, and `file_size` are bounded by section
    22 and checked during validation.

---

## 10. String pool (section 2)

The string pool is deterministic and deduplicated. String IDs are array
indices; ID `0` is always the empty string.

Payload layout:

```text
StringPoolHeader (40 bytes)
StringEntry[count]           (16 bytes each)
zero padding to 8-byte offset
string data blob             (data_off .. data_off + data_size)
```

`count` in the section directory equals the number of `StringEntry` records
(including the empty string at ID 0). `size` equals the total payload bytes,
which may include trailing alignment padding after the data blob.

`StringPoolHeader` (40 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QSTR"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | 0 |
| 8 | 4 | `count` | number of string entries (must equal directory `count`) |
| 12 | 4 | `reserved` | 0 |
| 16 | 8 | `offsets_off` | MUST be `40` |
| 24 | 8 | `data_off` | MUST be `align8(40 + count * 16)` |
| 32 | 8 | `data_size` | total bytes of string data |

`StringEntry` (16 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `off` | byte offset relative to `data_off` |
| 8 | 4 | `len` | byte length |
| 12 | 4 | `hash32` | CRC32C over the string bytes |

Validation and writer rules:

- Entries are sorted in strictly ascending lexicographic order of their raw
  bytes using unsigned byte comparison. Duplicate strings are forbidden.
  Entry 0 therefore has `len == 0`, `off == 0`, `hash32 == 0`.
- String data for entry `i` is at `[data_off + off_i, data_off + off_i + len_i)`.
  Data regions MUST be non-overlapping, MUST lie inside `data_size`, and the
  writer SHOULD lay them out contiguously in ID order with `off_{i+1} =
  off_i + len_i` (padding between strings is allowed only for deterministic
  alignment and MUST be zero).
- `hash32` MUST equal CRC32C of the `len` bytes. For `len == 0`, `hash32 == 0`.
- A reader resolves string ID `i` in O(1). Text consumers validate UTF-8 at
  the point of use; tokenizer byte tokens explicitly skip UTF-8 validation.
- `len` is `u32`; a single string may not exceed `2^32 - 1` bytes (in
  practice `2^24 - 1` is the v2.0 limit, see section 21).

Writers assign IDs deterministically: sort every distinct string used by the
model in ascending unsigned byte order and assign IDs `0..count-1` in that
order (with the empty string first).

---

## 11. Metadata section (section 1)

`Meta` is an array of fixed 32-byte `MetaRec` records. There is no inner
header; the record count is the directory `count`, `size == count * 32`.

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `key_str` | string ID of key |
| 4 | 1 | `value_type` | 0=u64, 1=i64, 2=f64, 3=bool, 4=string ID, 5=bytes |
| 5 | 1 | `flags` | reserved, 0 |
| 6 | 2 | `reserved` | 0 |
| 8 | 8 | `value_a` | scalar bits, string ID, or byte offset into string pool data? see below |
| 16 | 4 | `value_b` | length for byte values, else 0 |
| 20 | 4 | `reserved2` | 0 |
| 24 | 4 | `reserved3` | 0 |
| 28 | 4 | `reserved4` | 0 |

Value encoding:

- `u64`: `value_a` is the value.
- `i64`: `value_a` is two's-complement bits.
- `f64`: `value_a` is IEEE 754 binary64 bits.
- `bool`: `value_a` is 0 or 1.
- `string ID`: `value_a` is a valid string ID in section 2.
- `bytes`: `value_a` is an absolute file offset to `value_b` bytes inside the
  string pool data blob (must lie in a string's bytes? No — it must lie in
  `[data_off, data_off + data_size)` of section 2); `value_b <= 2^24`.

Records are sorted by key bytes (unsigned lexicographic) and keys are unique.
`Meta` MUST contain at least `format.version` (string `"2.0"`) and SHOULD
contain `model.name` (string) when a model is present. Recommended keys:
`format.version`, `model.name`, `compiler.name`, `compiler.version`,
`build.created_unix`, `tokenizer.fingerprint`, `graph.hash`, `source.manifest`.
Unknown keys are ignored.

---

## 12. Tokenizer tables (sections 16–19)

The tokenizer schema is defined fully in `tokenizer.md`. This section freezes
the on-disk byte layout.

### 12.1 TokenizerConfig (section 16, 64 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QTOK"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | see below |
| 8 | 4 | `vocab_size` | total token IDs, including specials and bytes |
| 12 | 4 | `merge_count` | number of merge records |
| 16 | 4 | `score_count` | number of score records; MUST equal `vocab_size` |
| 20 | 4 | `special_count` | MUST be `12` in v2.0 |
| 24 | 4 | `norm_version` | `1` = NFKC policy in `tokenizer.md` |
| 28 | 4 | `pretok_version` | `1` = pretokenizer in `tokenizer.md` |
| 32 | 4 | `unk_id` | `1` |
| 36 | 4 | `bos_id` | `2` |
| 40 | 4 | `eos_id` | `3` |
| 44 | 4 | `pad_id` | `0` |
| 48 | 4 | `unk_penalty_q16` | signed Q16.16 penalty (MUST be 0 in v2.0) |
| 52 | 4 | `max_token_len` | max byte length of any learned token (1..4096) |
| 56 | 4 | `vocab_crc32c` | CRC32C over section 17 payload bytes |
| 60 | 4 | `reserved` | 0 |

`flags`:

| bit | name | meaning |
|---:|---|---|
| 0 | `BYTE_LEVEL` | MUST be 1 |
| 1 | `HAS_MERGES` | section 18 is present and nonempty |
| 2 | `HAS_SCORES` | section 19 is present; MUST be 1 |
| 3 | `NORMALIZE_NFKC` | normalization policy v1 active |
| 4 | `PARSE_SPECIAL_DEFAULT` | default encode option |
| 5 | `ADD_BOS_DEFAULT` | default encode option |
| 6 | `ADD_EOS_DEFAULT` | default encode option |
| 7 | `BYTE_FALLBACK` | MUST be 1 |
| 8..15 | reserved | 0 |

Section 17 MUST have `count == vocab_size` and be present when section 16 is
present. Section 18 MUST have `count == merge_count`; if `HAS_MERGES` is 0 the
section may be present with count 0 or absent. Section 19 MUST have count
`vocab_size`.

### 12.2 Vocab entry (section 17, 16 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `str_id` | string ID for the token's byte string |
| 4 | 2 | `flags` | bit0 special, bit1 byte token, bit2 unused, bit3 control, bit4 user-defined |
| 6 | 2 | `aux` | byte value 0..255 for byte tokens; 0 otherwise |
| 8 | 4 | `reserved0` | 0 |
| 12 | 4 | `reserved1` | 0 |

Token ID is the record index. IDs 0..11 are specials, 12..267 are byte
tokens with `aux == id - 12`, IDs 268..`vocab_size-1` are learned tokens.
The token byte string for specials is fixed by `tokenizer.md`; for byte tokens
it is one byte with value `aux`; for learned tokens it is non-empty, has
length <= `max_token_len`, and MUST NOT duplicate another token's bytes.

### 12.3 Merge entry (section 18, 16 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `left` | left token ID |
| 4 | 4 | `right` | right token ID |
| 8 | 4 | `result` | resulting token ID |
| 12 | 4 | `rank` | merge rank; record index equals rank; lower is higher priority |

Records MUST be ordered by ascending `rank` and `rank == index`. `left` and
`right` MUST refer to token IDs `< result`, and `result` MUST be a learned
token ID (`>= 268`). Pairs MUST be unique.

### 12.4 Score entry (section 19, 8 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `score_q16` | signed Q16.16 unigram log-probability |
| 4 | 4 | `flags` | bit0 scored, bit1 byte fallback, bits2..31 zero |

Record index equals token ID. In v2.0 all non-special tokens have bit0 set;
byte tokens additionally have bit1 set. Special tokens have `score_q16 == 0`.

---

## 13. Tensors (sections 32–33)

### 13.1 TensorDirectory (section 32)

Payload: `TensorDirHeader` (32 bytes) followed by `tensor_count` descriptors
of 128 bytes each. `count` in the directory entry equals `tensor_count`.

`TensorDirHeader`:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QTEN"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | 0 |
| 8 | 4 | `tensor_count` | number of tensor descriptors |
| 12 | 4 | `descriptor_size` | MUST be `128` |
| 16 | 8 | `data_section_size` | MUST equal section 33 `size` |
| 24 | 8 | `reserved` | 0 |

`TensorDesc` (128 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `name_str` | string ID of tensor name |
| 4 | 2 | `dtype` | 1=f32, 2=f16, 3=i8, 4=i4, 5=i32, 6=u8 |
| 6 | 2 | `layout` | 0=row-major, 1=column-major |
| 8 | 1 | `rank` | 1..8 |
| 9 | 1 | `quant_scheme` | 0=none, 1=per-tensor, 2=per-channel, 3=per-group |
| 10 | 1 | `quant_axis` | axis for scheme 2/3 (0-based, < rank) |
| 11 | 1 | `flags` | bit0 constant, bit1 trainable, bit2 has_zero_points, bit3 tied |
| 12 | 1 | `quant_group_size` | for scheme 3; 0 otherwise; 16..1024 power of two |
| 13 | 3 | `reserved0` | 0 |
| 16 | 8 | `dims[8]` | u64 dimensions; `dims[i]` for `i < rank` are > 0; rest MUST be 0 |
| 80 | 8 | `data_offset` | offset into section 33; multiple of 64 |
| 88 | 8 | `data_size` | bytes of element payload |
| 96 | 8 | `scales_offset` | offset into section 33; multiple of 64; 0 if scheme 0 |
| 104 | 8 | `zero_points_offset` | offset into section 33; multiple of 64; 0 if absent |
| 112 | 4 | `scale_count` | number of f32 scales |
| 116 | 4 | `zero_point_count` | number of i32 zero points |
| 120 | 4 | `data_crc32c` | CRC32C over the `data_size` payload bytes |
| 124 | 4 | `reserved1` | 0 |

Tensor names are unique and non-empty. Descriptors are ordered by ascending
name bytes for deterministic builds; tensor ID is the descriptor index.

Dtype and quantization rules:

- `f32`: 4 bytes little-endian IEEE 754.
- `f16`: 2 bytes little-endian IEEE 754 binary16.
- `i32`: 4 bytes little-endian two's complement (used for indices).
- `u8`: 1 byte.
- `i8`: 1 byte two's complement quantized value.
- `i4`: 2 signed values per byte, two's complement in range [-8, 7]; low
  nibble (`bits 0..3`) is the even linear index, high nibble (`bits 4..7`)
  is the odd linear index. If the element count is odd, the final high nibble
  is 0.
- `quant_scheme`: MUST be 0 for f32/f16/i32/u8. For i8/i4:
  - 0 (none) is invalid.
  - 1 (per-tensor): `scale_count = 1`, `zero_point_count = 1`; axis ignored
    (write 0).
  - 2 (per-channel): `scale_count = zero_point_count = dims[quant_axis]`.
  - 3 (per-group): `quant_axis` MUST equal `rank - 1`;
    `scale_count = zero_point_count = dims[rank-1] / group_size` rounded up;
    the last group may be partial.
- Scales are f32 positive normal values (zero or NaN is invalid). Zero
  points are i32 and for i8 MUST lie in [-128, 127], for i4 in [-8, 7].
  Zero points are mandatory for i8/i4 (`flags` bit2 set,
  `zero_point_count == scale_count`).
- Quantization mapping: `q = clamp(round_half_even(x / scale) + zero_point)`
  to the dtype range; dequantization `x = (q - zero_point) * scale`.
- Layout affects linear index order only for multi-dimensional indexing:
  row-major means last dimension is contiguous; column-major means first
  dimension is contiguous. v2.0 writers SHOULD use row-major (0); readers
  MUST support both for tensors, but index tensors and graph weights SHOULD
  be row-major.
- Element count `prod(dims[0..rank-1])` MUST fit in `u64` and be <= `2^48`.
  The exact byte size formula is validated:
  - f32/i32: `4 * elems`
  - f16: `2 * elems`
  - i8/u8: `elems`
  - i4: `ceil(elems / 2)`
  `data_size` MUST equal the formula. For zero-size dimensions: dimensions
  MUST be > 0 in v2.0, so `elems > 0`.
- `data_offset`, `scales_offset` (if any), `zero_points_offset` (if any) are
  multiples of 64 within section 33; regions MUST NOT overlap; the scale and
  zero-point byte counts are `scale_count * 4` and `zero_point_count * 4`.
  Padding between regions MUST be zero.
- `tied` tensors (flag bit3) share storage with another tensor; in v2.0
  writers MUST NOT emit tied descriptors, and readers MAY reject the flag.

### 13.2 TensorData (section 33)

A raw blob section (`flags` bit1 BLOB). The file offset of element data is
`section.offset + data_offset`. All accesses are read-only; dequantization
happens in kernels, never in the loader.

---

## 14. Graph topology (sections 48–52)

A v2.0 file contains exactly one executable graph. Op codes and attribute
semantics are defined in `neural-ir.md`; this section fixes storage.

### 14.1 GraphMeta (section 48, 32 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QGRF"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 `TOPOLOGICALLY_SORTED` (MUST be 1); bit1 `HAS_DYNAMIC_SHAPES`; bits2..15 zero |
| 8 | 4 | `node_count` | number of nodes (== section 49 count) |
| 12 | 4 | `edge_count` | number of edges (== section 50 count) |
| 16 | 4 | `attr_count` | number of attribute records (== section 51 count) |
| 20 | 4 | `attr_data_size` | size in bytes of section 52 |
| 24 | 4 | `input_count` | number of `INPUT` nodes |
| 28 | 4 | `output_count` | number of `OUTPUT` nodes |

`count` in the directory entry for section 48 is 1. Section 49 count equals
`node_count`, section 50 equals `edge_count`, section 51 equals `attr_count`,
section 52 is a BLOB with count 0 and size `attr_data_size`.

### 14.2 Nodes (section 49, `GraphNode`, 64 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `name_str` | string ID of node's unique name |
| 4 | 2 | `op` | op code from `neural-ir.md` |
| 6 | 2 | `flags` | reserved, MUST be 0 |
| 8 | 4 | `in_edge_off` | first incoming edge index in section 50 |
| 12 | 4 | `in_edge_count` | number of incoming edges (node arity) |
| 16 | 4 | `output_count` | number of output values produced |
| 20 | 4 | `attr_off` | first attribute index in section 51 |
| 24 | 4 | `attr_count` | number of attributes |
| 28 | 4 | `reserved0` | 0 |
| 32 | 8 | `reserved1` | 0 |
| 40 | 8 | `reserved2` | 0 |
| 48 | 8 | `reserved3` | 0 |
| 56 | 8 | `reserved4` | 0 |

Node ID is the record index. Node names are unique and non-empty; `INPUT`
node names are the exported graph input names, `OUTPUT` node names are the
exported graph output names. There MUST be no name collision between nodes
and tensor names.

Nodes MUST be in a topological order: every edge `src_node -> dst_node` has
`src_node < dst_node`. `INPUT` nodes have no incoming edges and typically
come first; `OUTPUT` nodes have one incoming edge and `output_count == 0` and
come last. A graph MUST be acyclic (`OP_OUTPUT` and input-only nodes cannot
produce a cycle).

Incoming edges for node `v` are exactly section 50 indices
`[in_edge_off, in_edge_off + in_edge_count)`. Edges are sorted primarily by
`dst_node` ascending and secondarily by `dst_slot` ascending. Every node with
arity `k` MUST have exactly one edge for each slot `0..k-1`; `in_edge_count`
MUST equal its op's arity (or be >= 1 for variadic `CONCAT`). `dst_slot` MUST
be `< in_edge_count`.

### 14.3 Edges (section 50, `GraphEdge`, 32 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `src_node` | producer node ID |
| 4 | 2 | `src_slot` | producer output slot (0-based) |
| 6 | 2 | `flags` | reserved, MUST be 0 |
| 8 | 4 | `dst_node` | consumer node ID |
| 12 | 2 | `dst_slot` | consumer input slot (0-based) |
| 14 | 2 | `reserved0` | 0 |
| 16 | 4 | `reserved1` | 0 |
| 20 | 4 | `reserved2` | 0 |
| 24 | 8 | `reserved3` | 0 |

Validation: `src_node < dst_node`, `src_node < node_count`, `dst_node <
node_count`, `src_slot < nodes[src_node].output_count`, and the `(dst_node,
dst_slot)` pair is unique. All incoming edges of a node are contiguous
because of the sort order. Constant operands are produced by `CONST` nodes
whose `tensor` attribute names a tensor ID; `INPUT` nodes produce the graph
inputs.

### 14.4 Attributes (section 51, `GraphAttrRec`, 32 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `key_str` | string ID of attribute key |
| 4 | 1 | `value_type` | see below |
| 5 | 1 | `flags` | reserved, 0 |
| 6 | 2 | `reserved` | 0 |
| 8 | 8 | `a` | scalar value, type payload, or blob offset (section-relative) |
| 16 | 8 | `b` | element count for arrays, else 0 |
| 24 | 8 | `c` | reserved, 0 |

`value_type`:

| value | meaning | `a` | `b` |
|---:|---|---|---|
| 0 | `u64`/`u32` | value | 0 |
| 1 | `i64`/`i32` | two's complement bits | 0 |
| 2 | `f64`/`f32` | IEEE 754 binary64 bits | 0 |
| 3 | `bool` | 0 or 1 | 0 |
| 4 | `string` | string ID | 0 |
| 5 | `tensor` | tensor ID | 0 |
| 6 | `u64[]` | byte offset into section 52 | element count |
| 7 | `i64[]` | byte offset into section 52 | element count |
| 8 | `f64[]` | byte offset into section 52 | element count |
| 9 | `u32[]` | byte offset into section 52 | element count |

Attribute records for a node are contiguous at
`[attr_off, attr_off + attr_count)`; keys within a node are unique and sorted
by key bytes. Attribute slices are stored in node order. Attribute names,
required/optional status, and value types are fixed per op in `neural-ir.md`;
readers MUST reject unknown attributes, wrong types, and invalid arities.
Array blobs in section 52 are 8-byte aligned for `u64[]`/`i64[]`/`f64[]` and
4-byte aligned for `u32[]`; offsets are relative to section 52, elements are
little-endian, and `b` counts elements. Zero-length arrays are invalid.
Section 52 may contain only referenced arrays and zero padding.

Standard attributes used by the v2.0 op set are defined in `neural-ir.md`,
including `tensor`, `dtype`, `shape`, `axis`, `perm`, `eps`, `num_heads`,
`num_kv_heads`, `head_dim`, `scale`, `causal`, `reduction`, `ignore_index`,
`approximate`, `scheme`, `group_size`. No node may carry an attribute not
listed for its op in that document.

---

## 15. Inverted index (sections 64–70)

The index is a BM25 inverted index over document IDs. Tokenization uses the
tokenizer represented by sections 16–19; `tokenizer_crc` is the CRC32C of the
section 16 configuration payload (or 0 if no tokenizer section is present).
Terms are keyed by the FNV-1a 64-bit hash of the token bytes plus the token
string ID; hash collisions are resolved by comparing the string bytes.

### 15.1 IndexConfig (section 64, 64 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QIDX"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | bit0 `BM25` (MUST be 1), bit1 `HAS_SKIP` (MUST be 1), bits2..15 zero |
| 8 | 4 | `doc_count` | number of documents |
| 12 | 4 | `term_count` | number of terms |
| 16 | 4 | `posting_count` | total postings |
| 20 | 4 | `tokenizer_crc` | CRC32C of TokenizerConfig bytes, or 0 |
| 24 | 4 | `k1` | f32 BM25 k1, MUST be > 0 (default 1.2) |
| 28 | 4 | `b` | f32 BM25 b, MUST be in [0, 1] (default 0.75) |
| 32 | 4 | `avgdl` | f32 average document length, MUST be > 0 |
| 36 | 4 | `doc_map_count` | MUST equal `doc_count` |
| 40 | 8 | `postings_size` | MUST equal section 68 `size` |
| 48 | 8 | `skip_size` | MUST equal section 69 `size` |
| 56 | 4 | `block_size` | postings per block, MUST be 1..64 (writer SHOULD use 64) |
| 60 | 4 | `reserved` | 0 |

BM25 score for query term `t` in document `d` with term frequency `tf`,
document length `dl` and total docs `N`:
`idf = ln(1 + (N - df + 0.5) / (df + 0.5))`, `norm = k1 * (1 - b + b *
dl / avgdl)`, `score = idf * (tf * (k1 + 1)) / (tf + norm)`. `dl` is
`DocRec.token_count`, `df` is `TermRec.doc_freq`. Scores are computed in
float64 from the f32 parameters. Tie-breaking is defined in `neural-ir.md` /
the runtime spec; the format only stores the data.

### 15.2 Documents (section 65, `DocRec`, 64 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `external_id_str` | string ID of stable external document ID |
| 4 | 4 | `path_str` | string ID of source path (may be 0 = empty) |
| 8 | 4 | `kind_str` | string ID of kind/category label |
| 12 | 4 | `title_str` | string ID of title/question (may be 0) |
| 16 | 8 | `external_hash` | FNV-1a 64 of external ID bytes |
| 24 | 8 | `content_off` | byte offset into section 66 |
| 32 | 8 | `content_len` | content byte length |
| 40 | 4 | `token_count` | document length for BM25 |
| 44 | 4 | `flags` | document flags |
| 48 | 4 | `content_crc32c` | CRC32C over content bytes |
| 52 | 4 | `reserved` | 0 |
| 56 | 8 | `reserved2` | 0 |

Doc ID is the record index `0..doc_count-1`. External IDs MUST be unique and
non-empty. Content slices MUST lie within section 66 and MUST NOT overlap.
Document flags reuse the legacy bit meanings: bit0 `HAS_ANSWER`, bit1
`IS_CODE`, bit2 `IS_REASONING`, bit3 `IS_CORPUS`, bit4 `HAS_EMBEDDING`;
bits 5..31 reserved (0). A writer MAY emit any flag combination.

Section 66 (`IndexDocContent`) is a raw blob of concatenated document bytes;
its bytes are not individually aligned. Section 66 length is the max end of
all content slices plus optional zero padding.

### 15.3 Term table (section 67, `TermRec`, 40 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `token_hash` | FNV-1a 64 of normalized token bytes |
| 8 | 4 | `token_str` | string ID of token bytes |
| 12 | 4 | `doc_freq` | number of distinct documents containing the term |
| 16 | 4 | `posting_count` | total postings for the term |
| 20 | 4 | `skip_off` | first skip entry index in section 69 |
| 24 | 4 | `skip_count` | number of skip entries (== number of blocks) |
| 28 | 4 | `flags` | reserved, 0 |
| 32 | 8 | `postings_off` | byte offset of first block in section 68 |

`FNV-1a 64` here uses offset basis `14695981039346656037` (`0xcbf29ce484222325`)
and prime `1099511628211` (`0x100000001b3`), one byte at a time. Terms are
sorted by `(token_hash ascending, token bytes lexicographically ascending)`
and the pair is unique; every term has `posting_count >= doc_freq >= 1`.
`skip_count >= 1`, and `posting_count` is consistent with block sizes.
`postings_off` points to the first posting block, which begins on an 8-byte
aligned offset inside section 68. Consecutive terms' block regions are
contiguous in term order.

### 15.4 Posting blocks (section 68)

Each block is:

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `first_doc` | doc ID of first posting in block |
| 4 | 4 | `last_doc` | doc ID of last posting in block |
| 8 | 2 | `count` | postings in block, `1..block_size` |
| 10 | 2 | `payload_bytes` | byte length of varint payload |
| 12 | 4 | `reserved` | 0 |

The block header is followed by exactly `payload_bytes` payload bytes, then
zero padding to the next 4-byte boundary (padding is not counted in
`payload_bytes`). Payload encoding, with `prev = first_doc`:

- First posting: `uvarint(tf)`; its document ID is `first_doc`.
- Each subsequent posting: `uvarint(doc - prev)` where delta >= 1, then
  `uvarint(tf)`. Update `prev = doc`.

All `tf` values are >= 1. Document IDs strictly increase within a block and
across blocks. `last_doc` MUST equal the decoded final document ID. All
blocks except the last contain exactly `block_size` postings. The final block
contains `1..block_size` postings. The total number of postings decoded for
the term equals `posting_count`. There is no count field preceding a block
payload; `payload_bytes` gives its extent.

### 15.5 Skip lists (section 69, `SkipRec`, 16 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `first_doc` | copy of block `first_doc` |
| 4 | 4 | `last_doc` | copy of block `last_doc` |
| 8 | 4 | `block_off` | byte offset of block header in section 68 |
| 12 | 2 | `count` | copy of block count |
| 14 | 2 | `payload_bytes` | copy of block payload length |

Skip entries for a term are contiguous and in the same order as their
blocks. `skip_count` MUST equal `ceil(posting_count / block_size)`.
`block_off` MUST match the corresponding block in section 68 and MUST be
8-byte aligned. A reader may binary-search the skip list to locate the block
containing `doc_id`, then decode only that block.

### 15.6 Document ID map (section 70)

Header (16 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QDIM"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | 0 |
| 8 | 4 | `count` | number of entries; MUST equal `doc_count` |
| 12 | 4 | `reserved` | 0 |

Entries (`DocIdEntry`, 16 bytes each):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `external_id_str` | string ID |
| 4 | 4 | `doc_id` | internal doc ID |
| 8 | 8 | `external_hash` | FNV-1a 64 of external ID bytes |

Entries are sorted by `(external_hash ascending, external_id bytes
lexicographically ascending)`; pairs are unique. The mapping is a bijection
onto `0..doc_count-1`: every document appears exactly once and every
`DocRec.external_id_str` matches its entry. Internal doc IDs are dense.

---

## 16. Pattern tables (sections 80–84)

All string fields are 32-bit string IDs. Pattern tables are optional; when
present their directory `count` equals the number of records.

### 16.1 PatternTable (section 80)

Header (16 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `magic` | `"QPAT"` |
| 4 | 2 | `version` | `1` |
| 6 | 2 | `flags` | 0 |
| 8 | 4 | `count` | number of pattern records |
| 12 | 4 | `reserved` | 0 |

`PatternRec` (32 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `intent_str` | intent label |
| 4 | 4 | `act_str` | speech act |
| 8 | 4 | `move_str` | discourse move |
| 12 | 4 | `register_str` | register |
| 16 | 4 | `text_str` | pattern text |
| 20 | 2 | `flags` | bit0 exact, bit1 regex, bit2 prefix; others reserved |
| 22 | 2 | `reserved` | 0 |
| 24 | 4 | `weight` | f32 priority weight |
| 28 | 4 | `priority` | u32 tie-break priority (higher first) |

Patterns are stored in ascending order of `(intent_str, act_str, move_str,
register_str, text_str)`. Duplicate tuples are invalid.

### 16.2 Aliases (section 82, 16 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `alias_str` | shorthand text |
| 4 | 4 | `intent_str` | target intent |
| 8 | 2 | `flags` | reserved, 0 |
| 10 | 2 | `reserved0` | 0 |
| 12 | 4 | `reserved1` | 0 |

Sorted by ascending `alias_str` bytes; aliases unique.

### 16.3 Pins (section 83, 32 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `id_str` | pin ID |
| 4 | 4 | `domain_str` | domain |
| 8 | 4 | `rule_str` | constraint/rule text |
| 12 | 4 | `flags` | bit0 hard, bit1 enabled; others reserved |
| 16 | 4 | `weight` | f32 weight |
| 20 | 4 | `hard` | 0 or 1; MUST match flags bit0 |
| 24 | 8 | `reserved` | 0 |

Sorted by ascending `id_str` bytes; IDs unique.

### 16.4 Cues (section 84, 24 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `kind_str` | cue kind (`definition`, `step`, `causal`, `imperative`, ...) |
| 4 | 4 | `text_str` | cue text |
| 8 | 4 | `support` | total occurrence count |
| 12 | 4 | `docs` | distinct document count |
| 16 | 4 | `flags` | reserved, 0 |
| 20 | 4 | `reserved` | 0 |

Sorted by ascending `(kind_str, text_str)`; the pair is unique.

---

## 17. Optional reasoning layer (sections 96–103)

All sections in this group are optional. When section 96 is present the
symbol graph sections 97 and 98 SHOULD be present; rules and type tables are
independently optional but their references MUST be valid.

### 17.1 Symbols (section 96, `SymbolRec`, 32 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 8 | `key` | 64-bit token hash for term symbols, else 0 |
| 8 | 4 | `name_str` | display string ID |
| 12 | 4 | `kind` | 0 unknown, 1 term, 2 doc, 3 entity, 4 function, 5 class, 6 include |
| 16 | 4 | `doc_id` | doc ID for doc/entity symbols, else `UINT32_MAX` |
| 20 | 4 | `line` | source line for code symbols, else 0 |
| 24 | 4 | `flags` | reserved, 0 |
| 28 | 4 | `reserved` | 0 |

Symbol ID 0 is reserved for "unknown"; if a `SymbolRec` at index 0 exists it
MUST be the all-zero unknown entry. IDs are referenced by edge destinations,
rules, and evidence links.

### 17.2 Symbol edges and CSR offsets (sections 97–98)

Section 97 is `u32[sym_count + 1]`: `off[0] = 0`, monotonically nondecreasing,
`off[sym_count] == section 98 count`. For symbol `s`, outgoing edges are
section 98 indices `[off[s], off[s+1])`.

Section 98 (`SymbolEdgeRec`, 16 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `dst` | destination symbol ID |
| 4 | 2 | `rel` | relation ID (0 none, 1 doc-term, 2 rule, 3 entity, 4 defines, 5 calls, 6 includes, 7 derives; 8..15 reserved) |
| 6 | 2 | `weight` | signed i16 edge weight |
| 8 | 8 | `reserved` | 0 |

Edges are sorted within each row by ascending `dst`; duplicate `(src,dst,rel)`
triples are invalid.

### 17.3 Rules (sections 99–100)

`RuleRec` (section 99, 24 bytes):

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `cond_off` | first condition index in section 100 |
| 4 | 2 | `cond_count` | number of conditions |
| 6 | 2 | `flags` | reserved, 0 |
| 8 | 4 | `concl` | conclusion symbol ID |
| 12 | 2 | `weight` | confidence 0..1000 |
| 14 | 2 | `rel` | relation ID produced by the rule |
| 16 | 8 | `reserved` | 0 |

Section 100 (`RuleConds`) is `u32[]`; the high bit `0x80000000` marks a
negated condition; the low 31 bits are a symbol ID. Condition slices for
rules MUST be non-overlapping and ordered by rule index, `cond_count >= 1`,
and all symbol IDs `< sym_count` when section 96 is present.

### 17.4 Evidence links (section 101, `EvidenceLinkRec`, 16 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `chunk_id` | chunk/document ID |
| 4 | 4 | `premise_sym` | premise symbol ID |
| 8 | 4 | `support_sym` | support symbol ID |
| 12 | 2 | `strength` | 0..1000 |
| 14 | 2 | `flags` | bit0 verified fact; others reserved |

### 17.5 Type schema (section 102, `TypeSchemaRec`, 32 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `name_str` | schema ID |
| 4 | 4 | `kind_str` | kind label |
| 8 | 4 | `range_str` | semantic range |
| 12 | 4 | `min_items` | minimum items |
| 16 | 4 | `max_items` | maximum items, 0 = unbounded |
| 20 | 4 | `flags` | bit0 require grounded, bit1 require cue, bit2 subject before cue, bit3 ordered, bit4 distinct evidence |
| 24 | 4 | `reserved0` | 0 |
| 28 | 4 | `reserved1` | 0 |

### 17.6 Intent seeds (section 103, `IntentSeedRec`, 16 bytes)

| off | size | field | meaning |
|---:|---:|---|---|
| 0 | 4 | `intent_str` | intent label string ID |
| 4 | 4 | `text_str` | seed phrase string ID |
| 8 | 4 | `embedding_tensor` | tensor ID holding an embedding row |
| 12 | 4 | `flags` | reserved, 0 |

The referenced tensor MUST have rank 2 with shape `[rows, dim]` and dtype
f32 or f16; a `row` index is not stored in v2.0 because each seed record
refers to a tensor with `rows == 1` (shape `[1, dim]`) or a shared table with
one row per seed only when every row is referenced exactly once. Writers
SHOULD emit one `[1, dim]` tensor per seed or one shared table with
`rows == number of seed records`; readers validate that the tensor exists and
that `dim > 0`.

---

## 18. Version negotiation

A reader opens a file as follows.

1. Read the first 8 bytes. If they equal `"QWANBIN\0"` or `"QWANB11\0"`, the
   file is legacy v1/v1.1. A v2-only reader MUST fail with a message naming
   the legacy version and pointing to the migration procedure; it MUST NOT
   misparse it as v2.
2. If magic is not `"QWBIN2\0\0"`, fail with `bad_magic`.
3. Read `version_major` and `version_minor`.
   - Strict mode (default): require `version_major == 2` and
     `version_minor <= 0`. Anything else fails with `unsupported_version`.
   - Forward-compatible mode: require `version_major == 2`; accept any minor
     if and only if:
     a. `flags` has no unknown set bit (section 3),
     b. every directory entry with an unknown section ID has `REQUIRED` clear
        and `COMPRESSED` clear,
     c. every entry with a known section ID has a `payload_version` the
        reader supports (v2.0 supports `1`; a newer minor may raise this,
        which requires rejecting if unsupported),
     d. no reserved field required by the known layout has a nonzero value
        in a way the reader does not understand.
     Otherwise fail with `unsupported_feature`.
   - A major version greater than 2 is never accepted by a v2 reader.
4. Writers MUST emit `version_major = 2`, `version_minor = 0`, and MUST NOT
   set reserved bits. A future minor version may add optional sections with
   IDs in reserved ranges and optional attributes but MUST NOT change the
   meaning or layout of existing sections at `payload_version = 1`.

Section ID and `payload_version` are negotiated independently: unknown
sections are skipped only when not `REQUIRED`, regardless of minor version.

---

## 19. Integrity verification algorithm

`validate(path)` / `open(path)` performs these checks in order. Failure
returns a stable error code and MUST NOT leave partially constructed objects.

1. **File size**: `file_size >= 128 + 64`; mmap succeeds; no read past end.
2. **Header**: magic, `header_size == 128`, `section_count <= 4096`,
   `checksum_alg == 1`, `directory_offset == 128`,
   `directory_size == section_count * 64`, `flags` known and bits 0 and 1
   set, `feature_bits` reserved bits zero, `first_section_offset` matches
   `align64(128 + directory_size)`, `file_size` and `footer_offset` sane.
3. **Header CRC32C** matches, with field zeroed.
4. **Footer**: footer offset = `file_size - 64`, size >= 64, magic, size
   field, copies of directory/file fields match header, `footer_crc32c`
   matches, `file_crc32c` matches CRC32C of `[0, footer_offset)`.
5. **Directory CRC32C** matches; parse every entry; check `id` uniqueness,
   known `kind` for known IDs (and nonzero kind), flags valid, payload
   version supported, `alignment` power of two >= 64, `offset` aligned to
   `max(64, alignment)`, `offset + size <= footer_offset` without overflow,
   no overlaps, no out-of-order offsets. Known required sections for the
   file's claimed feature groups are present when the group is present.
6. **Section checksums**: for every known required section, verify `crc32c`
   and `crc32` over the payload. Unknown optional sections are skipped.
7. **Strings**: header magic/version, offsets, sorted unique entries,
   `hash32`, offsets within `data_size`, non-overlap. Any string ID
   referenced later is checked against `count`.
8. **Meta**: record size, sorted unique keys, valid string IDs, valid value
   types and payload ranges.
9. **Tokenizer** (if present): config magic/version/flags, counts match
   section counts, fixed special IDs and byte range, vocab token constraints,
   merge rank ordering and result IDs, score count, `vocab_crc32c`, CRC of
   section 17, unique token byte strings.
10. **Tensors** (if present): header magic/version, descriptor size/count,
    dtype/rank/layout/quant combinations, dims nonzero, byte-size formula,
    64-byte alignment of data/scales/zero-points, containment and
    non-overlap inside section 33, `data_crc32c`, scale positivity, zero
    point ranges, tensor names unique.
11. **Graph** (if present): meta magic/version/flags, counts match section
    counts, node op codes valid, names unique and not colliding with tensor
    names, edge endpoints/slots valid, edges sorted and contiguous per node,
    arity matches op semantics, edges strictly forward (acyclic), attribute
    slices sorted/unique, attribute keys/values valid for each op, attribute
    blobs within section 52 and aligned, exactly one edge per input slot,
    graph has at least one `INPUT` and one `OUTPUT`, tensor references valid,
    dtype/shape/quant consistency via `neural-ir.md`.
12. **Index** (if present): config magic/version/flags, counts match
    sections, block size, `k1`/`b`/`avgdl` ranges, doc records valid content
    slices and CRCs, external IDs unique, doc map bijection and sort order,
    term sort order and hashes, postings/skip boundaries, every posting
    decoded exactly once (full validation mode) or structurally bounded
    (lazy mode), monotonic doc IDs, tf >= 1, term `doc_freq` and
    `posting_count` agree with decoded postings in full mode.
13. **Pattern/reasoning** sections when present: sorted orders, uniqueness,
    string IDs, symbol/rule references, CSR monotonicity and end offsets.
14. All referenced section IDs must exist; optional groups may be absent.

Error reporting: a stable machine code string plus a human message including
the section ID/offset when applicable. Error codes used by format tests:
`bad_magic`, `unsupported_version`, `unsupported_feature`, `truncated`,
`bad_header_crc`, `bad_footer`, `bad_file_crc`, `bad_directory_crc`,
`bad_section_crc`, `bad_section_bounds`, `section_overlap`,
`misaligned_section`, `duplicate_section`, `unknown_required_section`,
`bad_record_size`, `bad_string_id`, `bad_string_pool`, `bad_meta`,
`bad_tokenizer`, `bad_tensor`, `bad_quant`, `bad_graph`, `bad_attr`,
`bad_index`, `bad_postings`, `bad_docmap`, `bad_pattern`, `bad_reasoning`,
`overflow`, `limit_exceeded`.

---

## 20. Mmap layout and runtime access

A loader maps the entire file read-only with `mmap(PROT_READ, MAP_PRIVATE)`
(or an equivalent platform mapping). It then:

1. Builds a small in-memory `SectionView` table keyed by section ID containing
   `{file_offset, size, count, kind}`. This is metadata only, O(section_count).
2. Holds pointers to the header, directory, string pool, tokenizer config,
   tensor directory, graph meta/nodes/edges/attrs, index config/docs/terms
   and (if needed) doc map. It does not scan document content, posting
   payloads, tensor data, or edges beyond validation requirements.
3. For lazy mode, section CRCs are verified before the first accessor is
   returned; validation of internal ordering may be deferred per section
   except where random access depends on it (string table sortedness is
   checked on open because resolution assumes valid IDs; term sort order is
   checked before lookup).
4. All accessors return `std::string_view` / typed spans pointing into the
   mapping; no copies of string data, tensor data, postings, or graph tables
   are made at open. The only allocations are the section view table and
   per-query working state.
5. On close, the allocator-owned views are destroyed before `munmap`. No
   object may outlive the mapping.

Zero-copy rules are normative in section 9. The mmap base itself is page
aligned; `first_section_offset` and every section offset are at least
64-byte aligned, so fixed records can be accessed as aligned reads.

---

## 21. Size limits (v2.0)

| quantity | limit |
|---|---:|
| file size | `2^48 - 1` bytes (256 TiB) |
| section count | 4096 |
| section size | `2^46 - 1` bytes |
| section alignment | power of two, 64 <= alignment <= 2^20 |
| string pool entries | `2^24 - 1` |
| single string length | `2^24 - 1` bytes |
| tokenizer vocab size | `2^20` tokens |
| tokenizer merges | `2^20 - 1` |
| token max byte length | 4096 |
| tensor count | `2^24` |
| tensor rank | 8 |
| tensor elements | `2^48` |
| graph nodes | `2^24` |
| graph edges | `2^26` |
| node attributes | `2^16` per node |
| attribute array elements | `2^24` per attribute |
| meta records | `2^20` |
| documents | `2^28` |
| terms | `2^28` |
| postings per term | `2^32 - 1` |
| total postings | `2^36 - 1` |
| posting block size | 64 (1..64 allowed) |
| traversal depth in validation | no recursion; iterative checks |

Any count or byte size above a limit is a `limit_exceeded` error. Arithmetic
checks use overflow-safe helpers (`u64` add/mul with explicit bounds) before
trusting computed extents.

---

## 22. Worked byte-layout examples

### 22.1 Minimal two-section file

Sections: `Strings` (id 2) containing the four strings used by the example,
sorted by bytes: `0=""`, `1="2.0"`, `2="format.version"`, `3="hello"`; and
`Meta` (id 1) with one record `key_str=2` (`"format.version"`),
`value_type=4` (string), `value_a=1` (`"2.0"`).

`directory_offset = 128`, `directory_size = 2 * 64 = 128`,
`first_section_offset = align64(256) = 256`.

Strings payload size: header 40 + 4 entries * 16 = 104; `data_off =
align8(104) = 104`; data lengths `0 + 3 + 14 + 5 = 22` bytes; total
`104 + 22 = 126` bytes (`0x7E`). It is at file offset 256..381. Next section
starts at `align64(382) = 384`, with bytes 382..383 zero.

Meta payload: 1 record = 32 bytes at 384..415. Next free offset 416.

Footer: `footer_offset = align64(416) = 448`; bytes 416..447 are zero; footer
occupies 448..511; `file_size = 512`.

```text
0x0000  Header (128)
0x0080  Directory entry 0 (Strings at 0x100, size 126, count 4)
0x00C0  Directory entry 1 (Meta at 0x180, size 32, count 1)
0x0100  StringPoolHeader (40 bytes):
        51 53 54 52 | 01 00 | 00 00 | 04 00 00 00 | 00 00 00 00
        offsets_off = 40 (0x28), data_off = 104 (0x68), data_size = 22 (0x16)
0x0128  StringEntry[0]: off=0 len=0  hash=0
0x0138  StringEntry[1]: off=0 len=3  hash=CRC32C("2.0")
0x0148  StringEntry[2]: off=3 len=14 hash=CRC32C("format.version")
0x0158  StringEntry[3]: off=17 len=5 hash=CRC32C("hello")
0x0168  data: "2.0" 32 2E 30, "format.version" (14 bytes), "hello" 68 65 6C 6C 6F
0x017E  zero padding (2 bytes) to 0x0180
0x0180  MetaRec (32 bytes): key_str=2, value_type=4, value_a=1
0x01A0  zero padding to 0x01C0
0x01C0  Footer (64 bytes), file_size = 0x0200 = 512
```

Header bytes 0..15 for this file:

```text
51 57 42 49 4E 32 00 00   "QWBIN2\0\0"
02 00                     version_major = 2
00 00                     version_minor = 0
80 00 00 00               header_size = 128
02 00 00 00               section_count = 2
```

Footer bytes 0..15:

```text
51 57 46 54 52 32 00 00   "QWFTR2\0\0"
40 00 00 00               footer_size = 64
01 00 00 00               checksum_alg = 1
```

### 22.2 Directory entry example

Entry for Strings at offset `0x100`, size 126, count 4, kind 2, flags 0,
alignment 64, payload_version 1, CRC32C = `crc_c`, CRC32 = `crc_i`:

```text
02 00 00 00   id = 2
02 00         kind = Strings
00 00         flags = 0
00 01 00 00 00 00 00 00   offset = 0x100
7E 00 00 00 00 00 00 00   size = 126
04 00 00 00 00 00 00 00   count = 4
<crc_c LE>    crc32c
<crc_i LE>    crc32
40 00 00 00   alignment = 64
01 00 00 00   payload_version = 1
00 00 00 00 00 00 00 00   reserved0
00 00 00 00 00 00 00 00   reserved1
```

### 22.3 Varint examples

```text
00                      -> 0
7F                      -> 127
80 01                   -> 128
AC 02                   -> 300
80 80 01                -> 16384
FF FF FF FF FF FF FF FF FF 01 -> 18446744073709551615
01                      -> ivarint  -1
02                      -> ivarint  +1
7F                      -> ivarint  -64
80 01                   -> ivarint  +64
```

### 22.4 Tensor quantization and int4 packing

Tensor `w` dtype `i4`, shape `[2, 4]`, per-row (`quant_scheme = 2`,
`quant_axis = 0`), `scale_count = 2`, `zero_point_count = 2`. Data size =
`ceil(8/2) = 4` bytes. Suppose row 0 quantized values are `[3, -2, 7, -8]`
and row 1 values are `[0, 1, -1, 0]`:

```text
row 0, byte 0: low nibble 3 (0011) | high nibble -2 & 0xF = 0xE (1110) << 4
               = 0xE3
row 0, byte 1: low nibble 7 (0111) | high nibble -8 & 0xF = 0x8 << 4
               = 0x87
row 1, byte 2: low 0 | high 1 << 4 = 0x10
row 1, byte 3: low -1 & 0xF = 0xF | high 0 << 4 = 0x0F
data bytes: E3 87 10 0F
```

If row 0 has `scale = 0.5f`, `zero_point = 1`, then the element at linear
index 1 has `q = -2` and dequantizes to `(-2 - 1) * 0.5 = -1.5`. Row 0's two
scale and zero-point entries are stored little-endian f32 and i32 in section
33, aligned to 64 bytes each as required.

### 22.5 f16 example

`f16` value `1.0` is bytes `00 3C` (little-endian half `0x3C00`); `-2.0` is
`00 C0` (`0xC000`); `0.5` is `00 38` (`0x3800`). NaN must not be used as a
weight; readers may accept NaN in activations per `neural-ir.md` but weight
validation SHOULD reject NaN/Inf in constant tensors when the `finite` tensor
flag (bit 4, reserved for future use) is defined; in v2.0 constant tensor
values are not scanned, so producers MUST avoid non-finite constants.

### 22.6 Posting block example

A term with postings `(doc=10, tf=2), (doc=12, tf=1), (doc=20, tf=5)`, block
size 64, one block. Header: `first_doc=10`, `last_doc=20`, `count=3`,
`payload_bytes=5`. Payload: first tf `uvarint(2) = 02`; then delta 2, tf 1
(`02 01`); then delta 8, tf 5 (`08 05`). Bytes: `02 02 01 08 05` (5 bytes).
Block is 16 + 5 = 21 bytes, padded with 3 zero bytes to 24 bytes for the next
4-byte boundary. The skip entry has `first_doc=10`, `last_doc=20`,
`block_off = <offset of header>`, `count=3`, `payload_bytes=5`.

---

## 23. Writer determinism checklist

A deterministic writer MUST:

- assign string IDs by sorted byte order;
- sort tensor descriptors by name, and graph nodes by a deterministic
  structure order (topological, then name for independent nodes);
- sort edges by `(dst_node, dst_slot)`;
- sort attributes per node by key, and emit node attribute slices in node
  order;
- sort doc records by internal doc ID (external input order may define doc
  IDs, but the mapping is recorded in section 70);
- sort terms by `(hash, bytes)` and postings within each term by doc ID;
- sort patterns/aliases/pins/cues as specified;
- zero all padding and reserved fields;
- write section payloads in ascending section ID or a fixed canonical order;
  the directory MUST be sorted by ascending offset and entries written
  accordingly;
- compute every checksum after the section payload is final;
- compute `file_crc32c` last, after the footer fields except its own CRC are
  final, then set footer CRC.

Two builds from identical inputs and compiler version MUST produce identical
files (modulo `created_unix`, which is informational and MAY be set to 0 for
reproducible builds).

---

## 24. Compatibility with `neural-ir.md` and `tokenizer.md`

- Tensor dtype codes, op codes, attribute names, and model semantics are in
  `neural-ir.md`.
- Tokenizer algorithms, special token IDs, normalization, and training are in
  `tokenizer.md`.
- Legacy v1/v1.1 migration is in `migration-v1-to-v2.md`.
- The user-facing model authoring language that produces the section graph is
  in `model-spec-language.md`.

If any of those documents conflicts with this one on a byte layout, this
document wins for bytes; the other documents win for algorithm semantics.

