# A02 — qbin Format Core Report

Status: implemented against `docs/spec/qbin-v2.md` (normative v2.0). No
compile/build/test/check commands were run (swarm rule). C++17, standard
library only.

## Authority note

The task brief mentioned a 64-byte `"QBN2"` header. The published normative
spec (`docs/spec/qbin-v2.md`) defines a **128-byte header with magic
`"QWBIN2\0\0"`**, a 64-byte directory entry and a 64-byte footer with end
magic `"QEND2\0\0\0"`. The spec is the single source of truth, so this module
implements the spec layout. There is no `"QBN2"` variant.

## Shipped files

Headers (`include/qbin/`):

| file | contents |
|---|---|
| `status.hpp` | `ErrorCode`, `Status` (shared error/result type; `status.ok()`, `status.message`) |
| `format.hpp` | constants/magics, header/footer/section-entry structs with exact `static_assert` sizes/offsets, endian read/write helpers, overflow-safe `checked_add/checked_mul`, `is_power_of_two`, `align_up`, `align64`, `ByteView` bounds-checked view/slice, header/footer/entry parse+serialize declarations, `make_header()`, `make_footer()` |
| `version.hpp` | `Version {u16 major, minor}`, `kQbinVersion = {2,0}`, header flag + feature bits, `parse_version`, `format_version`, `compare_version`, ordering operators, `version_compatible`, `negotiate_version`, `validate_header_flags` |
| `crc.hpp` | incremental `Crc32c` / `Crc32` classes (`reset`, `update`, `update_byte`, `value`/`finalize`) and one-shot `crc32c` / `crc32` with chainable `initial_crc` |
| `varint.hpp` | canonical uvarint, ZigZag `ivarint` (spec form), plain `sleb128`, length-prefixed strings (zero-copy view + owned copy) |
| `mmap.hpp` | move-only `MmapFile` RAII read-only mapping with `open`, `close`, `size`, `empty`, `data`, `view() -> ByteView`, bounds-checked `slice`, `is_mapped` |
| `section.hpp` | `SectionKind`, `section_kind::*`, `section_id::*` (all v2.0 IDs), `section_flags::*`, id/kind/name helpers, `validate_header`, `validate_footer`, `validate_directory`, `verify_section_checksum(s)`, `section_payload`, `find_section`, `ParsedFile`, `validate_file` |

Sources (`src/qbin/format/`):

| file | contents |
|---|---|
| `crc.cpp` | constexpr-generated Castagnoli / IEEE tables, incremental + one-shot |
| `varint.cpp` | encode/decode with canonicality, truncation, 10-byte and u64/i64 overflow checks; length-prefixed strings |
| `version.cpp` | parse/format/compare/negotiate/flag validation |
| `mmap.cpp` | POSIX `open`/`fstat`/`mmap`/`munmap`/`close`; empty-file handled without `mmap`; non-POSIX read-into-vector fallback |
| `format.cpp` | explicit little-endian header/footer/entry/directory serialization + parsing (endianness-independent, not raw struct dumps); CRC recomputation; `make_header`/`make_footer` |
| `section.cpp` | header/footer/directory/section/file validation and checksums |

## Binary layout implemented (spec sections 2–7)

- File: `Header(128)` | `directory(section_count * 64)` | aligned section
  payloads (align >= 64, zero-filled gaps) | `Footer(64)`; `file_size ==
  footer_offset + 64`.
- Header fields exactly at spec offsets: magic 0, version_major 8,
  version_minor 10, header_size 12, section_count 16, flags 20, checksum_alg
  24, header_crc32c 28, directory_offset 32, directory_size 40,
  directory_crc32c 48, reserved0 52, file_size 56, footer_offset 64,
  created_unix 72, feature_bits 80, first_section_offset 88, reserved1..4
  96..120. `header_crc32c` is CRC32C over 128 bytes with field 28 zeroed.
- SectionEntry fields exactly at spec offsets: id 0, kind 4, flags 6,
  offset 8, size 16, count 24, crc32c 32, crc32 36, alignment 40,
  payload_version 44, reserved0 48, reserved1 56.
