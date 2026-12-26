// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — full integrity verification implementation (A03).

#include "verify.hpp"

#include "reader.hpp"

#include <algorithm>
#include <cstring>
#include <fstream>
#include <limits>
#include <new>
#include <string>
#include <unordered_set>
#include <utility>
#include <vector>

namespace qbin {
namespace io {
namespace {

Diagnostic make_diag(DiagnosticSeverity severity, ErrorCode code,
                     std::string field, std::string message,
                     uint64_t offset = UINT64_MAX, uint32_t section_id = UINT32_MAX,
                     uint64_t section_index = UINT64_MAX) {
  Diagnostic d;
  d.severity = severity;
  d.code = code;
  d.field = std::move(field);
  d.message = std::move(message);
  d.offset = offset;
  d.section_id = section_id;
  d.section_index = section_index;
  return d;
}

void add_error(VerifyReport& rep, ErrorCode code, std::string field,
               std::string message, uint64_t offset = UINT64_MAX,
               uint32_t section_id = UINT32_MAX,
               uint64_t section_index = UINT64_MAX) {
  rep.diagnostics.push_back(make_diag(DiagnosticSeverity::Error, code,
                                      std::move(field), std::move(message),
                                      offset, section_id, section_index));
}

void add_warning(VerifyReport& rep, ErrorCode code, std::string field,
                 std::string message, uint64_t offset = UINT64_MAX,
                 uint32_t section_id = UINT32_MAX,
                 uint64_t section_index = UINT64_MAX) {
  rep.diagnostics.push_back(make_diag(DiagnosticSeverity::Warning, code,
                                      std::move(field), std::move(message),
                                      offset, section_id, section_index));
}

bool range_in_bounds(uint64_t offset, uint64_t length, uint64_t total) noexcept {
  return offset <= total && length <= total - offset;
}

bool gap_is_zero(const uint8_t* bytes, uint64_t start, uint64_t end,
                 uint64_t* first_nonzero) noexcept {
  for (uint64_t p = start; p < end; ++p) {
    if (bytes[p] != 0) {
      if (first_nonzero) *first_nonzero = p;
      return false;
    }
  }
  return true;
}

void check_gap(VerifyReport& rep, const uint8_t* bytes, uint64_t start,
               uint64_t end, const std::string& field, uint32_t section_id,
               uint64_t section_index) {
  if (end <= start) return;
  uint64_t bad = 0;
  if (!gap_is_zero(bytes, start, end, &bad)) {
    add_error(rep, ErrorCode::MalformedFile, field,
              "non-zero padding byte at file offset " + std::to_string(bad) +
                  " in zero gap [" + std::to_string(start) + ", " +
                  std::to_string(end) + ")",
              bad, section_id, section_index);
  }
}

void verify_string_pool_section(VerifyReport& rep, ByteSpan sec,
                                uint64_t abs_offset, uint32_t sid,
                                uint64_t sidx, const VerifyOptions& options) {
  const std::string base_field =
      "section[" + std::to_string(sidx) + "].string_pool";
  if (sec.size() < kStringPoolHeaderSize) {
    if (options.strict_string_pool_layout) {
      add_error(rep, ErrorCode::MalformedFile, base_field,
                "StringPool section is shorter than the 32-byte header",
                abs_offset, sid, sidx);
    } else {
      add_warning(rep, ErrorCode::MalformedFile, base_field,
                  "StringPool section too short to inspect with provisional "
                  "QSTR layout",
                  abs_offset, sid, sidx);
    }
    return;
  }
  StringPoolHeader h;
  decode_string_pool_header(sec.data(), h);
  if (h.magic != kStringPoolMagic) {
    if (options.strict_string_pool_layout) {
      add_error(rep, ErrorCode::MalformedFile, base_field + ".magic",
                "StringPoolHeader magic is not provisional QSTR layout",
                abs_offset, sid, sidx);
    } else {
      add_warning(rep, ErrorCode::MalformedFile, base_field + ".magic",
                  "unrecognized StringPoolHeader layout (not provisional "
                  "QSTR); skipping string checks",
                  abs_offset, sid, sidx);
    }
    return;
  }
  if (h.entry_size != kStringPoolEntrySize) {
    add_error(rep, ErrorCode::MalformedFile, base_field + ".entry_size",
              "StringPool entry_size must be 16, got " +
                  std::to_string(h.entry_size),
              abs_offset + 8, sid, sidx);
    return;
  }
  if (h.flags != 0) {
    add_error(rep, ErrorCode::MalformedFile, base_field + ".flags",
              "StringPool flags must be 0, got " + std::to_string(h.flags),
              abs_offset + 12, sid, sidx);
  }
  const uint64_t entries_bytes =
      static_cast<uint64_t>(h.count) * kStringPoolEntrySize;
  const uint64_t entries_end = kStringPoolHeaderSize + entries_bytes;
  if (entries_end > static_cast<uint64_t>(sec.size())) {
    add_error(rep, ErrorCode::BoundsError, base_field + ".count",
              "StringPool entry table exceeds section payload",
              abs_offset + 4, sid, sidx);
    return;
  }
  uint64_t expected_data_offset = 0;
  try {
    expected_data_offset = align64(entries_end);
  } catch (const QbinException& e) {
    add_error(rep, e.code(), base_field + ".data_offset", e.what(),
              abs_offset + 16, sid, sidx);
    return;
  }
  if (h.data_offset != expected_data_offset) {
    add_error(rep, ErrorCode::MalformedFile, base_field + ".data_offset",
              "StringPool data_offset must be align64(32 + count*16) = " +
                  std::to_string(expected_data_offset) + ", got " +
                  std::to_string(h.data_offset),
              abs_offset + 16, sid, sidx);
  }
  if (h.data_offset > static_cast<uint64_t>(sec.size()) ||
      h.data_size >
          static_cast<uint64_t>(sec.size()) - h.data_offset) {
    add_error(rep, ErrorCode::BoundsError, base_field + ".data_size",
              "StringPool data region exceeds section payload",
              abs_offset + 24, sid, sidx);
    return;
  }
  if (options.check_gaps_zero &&
      expected_data_offset <= h.data_offset &&
      h.data_offset <= static_cast<uint64_t>(sec.size())) {
    uint64_t bad = 0;
    if (!gap_is_zero(sec.data(), entries_end, h.data_offset, &bad)) {
      add_error(rep, ErrorCode::MalformedFile, base_field + ".padding",
                "non-zero padding byte in StringPool header/table padding at "
                "section offset " +
                    std::to_string(bad),
                abs_offset + bad, sid, sidx);
    }
  }
  for (uint32_t i = 0; i < h.count; ++i) {
    StringPoolEntry e;
    decode_string_pool_entry(
        sec.data() + kStringPoolHeaderSize +
            static_cast<std::size_t>(i) * kStringPoolEntrySize,
        e);
    const std::string entry_field = base_field + ".entry[" +
                                    std::to_string(i) + "]";
    const uint64_t entry_abs =
        abs_offset + kStringPoolHeaderSize +
        static_cast<uint64_t>(i) * kStringPoolEntrySize;
    if (e.reserved != 0) {
      add_error(rep, ErrorCode::MalformedFile, entry_field + ".reserved",
                "StringPool entry reserved field must be 0",
                entry_abs + 12, sid, sidx);
    }
    if (static_cast<uint64_t>(e.offset) > h.data_size ||
        static_cast<uint64_t>(e.length) >
            h.data_size - static_cast<uint64_t>(e.offset)) {
      add_error(rep, ErrorCode::BoundsError, entry_field,
                "StringPool entry range exceeds string data",
                entry_abs, sid, sidx);
      continue;
    }
    const uint8_t* sp = sec.data() + h.data_offset + e.offset;
    if (e.hash32 != 0) {
      const uint32_t actual = crc32c(sp, e.length);
      if (actual != e.hash32) {
        add_error(rep, ErrorCode::ChecksumMismatch, entry_field + ".hash32",
                  "StringPool entry hash32 mismatch (stored " +
                      std::to_string(e.hash32) + ", computed " +
                      std::to_string(actual) + ")",
                  entry_abs + 8, sid, sidx);
      }
    }
    if (options.check_string_pool_utf8 && !is_valid_utf8(sp, e.length)) {
      add_error(rep, ErrorCode::MalformedFile, entry_field + ".length",
                "StringPool string is not valid UTF-8",
                abs_offset + h.data_offset + e.offset, sid, sidx);
    }
  }
}

struct ParsedEntry {
  SectionEntry entry;
  bool bounds_ok = false;
  uint64_t end = 0;
  bool known_id = false;
};

}  // namespace

// ---------------------------------------------------------------------------
// VerifyReport
// ---------------------------------------------------------------------------

bool VerifyReport::ok() const noexcept { return !has_errors(); }

bool VerifyReport::has_errors() const noexcept {
  for (const Diagnostic& d : diagnostics) {
    if (d.severity == DiagnosticSeverity::Error) return true;
  }
  return false;
}

bool VerifyReport::has_warnings() const noexcept {
  for (const Diagnostic& d : diagnostics) {
    if (d.severity == DiagnosticSeverity::Warning) return true;
  }
  return false;
}

std::size_t VerifyReport::error_count() const noexcept {
  std::size_t n = 0;
  for (const Diagnostic& d : diagnostics) {
    if (d.severity == DiagnosticSeverity::Error) ++n;
  }
  return n;
}

std::size_t VerifyReport::warning_count() const noexcept {
  std::size_t n = 0;
  for (const Diagnostic& d : diagnostics) {
    if (d.severity == DiagnosticSeverity::Warning) ++n;
  }
  return n;
}

const Diagnostic* VerifyReport::first_error() const noexcept {
  for (const Diagnostic& d : diagnostics) {
    if (d.severity == DiagnosticSeverity::Error) return &d;
  }
  return nullptr;
}

const Diagnostic* VerifyReport::first_warning() const noexcept {
  for (const Diagnostic& d : diagnostics) {
    if (d.severity == DiagnosticSeverity::Warning) return &d;
  }
  return nullptr;
}

std::string VerifyReport::summary() const {
  std::string out = std::string(ok() ? "ok" : "FAILED") + ": " +
                    std::to_string(section_count) + " sections, " +
                    std::to_string(file_size) + " bytes, " +
                    std::to_string(error_count()) + " error(s), " +
                    std::to_string(warning_count()) + " warning(s)";
  const Diagnostic* first = ok() ? first_warning() : first_error();
  if (first) {
    out += "; ";
    out += diagnostic_severity_name(first->severity);
    out += " [";
    out += first->field;
    out += "]: ";
    out += first->message;
  }
  return out;
}

// ---------------------------------------------------------------------------
// verify_bytes
// ---------------------------------------------------------------------------

VerifyReport verify_bytes(ByteSpan data, const VerifyOptions& options) {
  VerifyReport rep;
  const uint64_t actual_size = static_cast<uint64_t>(data.size());
  rep.file_size = actual_size;

  if (data.size() < kHeaderSize) {
    add_error(rep, ErrorCode::MalformedFile, "header",
              "file is shorter than the 128-byte header (" +
                  std::to_string(actual_size) + " bytes)",
              0);
    return rep;
  }
  const uint8_t* bytes = data.data();

  if (!magic_equals(bytes, kHeaderMagic)) {
    add_error(rep, ErrorCode::MalformedFile, "header.magic",
              "header magic is not \"QWBIN2\\0\\0\"", 0);
  }

  Header h = decode_header(bytes);
  rep.header = h;
  rep.header_present = true;
  rep.section_count = h.section_count;

  // header_crc32c over 128 bytes with bytes 28..31 zeroed.
  {
    Crc32c crc;
    crc.update(bytes, 28);
    const uint8_t zeros[4] = {0, 0, 0, 0};
    crc.update(zeros, 4);
    crc.update(bytes + 32, kHeaderSize - 32);
    if (crc.value() != h.header_crc32c) {
      add_error(rep, ErrorCode::ChecksumMismatch, "header.header_crc32c",
                "header CRC32C mismatch (stored " +
                    std::to_string(h.header_crc32c) + ", computed " +
                    std::to_string(crc.value()) + ")",
                28);
    }
  }

  // Version negotiation.
  {
    const VersionInfo version{h.version_major, h.version_minor};
    if (options.negotiate) {
      bool accepted = false;
      std::string reason;
      try {
        accepted = options.negotiate(version, &reason);
      } catch (const std::exception& e) {
        reason = e.what();
      } catch (...) {
        reason = "version negotiator threw an unknown exception";
      }
      if (!accepted) {
        add_error(rep, ErrorCode::UnsupportedVersion, "header.version",
                  "version " + std::to_string(h.version_major) + "." +
                      std::to_string(h.version_minor) +
                      " rejected by version negotiator" +
                      (reason.empty() ? "" : ": " + reason),
                  8);
      }
    } else if (h.version_major != options.supported_major) {
      add_error(rep, ErrorCode::UnsupportedVersion, "header.version",
                "unsupported major version " +
                    std::to_string(h.version_major) + " (supported " +
                    std::to_string(options.supported_major) + ")",
                8);
    } else if (h.version_minor > options.supported_minor) {
      add_error(rep, ErrorCode::UnsupportedVersion, "header.version",
                "unsupported minor version " + std::to_string(h.version_minor) +
                    " (supported up to " +
                    std::to_string(options.supported_minor) + ")",
                10);
    }
  }

  if (h.header_size != kHeaderSize) {
    add_error(rep, ErrorCode::MalformedFile, "header.header_size",
              "header_size must be 128, got " + std::to_string(h.header_size),
              12);
  }
  if (h.checksum_alg != kChecksumAlgCrc32c) {
    add_error(rep, ErrorCode::MalformedFile, "header.checksum_alg",
              "checksum_alg must be 1 (CRC32C), got " +
                  std::to_string(h.checksum_alg),
              24);
  }
  if ((h.flags & ~kHeaderFlagsKnownMask) != 0) {
    add_error(rep, ErrorCode::MalformedFile, "header.flags",
              "reserved header flag bits set (known mask 0x0F)",
              20);
  }
  if ((h.flags & kHeaderFlagsRequiredMask) != kHeaderFlagsRequiredMask) {
    add_error(rep, ErrorCode::MalformedFile, "header.flags",
              "flags bits LE (0) and ZERO_COPY_CLEAN (1) must both be set",
              20);
  }
  if (h.section_count > kMaxSections) {
    add_error(rep, ErrorCode::LimitExceeded, "header.section_count",
              "section_count " + std::to_string(h.section_count) +
                  " exceeds 4096",
              16);
  }
  if ((h.feature_bits & ~kFeatureBitsKnownMask) != 0) {
    add_error(rep, ErrorCode::MalformedFile, "header.feature_bits",
              "reserved feature_bits (bits 8..63) must be zero", 80);
  }
  if (h.directory_offset != kHeaderSize) {
    add_error(rep, ErrorCode::MalformedFile, "header.directory_offset",
              "directory_offset must be 128, got " +
                  std::to_string(h.directory_offset),
              32);
  }

  const uint64_t expected_directory_size =
      static_cast<uint64_t>(h.section_count) * kDirectoryEntrySize;
  if (h.directory_size != expected_directory_size) {
    add_error(rep, ErrorCode::MalformedFile, "header.directory_size",
              "directory_size must be section_count*64 = " +
                  std::to_string(expected_directory_size) + ", got " +
                  std::to_string(h.directory_size),
              40);
  }

  uint64_t expected_first_section_offset = 0;
  if (expected_directory_size <=
      std::numeric_limits<uint64_t>::max() - kHeaderSize - 63) {
    expected_first_section_offset =
        align64(static_cast<uint64_t>(kHeaderSize) + expected_directory_size);
    if (h.first_section_offset != expected_first_section_offset) {
      add_error(rep, ErrorCode::MalformedFile, "header.first_section_offset",
                "first_section_offset must be align64(128 + directory_size) = " +
                    std::to_string(expected_first_section_offset) + ", got " +
                    std::to_string(h.first_section_offset),
                88);
    }
  }

  if (h.file_size != actual_size) {
    add_error(rep, ErrorCode::MalformedFile, "header.file_size",
              "header file_size " + std::to_string(h.file_size) +
                  " does not equal actual file size " +
                  std::to_string(actual_size),
              56);
  }

  if (actual_size < static_cast<uint64_t>(kHeaderSize) + kFooterSize) {
    add_error(rep, ErrorCode::MalformedFile, "file",
              "file is smaller than the minimum 192 bytes (header + footer)",
              actual_size);
    return rep;
  }
  const uint64_t actual_footer_offset = actual_size - kFooterSize;
  if (h.footer_offset != actual_footer_offset) {
    add_error(rep, ErrorCode::MalformedFile, "header.footer_offset",
              "footer_offset must equal file_size - 64 = " +
                  std::to_string(actual_footer_offset) + ", got " +
                  std::to_string(h.footer_offset),
              64);
  }
  if (h.first_section_offset > actual_footer_offset) {
    add_error(rep, ErrorCode::MalformedFile, "header.first_section_offset",
              "first_section_offset " + std::to_string(h.first_section_offset) +
                  " lies beyond footer_offset " +
                  std::to_string(actual_footer_offset),
              88);
  }

  // -------------------------------------------------------------------------
  // Directory
  // -------------------------------------------------------------------------
  std::vector<ParsedEntry> entries;
  const uint64_t directory_end =
      static_cast<uint64_t>(kHeaderSize) + expected_directory_size;
  const bool directory_readable =
      h.section_count <= kMaxSections &&
      range_in_bounds(kHeaderSize, expected_directory_size, actual_size);
  if (!directory_readable) {
    add_error(rep, ErrorCode::BoundsError, "directory",
              "section directory is out of bounds or section_count exceeds "
              "4096",
              kHeaderSize);
  } else {
    const uint8_t* dir = bytes + kHeaderSize;
    const uint32_t dir_crc = crc32c(dir, static_cast<std::size_t>(
                                             expected_directory_size));
    if (dir_crc != h.directory_crc32c) {
      add_error(rep, ErrorCode::ChecksumMismatch, "header.directory_crc32c",
                "directory CRC32C mismatch (stored " +
                    std::to_string(h.directory_crc32c) + ", computed " +
                    std::to_string(dir_crc) + ")",
                kHeaderSize);
    }

    entries.resize(h.section_count);
    std::unordered_set<uint32_t> seen_ids;
    seen_ids.reserve(h.section_count * 2 + 1);
    for (uint32_t i = 0; i < h.section_count; ++i) {
      const uint8_t* ep = dir + static_cast<std::size_t>(i) * kDirectoryEntrySize;
      ParsedEntry pe;
      pe.entry = decode_section_entry(ep);
      const SectionEntry& e = pe.entry;
      const std::string base = "section[" + std::to_string(i) + "]";
      const uint64_t entry_abs =
          kHeaderSize + static_cast<uint64_t>(i) * kDirectoryEntrySize;

      if (e.id == 0) {
        add_error(rep, ErrorCode::MalformedFile, base + ".id",
                  "section id 0 is reserved and invalid", entry_abs, e.id, i);
      }
      if (!seen_ids.insert(e.id).second) {
        add_error(rep, ErrorCode::DuplicateSection, base + ".id",
                  "duplicate section id " + std::to_string(e.id), entry_abs,
                  e.id, i);
      }
      const uint16_t expected_kind = kind_for_section_id(e.id);
      pe.known_id = expected_kind != 0;
      if (!is_known_section_kind(e.kind)) {
        add_error(rep, ErrorCode::MalformedFile, base + ".kind",
                  "unknown section kind " + std::to_string(e.kind),
                  entry_abs + 4, e.id, i);
      } else if (expected_kind != 0 && e.kind != expected_kind) {
        add_error(rep, ErrorCode::MalformedFile, base + ".kind",
                  "section id " + std::to_string(e.id) + " requires kind " +
                      std::to_string(expected_kind) + ", got " +
                      std::to_string(e.kind),
                  entry_abs + 4, e.id, i);
      }
      if ((e.flags & ~kSectionFlagsKnownMask) != 0) {
        add_error(rep, ErrorCode::MalformedFile, base + ".flags",
                  "unknown/reserved section flag bits set (known mask 0x03)",
                  entry_abs + 6, e.id, i);
      }
      const bool alignment_ok =
          is_power_of_two(e.alignment) && e.alignment >= kMinSectionAlignment;
      if (!alignment_ok) {
        add_error(rep, ErrorCode::AlignmentError, base + ".alignment",
                  "alignment must be a power of two >= 64, got " +
                      std::to_string(e.alignment),
                  entry_abs + 40, e.id, i);
      }
      const uint64_t effective_alignment =
          alignment_ok ? std::max<uint64_t>(kMinSectionAlignment, e.alignment)
                       : kMinSectionAlignment;
      if (effective_alignment != 0 &&
          (e.offset % effective_alignment) != 0) {
        add_error(rep, ErrorCode::AlignmentError, base + ".offset",
                  "payload offset " + std::to_string(e.offset) +
                      " is not aligned to max(64, alignment) = " +
                      std::to_string(effective_alignment),
                  entry_abs + 8, e.id, i);
      }
      if (e.offset < h.first_section_offset) {
        add_error(rep, ErrorCode::MalformedFile, base + ".offset",
                  "payload offset is before first_section_offset (" +
                      std::to_string(h.first_section_offset) + ")",
                  entry_abs + 8, e.id, i);
      }
      if (!range_in_bounds(e.offset, e.size, actual_footer_offset)) {
        add_error(rep, ErrorCode::BoundsError, base + ".offset",
                  "section payload [" + std::to_string(e.offset) + ", +" +
                      std::to_string(e.size) +
                      ") lies outside [0, footer_offset=" +
                      std::to_string(actual_footer_offset) + ")",
                  entry_abs + 8, e.id, i);
      } else {
        pe.bounds_ok = true;
        pe.end = e.offset + e.size;
      }
      if (e.payload_version == 0) {
        add_error(rep, ErrorCode::MalformedFile, base + ".payload_version",
                  "payload_version must be >= 1", entry_abs + 44, e.id, i);
      }
      if (pe.known_id) {
        if (e.payload_version > kPayloadVersionV2) {
          add_error(rep, ErrorCode::UnsupportedVersion,
                    base + ".payload_version",
                    "payload_version " + std::to_string(e.payload_version) +
                        " exceeds implemented v2.0 schema version 1",
                    entry_abs + 44, e.id, i);
        }
      } else {
        if ((e.flags & kSectionFlagRequired) != 0) {
          add_error(rep, ErrorCode::UnknownRequiredSection, base + ".flags",
                    "unknown section id " + std::to_string(e.id) +
                        " has REQUIRED flag set and cannot be ignored",
                    entry_abs + 6, e.id, i);
        }
      }
      entries[i] = pe;
    }

    // Ordering and overlap.
    uint64_t max_end = 0;
    bool have_valid = false;
    for (uint32_t i = 0; i < h.section_count; ++i) {
      const ParsedEntry& pe = entries[i];
      const SectionEntry& e = pe.entry;
      const std::string base = "section[" + std::to_string(i) + "]";
      const uint64_t entry_abs =
          kHeaderSize + static_cast<uint64_t>(i) * kDirectoryEntrySize;
      if (i > 0 && e.offset < entries[i - 1].entry.offset) {
        add_error(rep, ErrorCode::MalformedFile, base + ".offset",
                  "directory is not sorted by ascending payload offset",
                  entry_abs + 8, e.id, i);
      }
      if (pe.bounds_ok) {
        if (have_valid && e.offset < max_end) {
          add_error(rep, ErrorCode::MalformedFile, base + ".offset",
                    "section payload overlaps a previous payload (offset " +
                        std::to_string(e.offset) + " < previous end " +
                        std::to_string(max_end) + ")",
                    entry_abs + 8, e.id, i);
        }
        if (!have_valid || pe.end > max_end) {
          max_end = pe.end;
          have_valid = true;
        }
      }
    }

    // last_section_end and footer_offset relation.
    if (h.section_count == 0) {
      if (h.footer_offset != h.first_section_offset) {
        add_error(rep, ErrorCode::MalformedFile, "header.footer_offset",
                  "with no sections footer_offset must equal "
                  "first_section_offset (" +
                      std::to_string(h.first_section_offset) + ")",
                  64);
      }
    } else if (entries.back().bounds_ok) {
      const uint64_t last_end = entries.back().end;
      if (last_end <= std::numeric_limits<uint64_t>::max() - 63) {
        const uint64_t expected_footer = align64(last_end);
        if (h.footer_offset != expected_footer) {
          add_error(rep, ErrorCode::MalformedFile, "header.footer_offset",
                    "footer_offset must equal align64(last_section_end) = " +
                        std::to_string(expected_footer) + ", got " +
                        std::to_string(h.footer_offset),
                    64);
        }
      }
    }

    // Zero-padding gaps.
    if (options.check_gaps_zero) {
      if (expected_first_section_offset >= directory_end &&
          h.first_section_offset == expected_first_section_offset &&
          h.first_section_offset <= actual_footer_offset) {
        check_gap(rep, bytes, directory_end, h.first_section_offset,
                  "gap.directory_to_first_section", UINT32_MAX, UINT64_MAX);
        uint64_t cursor = h.first_section_offset;
        bool gaps_ok = true;
        for (uint32_t i = 0; i < h.section_count; ++i) {
          const ParsedEntry& pe = entries[i];
          if (!pe.bounds_ok) {
            gaps_ok = false;
            break;
          }
          if (pe.entry.offset < cursor) {
            gaps_ok = false;
            break;
          }
          check_gap(rep, bytes, cursor, pe.entry.offset,
                    "gap.before_section[" + std::to_string(i) + "]", pe.entry.id,
                    i);
          if (pe.end > cursor) cursor = pe.end;
        }
        if (gaps_ok && cursor <= actual_footer_offset) {
          check_gap(rep, bytes, cursor, actual_footer_offset,
                    "gap.last_section_to_footer", UINT32_MAX, UINT64_MAX);
        }
      }
    }

    // Section payload CRCs and optional string pool.
    for (uint32_t i = 0; i < h.section_count; ++i) {
      const ParsedEntry& pe = entries[i];
      if (!pe.bounds_ok) continue;
      const SectionEntry& e = pe.entry;
      const uint8_t* payload = bytes + e.offset;
      const std::size_t size = static_cast<std::size_t>(e.size);
      const std::string base = "section[" + std::to_string(i) + "]";
      if (options.check_section_crcs) {
        const uint32_t actual_crc32c = crc32c(payload, size);
        if (actual_crc32c != e.crc32c) {
          add_error(rep, ErrorCode::ChecksumMismatch, base + ".crc32c",
                    "section CRC32C mismatch (stored " +
                        std::to_string(e.crc32c) + ", computed " +
                        std::to_string(actual_crc32c) + ")",
                    e.offset, e.id, i);
        }
        const uint32_t actual_crc32 = crc32(payload, size);
        if (actual_crc32 != e.crc32) {
          add_error(rep, ErrorCode::ChecksumMismatch, base + ".crc32",
                    "section CRC32 mismatch (stored " +
                        std::to_string(e.crc32) + ", computed " +
                        std::to_string(actual_crc32) + ")",
                    e.offset, e.id, i);
        }
        ++rep.sections_crc_checked;
        rep.bytes_crc_checked += e.size;
      }
      if (options.check_string_pool && e.id == 2 && pe.known_id) {
        verify_string_pool_section(rep,
                                   ByteSpan(payload, size), e.offset, e.id, i,
                                   options);
      }
    }
  }

  // -------------------------------------------------------------------------
  // Footer
  // -------------------------------------------------------------------------
  const uint8_t* footer = bytes + actual_footer_offset;
  if (!magic_equals(footer, kFooterMagic)) {
    add_error(rep, ErrorCode::MalformedFile, "footer.magic",
              "footer magic is not \"QWFTR2\\0\\0\"", actual_footer_offset);
  }
  const Footer f = decode_footer(footer);
  if (f.footer_size != kFooterSize) {
    add_error(rep, ErrorCode::MalformedFile, "footer.footer_size",
              "footer_size must be 64, got " + std::to_string(f.footer_size),
              actual_footer_offset + 8);
  }
  if (f.checksum_alg != kChecksumAlgCrc32c) {
    add_error(rep, ErrorCode::MalformedFile, "footer.checksum_alg",
              "footer checksum_alg must be 1, got " +
                  std::to_string(f.checksum_alg),
              actual_footer_offset + 12);
  }
  if (f.directory_offset != h.directory_offset) {
    add_error(rep, ErrorCode::MalformedFile, "footer.directory_offset",
              "footer directory_offset copy differs from header",
              actual_footer_offset + 16);
  }
  if (f.directory_size != h.directory_size) {
    add_error(rep, ErrorCode::MalformedFile, "footer.directory_size",
              "footer directory_size copy differs from header",
              actual_footer_offset + 24);
  }
  if (f.directory_crc32c != h.directory_crc32c) {
    add_error(rep, ErrorCode::MalformedFile, "footer.directory_crc32c",
              "footer directory_crc32c copy differs from header",
              actual_footer_offset + 32);
  }
  if (f.file_size != h.file_size) {
    add_error(rep, ErrorCode::MalformedFile, "footer.file_size",
              "footer file_size copy differs from header",
              actual_footer_offset + 40);
  }
  if (std::memcmp(footer + 56, kEndMagic, 8) != 0) {
    add_error(rep, ErrorCode::MalformedFile, "footer.end_magic",
              "footer end magic is not \"QEND2\\0\\0\\0\"",
              actual_footer_offset + 56);
  }
  {
    Crc32c crc;
    crc.update(footer, 36);
    const uint8_t zeros[4] = {0, 0, 0, 0};
    crc.update(zeros, 4);
    crc.update(footer + 40, kFooterSize - 40);
    if (crc.value() != f.footer_crc32c) {
      add_error(rep, ErrorCode::ChecksumMismatch, "footer.footer_crc32c",
                "footer CRC32C mismatch (stored " +
                    std::to_string(f.footer_crc32c) + ", computed " +
                    std::to_string(crc.value()) + ")",
                actual_footer_offset + 36);
    }
  }
  if (options.check_file_crc) {
    Crc32c crc;
    const uint64_t chunk = 64 * 1024;
    uint64_t pos = 0;
    while (pos < actual_footer_offset) {
      const std::size_t n = static_cast<std::size_t>(
          std::min<uint64_t>(chunk, actual_footer_offset - pos));
      crc.update(bytes + pos, n);
      pos += n;
    }
    if (crc.value() != f.file_crc32c) {
      add_error(rep, ErrorCode::ChecksumMismatch, "footer.file_crc32c",
                "file CRC32C over [0, footer_offset) mismatch (stored " +
                    std::to_string(f.file_crc32c) + ", computed " +
                    std::to_string(crc.value()) + ")",
                actual_footer_offset + 48);
    }
  }

  return rep;
}

// ---------------------------------------------------------------------------
// verify_file / verify_reader
// ---------------------------------------------------------------------------

VerifyReport verify_file(const std::string& path,
                         const VerifyOptions& options) {
  try {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in.is_open()) {
      VerifyReport rep;
      add_error(rep, ErrorCode::IoError, "file",
                "cannot open file for verification: " + path);
      return rep;
    }
    const std::streamoff end = in.tellg();
    if (end < 0) {
      VerifyReport rep;
      add_error(rep, ErrorCode::IoError, "file",
                "cannot determine file size: " + path);
      return rep;
    }
    const uint64_t size = static_cast<uint64_t>(end);
    if (size > static_cast<uint64_t>(
                   std::numeric_limits<std::size_t>::max())) {
      VerifyReport rep;
      add_error(rep, ErrorCode::LimitExceeded, "file",
                "file is too large to read into memory for verification");
      return rep;
    }
    in.seekg(0, std::ios::beg);
    if (!in) {
      VerifyReport rep;
      add_error(rep, ErrorCode::IoError, "file",
                "seek failed while reading file: " + path);
      return rep;
    }
    std::vector<uint8_t> buffer(static_cast<std::size_t>(size));
    uint64_t done = 0;
    const uint64_t kChunk = 1ull << 30;
    while (done < size) {
      const std::size_t n = static_cast<std::size_t>(
          std::min<uint64_t>(kChunk, size - done));
      in.read(reinterpret_cast<char*>(buffer.data() + done),
              static_cast<std::streamsize>(n));
      if (in.gcount() != static_cast<std::streamsize>(n)) {
        VerifyReport rep;
        add_error(rep, ErrorCode::IoError, "file",
                  "short read while loading file: " + path);
        return rep;
      }
      done += n;
    }
    return verify_bytes(ByteSpan(buffer), options);
  } catch (const std::bad_alloc&) {
    VerifyReport rep;
    add_error(rep, ErrorCode::OutOfMemory, "file",
              "out of memory while loading file for verification");
    return rep;
  } catch (const std::exception& e) {
    VerifyReport rep;
    add_error(rep, ErrorCode::IoError, "file",
              std::string("I/O failure while verifying file: ") + e.what());
    return rep;
  }
}

VerifyReport verify_reader(const QbinReader& reader,
                           const VerifyOptions& options) {
  return verify_bytes(reader.raw_bytes(), options);
}

}  // namespace io
}  // namespace qbin
