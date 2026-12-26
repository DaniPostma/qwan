// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — random-access reader (A03).
//
// Contract and invariants
// -----------------------
// * A reader is immutable after open.  Read-only accessors are safe to call
//   from multiple threads concurrently; lazy per-section CRC verification is
//   serialized internally.
// * Opening ALWAYS performs structural validation (header magic/fields/CRC,
//   directory CRC/order/alignment/overlap/bounds/required-ID policy, zero
//   gaps, footer magic/copies/footer CRC).  By default it also verifies every
//   section's CRC32C/CRC32 and the file CRC before returning.
// * With ReaderOptions::lazy_section_checks (or verify_on_open == false),
//   section body CRCs and file_crc32c are deferred: section_payload(),
//   section_span(), open_section(), typed_view(), and verify_all_sections()
//   verify the addressed section before exposing its bytes.  A checksum
//   mismatch is a hard QbinException(ChecksumMismatch).
// * Sections are addressed by numeric id (and optionally checked against
//   kind).  section_payload() returns a zero-copy span into the mapping /
//   buffer; returned spans are valid for the lifetime of the reader.
// * typed_view<T>() enforces trivially-copyable T, natural alignment, size
//   multiple, and little-endian host for sizeof(T) > 1.  Records parsed via
//   the typed view alias on-disk bytes (read-only; do not write).
// * raw_bytes() is a low-level whole-image view for verification/debugging;
//   section_payload()/open_section()/typed_view() are the CRC-enforcing
//   content accessors.
// * File sources use POSIX mmap when available and fall back to buffered
//   reading; memory sources borrow the caller's span (or own a moved vector).
//   The reader never writes to the mapped file.
// * Errors throw QbinException with a documented ErrorCode.  Unknown section
//   IDs with REQUIRED clear are skipped by the directory but remain findable
//   via find_section()/sections() if present; IDs with REQUIRED set are
//   rejected at open unless the version negotiator accepts a future format.
//
// Self-check invariants (unit-style):
//   open memory span; header().version_major == 2; entries sorted by offset;
//   for each entry: section_payload(id).size() == entry.size;
//   typed_view<uint32_t>(id) throws AlignmentError on misaligned byte_offset;
//   verify_reader(reader).ok() is true.

#ifndef QWAN_QBIN_IO_READER_HPP
#define QWAN_QBIN_IO_READER_HPP

#include "qbin_io_compat.hpp"
#include "section_stream.hpp"
#include "verify.hpp"

#include <cstdint>
#include <memory>
#include <string>
#include <type_traits>
#include <vector>

namespace qbin {
namespace io {

struct ReaderOptions {
  // Verify header, directory, footer, all section CRCs and file_crc32c on
  // open.  Setting lazy_section_checks=true or verify_on_open=false defers
  // section body CRCs / file CRC to first access or verify_all_sections().
  bool verify_on_open = true;
  bool lazy_section_checks = false;
  bool check_gaps_zero = true;
  // Optional provisional "QSTR" string-pool checks (warning unless strict).
  bool check_string_pool = false;
  bool strict_string_pool_layout = false;
  // Version negotiation: if negotiate is set it decides acceptance of
  // (major, minor); otherwise major must be 2 and minor <= max_minor.
  uint16_t max_minor = 0;
  VersionNegotiator negotiate;
};

class QbinReader {
 public:
  using const_iterator = std::vector<SectionEntry>::const_iterator;

  QbinReader();
  ~QbinReader();
  QbinReader(QbinReader&&) noexcept;
  QbinReader& operator=(QbinReader&&) noexcept;
  QbinReader(const QbinReader&) = delete;
  QbinReader& operator=(const QbinReader&) = delete;

  // Non-owning memory view: `data` must outlive the reader.
  static QbinReader open_memory(ByteSpan data,
                                const ReaderOptions& options = {});
  // Owning memory view (moves `data` into the reader).
  static QbinReader open_owned_memory(std::vector<uint8_t> data,
                                      const ReaderOptions& options = {});
  // File view: mmap when available, otherwise buffered into memory.
  static QbinReader open_file(const std::string& path,
                              const ReaderOptions& options = {});

  bool is_open() const noexcept;
  const Header& header() const;
  uint16_t version_major() const;
  uint16_t version_minor() const;
  uint16_t negotiated_minor() const noexcept;

  ByteSpan raw_bytes() const noexcept;  // low-level full image (verification/debug)
  uint64_t file_size() const noexcept;
  uint32_t section_count() const noexcept;

  // Directory iteration in ascending payload-offset order (== writer's
  // ascending-ID order).  Also available via begin()/end().
  Span<const SectionEntry> sections() const;
  const_iterator begin() const;
  const_iterator end() const;