- Footer fields exactly at spec offsets: magic 0, footer_size 8, checksum_alg
  12, directory_offset 16, directory_size 24, directory_crc32c 32,
  footer_crc32c 36, file_size 40, file_crc32c 48, reserved 52, end_magic 56.
- Section kinds 1..8: Metadata, Strings, Tokenizer, Tensors, Graph, Index,
  Patterns, Reasoning. (Spec has no custom kind; unknown/reserved IDs are
  accepted only when `REQUIRED` is clear, per spec.)
- All v2.0 IDs 1,2,16–19,32–33,48–52,64–70,80,82–84,96–103 are defined in
  `section.hpp` and mapped to their expected kind/name.
- Flags: header bits 0..3 (`LE`, `ZERO_COPY_CLEAN` required; strict-checksum
  and deterministic-build informational); section bits 0..1 (`REQUIRED`,
  `BLOB`), bits 2..15 rejected if set.

## Validation behavior

`validate_header` checks magic, version compatibility with 2.0, header_size
128, section_count <= 4096, required/unknown flag bits, checksum_alg 1,
header CRC32C, directory offset/size, `first_section_offset ==
align64(128 + directory_size)` (overflow-checked), `file_size ==
footer_offset + 64`, footer not before first section/directory. Reserved
fields are ignored on read as required by spec section 1.

`validate_footer` checks magics/end magic, footer_size 64, checksum_alg 1,
field copies of header, and footer CRC32C.

`validate_directory` checks directory CRC32C, entry reserved/compressed flags,
kind validity, known ID↔kind agreement, unknown REQUIRED rejection, unique
IDs, payload_version == 1, power-of-two alignment >= 64, offset alignment,
offset inside `[first_section_offset, footer_offset)`, payload in bounds,
non-overlap, ascending offsets, zero padding between payloads and before
footer, and `footer_offset == align64(last_section_end)`. `validate_file`
additionally checks exact file size, directory, file CRC32C over
`[0, footer_offset)`, and every section's CRC32C + CRC32.

Overflow-safe arithmetic is used for all size/count/offset combinations
(`checked_add`, `checked_mul`, `align_up`). `parse_directory` rejects
`count*64` overflow/truncation.

## Notes for consumers

- **A03 (writer/reader):** Use `make_header()` / `make_footer()`, fill
  `created_unix`, `section_count`, `directory_size`, `directory_crc32c`,
  `feature_bits`, `file_size`, `footer_offset`, `first_section_offset`, and
  per-section `crc32c`/`crc32` (via `crc32c`/`crc32`). Call
  `serialize_header`/`serialize_section_entry`/`serialize_footer` (they
  recompute the header/footer CRC fields). For reading use
  `MmapFile::open` + `validate_file(file.view(), parsed)` (or lazy mode with
  `verify_checksums=false` then `verify_section_checksums` per section).
  `serialize_directory` does not compute CRCs.
- **A05 / A06 (tensors/graph):** Payloads are exposed as `ByteView`;
  `section_payload(file, entry, out)` gives a bounds-checked view without
  checksum work. Use `read_le16/32/64`, `read_le_i*`, `read_le_f32/f64` for
  unaligned reads. Tables are little-endian; do not reinterpret on big-endian.
- **A10 (backend):** Section IDs/kinds and flags are in `section.hpp`; build
  sections in memory then write atomically through A03. `created_unix` is
  informational; keep IDs and ordering deterministic. Tensor data section is
  33, graph sections 48–52.
- **A14 (loader/scheduler):** `validate_file` performs full structural and
  checksum validation; for lazy validation validate header + footer +
  directory first, then verify a section before exposing it. `MmapFile` is
  move-only and keeps the mapping alive; `ByteView` is non-owning.
- **Count vs layout:** core validation checks structural rules only. Fixed
  record-size/count consistency for a specific section (e.g. `count ==
  (size - header)/record_size`) must be enforced by the section owner
  (A04/A05/A06/A07) because record layouts are defined outside this spec
  file. Unknown non-required sections are skipped.
- **Reserved fields:** written zero by serializers; readers ignore them per
  spec section 1 (except flags/feature bits which have explicit reject rules).
