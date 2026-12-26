# A03 Report — Qbin v2 Writer + Reader + Verify + Section Stream

Status: implemented under `src/qbin/io/`. Per swarm rules no compile, build,
test, check, lint, or git command was run in this pass.

## Files

| File | Role |
|---|---|
| `src/qbin/io/qbin_io_compat.hpp` | Internal compatibility view of the qbin v2 format core: constants, `Span<T>`, `Status`/`ErrorCode`/`QbinException`, CRC32C/CRC32, canonical LEB128/ZigZag varints, LE load/store, alignment helpers, UTF-8 validator, header/footer/directory entry encode/decode, section ID/kind tables, provisional StringPool structures. |
| `src/qbin/io/section_stream.hpp/.cpp` | `StreamLimits`, `SectionWriter` (bounded payload builder with LE primitives, varints, bytes, length-prefixed strings, arrays, alignment, patching), `SectionCursor` (bounds/limit-checked zero-copy reader with identical primitives). |
| `src/qbin/io/writer.hpp/.cpp` | Streaming `QbinWriter` (memory or file target, atomic temp+rename), declaration/streaming/buffered section APIs, blob/string/tensor helpers, deterministic ascending-ID layout, zero gaps, section CRCs, header/directory/footer finalization. |
| `src/qbin/io/reader.hpp/.cpp` | Random-access `QbinReader` over memory span, moved vector, or file (POSIX `mmap` with buffered fallback); structural + CRC validation on open, optional lazy section checks, zero-copy spans, typed views, cursors, version negotiation hook, section iteration. |
| `src/qbin/io/verify.hpp/.cpp` | Non-throwing full integrity verification returning structured `VerifyReport`/`Diagnostic` (header, directory, gaps, section CRC32C+CRC32, footer/file CRC, optional provisional StringPool hash/UTF-8). |