  // Lookup by id (and optionally verify kind).  find_* return nullptr when
  // absent or kind mismatched; get_* throw QbinException(NotFound).
  const SectionEntry* find_section(uint32_t id) const noexcept;
  const SectionEntry* find_section(uint32_t id, uint16_t kind) const noexcept;
  bool has_section(uint32_t id) const noexcept;
  const SectionEntry& get_section(uint32_t id) const;
  const SectionEntry& get_section(uint32_t id, uint16_t kind) const;

  // Zero-copy payload span; verifies the section's CRC32C/CRC32 first when
  // lazy checks are enabled.  Throws NotFound / ChecksumMismatch.
  ByteSpan section_payload(uint32_t id) const;
  ByteSpan section_payload(uint32_t id, uint16_t kind) const;

  // Convenience aliases for section_payload().
  ByteSpan section_span(uint32_t id) const { return section_payload(id); }
  ByteSpan section_span(uint32_t id, uint16_t kind) const {
    return section_payload(id, kind);
  }

  // Opens a bounds-checked streaming cursor over a section payload.
  SectionCursor open_section(uint32_t id,
                             const StreamLimits& limits = {}) const;
  SectionCursor open_section(uint32_t id, uint16_t kind,
                             const StreamLimits& limits = {}) const;

  // Bounds-checked absolute file read (no copy).  Does not require a section.
  ByteSpan read_bytes(uint64_t file_offset, uint64_t length) const;

  // Zero-copy typed record/array view over a section payload.  `byte_offset`
  // is relative to the section start.  If `count == UINT64_MAX`, the remaining
  // payload must be an exact multiple of sizeof(T).  Throws AlignmentError,
  // BoundsError, ChecksumMismatch, UnsupportedVersion (big-endian host).
  template <typename T>
  Span<const T> typed_view(uint32_t id, uint64_t byte_offset = 0,
                           uint64_t count = UINT64_MAX) const {
    return typed_view_impl<T>(section_payload(id), byte_offset, count);
  }
  template <typename T>
  Span<const T> typed_view(uint32_t id, uint16_t kind,
                           uint64_t byte_offset = 0,
                           uint64_t count = UINT64_MAX) const {
    return typed_view_impl<T>(section_payload(id, kind), byte_offset, count);
  }

  // Verifies all section CRCs and file_crc32c (idempotent; used for lazy
  // readers before declaring the file fully validated).
  void verify_all_sections() const;
  bool fully_verified() const noexcept;

 private:
  struct Impl;
  explicit QbinReader(std::unique_ptr<Impl> impl);

  template <typename T>
  static Span<const T> typed_view_impl(ByteSpan payload, uint64_t byte_offset,
                                       uint64_t count) {
    static_assert(std::is_trivially_copyable<T>::value,
                  "typed_view requires a trivially copyable type");
    if (sizeof(T) > 1 && !host_is_little_endian()) {
      fail(ErrorCode::UnsupportedVersion,
           "typed_view on big-endian host requires explicit swapping");
    }
    if (byte_offset > static_cast<uint64_t>(payload.size())) {
      fail(ErrorCode::BoundsError, "typed_view byte_offset beyond section");
    }
    const uint64_t remaining =
        static_cast<uint64_t>(payload.size()) - byte_offset;
    const uint8_t* ptr = payload.data() + static_cast<std::size_t>(byte_offset);
    if (alignof(T) > 1 &&
        (reinterpret_cast<std::uintptr_t>(ptr) % alignof(T)) != 0) {
      fail(ErrorCode::AlignmentError,
           "typed_view pointer is not naturally aligned for T");
    }
    uint64_t actual_count = 0;
    if (count == std::numeric_limits<uint64_t>::max()) {
      if (remaining % sizeof(T) != 0) {
        fail(ErrorCode::BoundsError,
             "typed_view remaining bytes are not a multiple of sizeof(T)");
      }
      actual_count = remaining / sizeof(T);
    } else {
      const uint64_t bytes =
          checked_mul_u64(count, sizeof(T), ErrorCode::BoundsError,
                          "typed_view byte length");
      if (bytes > remaining) {
        fail(ErrorCode::BoundsError, "typed_view range exceeds section");
      }
      actual_count = count;
    }
    if (actual_count >
        static_cast<uint64_t>(std::numeric_limits<std::size_t>::max())) {
      fail(ErrorCode::LimitExceeded, "typed_view count exceeds size_t");
    }
    return Span<const T>(reinterpret_cast<const T*>(ptr),
                         static_cast<std::size_t>(actual_count));
  }

  std::unique_ptr<Impl> impl_;
};

}  // namespace io
}  // namespace qbin

#endif  // QWAN_QBIN_IO_READER_HPP
