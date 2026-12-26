// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — streaming writer (A03).
//
// Contract and invariants
// -----------------------
// * A writer is started with begin() (in-memory file image) or begin_file()
//   (stream directly into a file, optionally via a temp file + rename).
// * Sections are added in STRICTLY ASCENDING section-ID order.  This makes the
//   on-disk directory deterministic: directory order == ascending offset ==
//   ascending ID, and identical inputs/configs produce byte-identical files.
// * Section payloads may be supplied in two ways:
//     - declare_section() + begin_section(id)/write_section_bytes()/end_section()
//       streams a payload without retaining it in memory;
//     - append_section() / helper methods buffer the payload until layout.
//   Buffered sections declared before a streamed section are flushed first.
//   All sections must be declared before the first begin_section() call.
// * Layout is fixed once payload writing starts:
//     directory_offset = 128
//     directory_size   = section_count * 64
//     first_section_offset = align64(128 + directory_size)
//     section offset   = align_up(previous_end, max(64, alignment))
//     footer_offset    = align64(last_section_end) (or first offset if empty)
//     file_size        = footer_offset + 64
//   Header and directory bytes are written at finalize() (fixed-point patch),
//   because directory_size depends on the final section count.
// * All gaps/padding are zero bytes; each section stores CRC32C and CRC32 over
//   exactly its payload bytes (never alignment padding).
// * Errors throw QbinException (documented codes); status() mirrors the last
//   error.  After an exception the writer should be reset() or discarded.
// * finalize() writes header, directory, footer, and validates the final
//   body/file checksums before committing an atomic rename for file targets.
// * The in-memory image is available via data() after finalize(); save_to_file()
//   writes that image atomically (temp file in the destination directory +
//   std::rename) unless atomic_replace is false.
//
// Self-check invariants (unit-style):
//   writer.begin(); declare/append sections in ascending IDs; finalize();
//   reader.open_memory(writer.data()) must succeed;
//   verify_bytes(writer.data()) must be ok();
//   re-running with identical inputs/config produces identical bytes.

#ifndef QWAN_QBIN_IO_WRITER_HPP
#define QWAN_QBIN_IO_WRITER_HPP

#include "qbin_io_compat.hpp"

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace qbin {
namespace io {

struct Version {
  uint16_t major = 2;
  uint16_t minor = 0;
};

// Informational header fields supplied via begin(header, version, flags).
struct HeaderParams {
  uint64_t created_unix = 0;  // 0 keeps deterministic output
  uint64_t feature_bits = 0;
  bool derive_feature_bits = true;
};

struct WriterConfig {
  uint16_t version_major = 2;
  uint16_t version_minor = 0;
  // Bits 0 (LE) and 1 (ZERO_COPY_CLEAN) are forced on. Bits 2/3 are
  // informational (STRICT_CHECKSUMS / DETERMINISTIC_BUILD). Bits 4..31 must
  // be zero and are rejected.
  uint32_t flags = kHeaderFlagsDefault;
  uint64_t created_unix = 0;
  uint64_t feature_bits = 0;
  bool derive_feature_bits = true;
};

struct SectionSpec {
  uint32_t id = 0;
  uint16_t kind = 0;  // 1..8; if 0 and id is a known v2.0 ID, inferred
  uint16_t flags = 0;  // only REQUIRED (bit 0) and BLOB (bit 1)
  uint32_t alignment = kMinSectionAlignment;  // power of two >= 64
  uint32_t payload_version = kPayloadVersionV2;
  uint64_t count = 0;
  // If not UINT64_MAX, the written payload size must match exactly.
  uint64_t expected_size = UINT64_MAX;
};

struct TensorBlob {
  ByteSpan data;
};

// Returns true if `id` is present in the v2.0 section ID table.
inline bool writer_is_known_id(uint32_t id) noexcept {
  return is_known_section_id(id);
}

class QbinWriter {
 public:
  QbinWriter();
  ~QbinWriter();
  QbinWriter(QbinWriter&&) noexcept;
  QbinWriter& operator=(QbinWriter&&) noexcept;
  QbinWriter(const QbinWriter&) = delete;
  QbinWriter& operator=(const QbinWriter&) = delete;

  // Start an in-memory build.
  void begin(const WriterConfig& config = {});
  // begin(header, version, flags): created_unix/feature_bits from HeaderParams;
  // version must be 2.0; flags follow the same rules as WriterConfig::flags.
  void begin(const HeaderParams& header, Version version, uint32_t flags);

  // Start a file build directly. When atomic_replace is true the writer
  // creates a temporary sibling file and renames it over `path` in finalize();
  // if finalize() is not reached the temp file is removed.
  void begin_file(const std::string& path, bool atomic_replace = true,
                  const WriterConfig& config = {});
  void begin_file(const std::string& path, bool atomic_replace,
                  const HeaderParams& header, Version version, uint32_t flags);

  // Declares a section whose payload will be streamed later with
  // begin_section(id)/write_section_bytes()/end_section().
  void declare_section(const SectionSpec& spec);

  // Declares a section and buffers its complete payload until layout/finalize.
  void append_section(const SectionSpec& spec, ByteSpan payload);

  // Convenience wrappers. These force flags |= BLOB and count = 0.
  void append_blob_section(const SectionSpec& spec, ByteSpan payload);
  // Builds the provisional deterministic StringPool payload: deduplicated,
  // bytewise-sorted strings with CRC32C hash32 entries.
  void append_string_section(const SectionSpec& spec,
                             const std::vector<std::string>& strings);
  // Packs tensor blobs at 64-byte-aligned offsets relative to section start
  // (section start is 64-byte aligned, so each element is file-aligned too).
  // Returns the relative payload offsets of the tensor blobs.
  std::vector<uint64_t> append_tensor_section(
      const SectionSpec& spec, const std::vector<TensorBlob>& tensors);

  // Streaming payload writing. All declarations must already be done.
  void begin_section(uint32_t id);
  void write_section_bytes(ByteSpan bytes);
  void end_section();

  // Writes header + directory + footer, pads gaps with zeros, verifies
  // checksums, and commits the target. After finalize() the writer is done.
  void finalize();

  bool finalized() const noexcept;
  bool started() const noexcept;
  const Status& status() const noexcept;

  // Complete file image; valid only for an in-memory target after finalize().
  ByteSpan data() const;

  // Writes the finalized in-memory image to `path`. Throws InvalidState if
  // the writer is not finalized or is a direct file target.
  void save_to_file(const std::string& path, bool atomic_replace = true) const;

  // Aborts any in-progress target (removing a temp file) and clears state.
  void reset();

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

}  // namespace io
}  // namespace qbin

#endif  // QWAN_QBIN_IO_WRITER_HPP