`include/qbin/` was absent when authored, so no public `qbin/*.hpp` header was
modified or included. All primitives live in `namespace qbin::io` (namespaced
away from A02's future `qbin::*` symbols). When A02's `include/qbin/format.hpp`,
`varint.hpp`, and `crc.hpp` land, `qbin_io_compat.hpp` can be redirected to
include/alias them without changing on-disk bytes or the public A03 API.

## On-disk behavior (matches `docs/spec/qbin-v2.md`)

- Header 128 B at 0, magic `QWBIN2\0\0`, version `2.0`, `header_size=128`,
  `directory_offset=128`, `directory_size=count*64`, `first_section_offset =
  align64(128 + directory_size)`, `footer_offset = align64(last_section_end)`
  (or `first_section_offset` if empty), `file_size = footer_offset + 64`.
- Directory entries are 64 B, sorted by ascending offset; the writer emits
  sections in **strictly ascending section ID order**, so directory order,
  offset order, and ID order coincide (deterministic output).
- Section placement: `offset = align_up(previous_end, max(64, entry.alignment))`.
  All gaps/padding are written as explicit zero bytes; section CRCs are over
  exactly `entry.size` payload bytes.
- `header_crc32c` covers bytes 0..127 with bytes 28..31 zeroed;
  `directory_crc32c` covers directory bytes; `footer_crc32c` covers footer
  bytes with bytes 36..39 zeroed; `file_crc32c` covers `[0, footer_offset)`.
- CRC32C test vector implementation follows reflected polynomial `0x82F63B78`;
  CRC32 follows `0xEDB88320` (table-driven, same results as spec bitwise).
- Varints are canonical LEB128: <=10 bytes, shortest form, 10th byte <=1,
  overlong/overflow/truncated rejected.
- Multi-byte integers are little-endian on disk; typed views reject big-endian
  hosts unless `sizeof(T)==1`.

## API summary

### Writer (`writer.hpp`)

```cpp
QbinWriter w;
w.begin();                                  // memory target (default config)
// or: w.begin(HeaderParams{created_unix, feature_bits, derive}, Version{2,0}, flags);
// or: w.begin_file(path, /*atomic_replace=*/true, config);

SectionSpec s; s.id = 1; s.kind = 1; s.count = /*records*/;
s.flags = 0; s.alignment = 64; s.payload_version = 1;

// Buffered (declare + payload at once):
w.append_section(s, bytes);
w.append_blob_section(blob_spec, bytes);           // forces flags|=BLOB, count=0
w.append_string_section(string_spec, strings);     // deterministic string pool
auto offsets = w.append_tensor_section(tensor_spec, {{span1}, {span2}});

// Streaming (all declarations/append_sections first, ascending IDs):
w.declare_section(stream_spec);             // in ascending ID order
w.begin_section(id);
w.write_section_bytes(chunk);               // repeatable
w.end_section();

w.finalize();
ByteSpan image = w.data();                  // memory target only
w.save_to_file(path, /*atomic_replace=*/true); // memory image -> file
// file target already committed (temp+rename when atomic_replace=true)
```

- `SectionSpec::kind == 0` is inferred from a known v2.0 section ID; known IDs
  must use the spec's expected kind. Unknown kinds, invalid alignment
  (not power of two or <64), bad flags, reserved IDs 0, duplicate/decreasing IDs,
  >4096 sections, version != 2.0, unknown header flag bits, or reserved
  feature bits throw `QbinException` with a specific `ErrorCode`.
- `expected_size` (if not `UINT64_MAX`) is enforced for buffered and streamed
  sections.
- `append_string_section` emits the provisional deterministic layout below;
  `append_tensor_section` places each tensor blob at a 64-byte-aligned relative
  offset (section start is 64-aligned, so absolute offsets are 64-aligned) and
  returns those relative offsets.
- `finalize()` writes the directory/header fixed-point after layout is final,
  fills gaps with zeros, computes directory/footer/file CRCs, commits the file
  (atomic rename when requested), and verifies the in-memory/file CRC pass.
- `status()` mirrors the last error; after an exception the writer should be
  `reset()` or discarded. `reset()` aborts an in-progress file temp and clears.
- Helpers force `count=0` and `flags|=BLOB`; generic `append_section` preserves
  caller `count` for record-table sections.

### Reader (`reader.hpp`)

```cpp
ReaderOptions o;                    // verify_on_open=true, lazy_section_checks=false
QbinReader r = QbinReader::open_file(path, o);
// or open_memory(ByteSpan) (caller keeps bytes alive) / open_owned_memory(vector)

const Header& h = r.header();
for (const SectionEntry& e : r.sections()) { /* e.id, e.kind, e.offset, ... */ }
const SectionEntry* e = r.find_section(id);         // nullptr if absent
const SectionEntry* ek = r.find_section(id, kind);  // kind must match
const SectionEntry& req = r.get_section(id);       // throws NotFound
ByteSpan payload = r.section_payload(id);          // zero-copy; verifies CRC if lazy
SectionCursor cur = r.open_section(id, limits);    // bounds/limit-checked cursor
auto recs = r.typed_view<Record>(id);              // trivially-copyable, aligned
auto recs2 = r.typed_view<Record>(id, kind, offset, count);
ByteSpan raw = r.read_bytes(file_offset, length);  // absolute bounds-checked
```

- `open_*` runs `verify_bytes` structural checks always; by default also all
  section CRC32C/CRC32 and `file_crc32c`. With `lazy_section_checks=true` or
  `verify_on_open=false`, section CRCs and file CRC are deferred until
  `section_payload`/`typed_view`/`open_section` or `verify_all_sections()`.
  `fully_verified()` is true only after all sections and the file CRC have been
  checked. A mismatch throws `QbinException(ChecksumMismatch)` before bytes are
  exposed.
- Version negotiation: default accepts major=2, minor<=`ReaderOptions::max_minor`
  (default 0). Set `ReaderOptions::negotiate` to a `VersionNegotiator`
  (`bool(const VersionInfo&, std::string* reason)`) to accept/veto versions.
- Accessors are immutable after open and safe for concurrent reads; lazy CRC
  state is mutex-protected.
- `typed_view<T>` checks trivially-copyable, natural alignment of the absolute
  pointer, overflow, exact byte count, and little-endian host.
- File backing uses `mmap(PROT_READ, MAP_PRIVATE)` on POSIX; any failure falls
  back to buffered read. Reader never writes the mapping.

### Verification (`verify.hpp`)

`verify_bytes(ByteSpan, options)`, `verify_file(path, options)`,
`verify_reader(reader, options)` return `VerifyReport` without throwing for
format problems (I/O is reported as diagnostics):

- `report.ok()` (no Error diagnostics), `first_error()`, `first_warning()`,
  `error_count()`, `warning_count()`, `summary()`.
- `Diagnostic { severity, code, field, message, offset, section_id,
  section_index }` for programmatic handling. Info/Warning/Error severities.
- Checks: header magic/version/fields/flags/feature bits/CRC, directory
  bounds/CRC/entry kind/flags/alignment/payload_version/unique IDs/sorted
  offsets/overlap/known-ID-kind agreement/REQUIRED unknown policy, zero gaps
  (directory tail, inter-section, tail to footer), every section CRC32C and
  CRC32, footer magic/size/copies/end magic/footer CRC, `file_crc32c` over
  `[0, footer_offset)`, and optional provisional StringPool layout/hash/UTF-8.
- `VerifyOptions` lets callers disable section/file CRC checks, gap checks,
  string-pool checks, or set a version negotiator / strict StringPool policy.

### Section stream (`section_stream.hpp`)

- `StreamLimits { max_bytes (16 GiB), max_string_bytes (64 MiB),
  max_array_count (256 M), max_varint_bytes (10) }`; all configurable per
  cursor/writer. Violations throw `LimitExceeded`; out-of-range reads throw
  `BoundsError`; non-canonical varints throw `MalformedFile`.
- `SectionWriter`: `write_u8/i8/u16/i16/u32/i32/u64/i64/f32/f64/bool`,
  `write_uvarint/write_svarint`, `write_bytes`, `write_string(_utf8)`,
  `write_length_prefixed`, `write_array<T>`, `align_to`, `patch_u32/u64`,
  `truncate`, `take`, `bytes`.
- `SectionCursor`: matching `read_*`, `read_bytes` (zero-copy), `read_string_view`
  / `read_string` (UTF-8 checked by default), `read_array<T>` (decodes safely),
  `read_view_array<T>` (aligned LE zero-copy), `seek/skip/require_end/
  skip_alignment`, `peek_u8`.
- String wire format in section stream is `uvarint byte_length` + raw bytes
  (no NUL); callers needing fixed-width strings can use primitives/arrays.

## Provisional StringPool layout (assumption to reconcile with A02/A04)

The spec excerpt names `StringPoolHeader + entries + data` for section 2
without field offsets. `append_string_section` and verifier use this
self-describing provisional layout, marked magic `"QSTR"`:

- Header 32 B: `u32 magic=0x52545351`, `u32 count`, `u32 entry_size=16`,
  `u32 flags=0`, `u64 data_offset=align64(32+count*16)` (relative to section
  start), `u64 data_size`.
- Entry 16 B: `u32 offset` (relative to data_offset), `u32 length`,
  `u32 hash32` (CRC32C of bytes), `u32 reserved=0`.
- Data: strings sorted bytewise lexicographically, deduplicated, concatenated
  without NULs. Padding to `data_offset` is zero.
- Verifier emits a Warning (or Error when `strict_string_pool_layout=true`)
  for an unrecognized section 2 magic, so another canonical pool layout can be
  introduced later without breaking generic verification.

## Integration notes

- **A04 (index), A05 (tensors), A06 (graph):** Append sections in ascending ID
  order using `SectionSpec{id, kind, flags, alignment, payload_version, count}`.
  Set `count` for record tables (generic `append_section` preserves it);
  blob-like helpers force `count=0`, `BLOB` flag. Use `SectionWriter`/`QbinWriter`
  streaming for large payloads. Readers get zero-copy `section_payload()` +
  `SectionCursor`/`typed_view<T>()`; record/layout-specific consistency checks
  beyond generic section rules are not in this module because per-section
  record layouts are outside the format spec excerpt available to A03. Use the
  provisional string helper only if no A02-canonical pool is adopted.
- **A10 (backend):** Use `QbinReader::open_file()` (mmap) + `typed_view<T>` for
  aligned fixed records, `open_section()` for streaming decode, and
  `SectionCursor::read_view_array<T>` only on little-endian hosts. Catch
  `QbinException` and branch on `code()`. Version acceptance can be customized
  via `ReaderOptions::negotiate`.
- **A14 (loader/scheduler):** Open once with `open_file`; validate with
  `verify_all_sections()` (or default open verification) before scheduling;
  `section_payload()` spans remain valid for the reader lifetime; pass
  `ReaderOptions::lazy_section_checks=true` for faster startup if sections are
  only verified when consumed. Writers targeting a final path should use
  `begin_file(path, true, cfg)` and end with `finalize()` for atomic
  temp+rename publication; on error call `reset()`/destroy to remove temp files.
  `save_to_file(path, true)` does the same for in-memory builds.
- **Build:** all four `.cpp` files live under `src/qbin/io/` and are picked up by
  the existing `src/qbin/*.cpp` wildcard in root Makefile/CMake. No new deps;
  only C++17 stdlib plus POSIX `mmap` guarded by platform macro with buffered
  fallback.

## Assumptions / open items

1. A02 `include/qbin/*.hpp` was absent; `qbin_io_compat.hpp` is the internal
   compat view. Reconcile/alias with A02 later (namespace `qbin::io` avoids
   symbol collisions; on-disk layout already follows the spec).
2. Spec excerpt defines format core (layout/checksums/varints/directory only);
   per-section record schemas (MetaRec, TensorDesc, Graph*, StringPoolHeader
   fields, etc.) were not present, so A03 validates generic format invariants
   and exposes generic typed views/cursors; A04–A06/A02 own those record
   layouts and any count/layout-specific validation.
3. Section writer layout order is ascending ID (deterministic). Sections must
   be declared/appended before streaming begins; callers wanting arbitrary
   order must sort by ID first.
4. `created_unix` defaults to 0 for byte-identical deterministic builds;
   callers may set a timestamp explicitly when desired.
5. Provisional `"QSTR"` StringPool layout is documented above and isolated to
   the helper/optional verifier; no other module is forced to use it.
6. Atomic publish uses `std::rename` on a sibling temp file (POSIX-atomic);
   non-atomic mode writes directly to the destination path. No `fsync` is
   performed (not required by the format; callers needing durability can
   fsync externally).
