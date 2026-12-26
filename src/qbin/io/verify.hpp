// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — integrity verification (A03).
//
// verify_bytes()/verify_file()/verify_reader() perform full structural and
// checksum validation without throwing: every detected problem is reported as
// a Diagnostic with severity, code, field path, message, file offset (when
// applicable), and section identifiers (when applicable).
//
// Checks performed (see verify.cpp for exact rules):
//   * Header: magic, version negotiation, header_size, flags (required bits
//     set, reserved bits zero), section_count bound, checksum_alg,
//     directory_offset/size, first_section_offset fixed point, feature_bits
//     reserved bits, file_size/footer_offset, header_crc32c.
//   * Directory: bounds, CRC32C, entry kind/flags/alignment/payload_version,
//     unique IDs, ascending offset order, overlap, bounds below footer,
//     known-ID/kind agreement, unknown REQUIRED rejection.
//   * Zero padding in all gaps (directory tail, inter-section, tail to footer).
//   * Every section payload: CRC32C and CRC32.
//   * Footer: magic, size, checksum_alg, redundant header copies, end magic,
//     footer_crc32c, file_crc32c over [0, footer_offset).
//   * Optional provisional StringPool ("QSTR") layout/hash/UTF-8 validation
//     for section 2.
//
// When verify_bytes returns ok(), the file is structurally valid according to
// docs/spec/qbin-v2.md for everything defined by the format core (semantic
// record layouts owned by other agents are not interpreted here).

#ifndef QWAN_QBIN_IO_VERIFY_HPP
#define QWAN_QBIN_IO_VERIFY_HPP

#include "qbin_io_compat.hpp"

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qbin {
namespace io {

class QbinReader;

enum class DiagnosticSeverity : uint8_t {
  Info = 0,
  Warning = 1,
  Error = 2,
};

inline const char* diagnostic_severity_name(DiagnosticSeverity s) noexcept {
  switch (s) {
    case DiagnosticSeverity::Info:
      return "info";
    case DiagnosticSeverity::Warning:
      return "warning";
    case DiagnosticSeverity::Error:
      return "error";
  }
  return "unknown";
}

struct Diagnostic {
  DiagnosticSeverity severity = DiagnosticSeverity::Error;
  ErrorCode code = ErrorCode::Ok;
  std::string field;    // dotted path, e.g. "header.magic", "section[2].offset"
  std::string message;  // human-readable detail
  uint64_t offset = UINT64_MAX;       // file offset if applicable
  uint32_t section_id = UINT32_MAX;   // section id if applicable
  uint64_t section_index = UINT64_MAX;  // directory index if applicable
};

struct VersionInfo {
  uint16_t major = 0;
  uint16_t minor = 0;
};

// Returns true to accept a file's version. If it returns false it may set
// *reason. If empty, the default policy accepts only supported_major/supported_minor.
using VersionNegotiator =
    std::function<bool(const VersionInfo&, std::string* reason)>;

struct VerifyOptions {
  uint16_t supported_major = 2;
  uint16_t supported_minor = 0;
  VersionNegotiator negotiate;
  bool check_section_crcs = true;
  bool check_gaps_zero = true;
  bool check_file_crc = true;
  bool check_string_pool = true;
  bool check_string_pool_utf8 = true;
  // If false, a section 2 whose header magic is not the provisional "QSTR"
  // layout produces a Warning instead of an Error (forward compatibility with
  // a future canonical StringPool layout).
  bool strict_string_pool_layout = false;
};

struct VerifyReport {
  std::vector<Diagnostic> diagnostics;
  uint64_t file_size = 0;
  uint32_t section_count = 0;
  uint64_t sections_crc_checked = 0;
  uint64_t bytes_crc_checked = 0;
  bool header_present = false;
  Header header;

  bool ok() const noexcept;
  bool has_errors() const noexcept;
  bool has_warnings() const noexcept;
  std::size_t error_count() const noexcept;
  std::size_t warning_count() const noexcept;
  const Diagnostic* first_error() const noexcept;
  const Diagnostic* first_warning() const noexcept;
  // Human-readable one-line summary plus first error/warning.
  std::string summary() const;
};

VerifyReport verify_bytes(ByteSpan data, const VerifyOptions& options = {});
VerifyReport verify_file(const std::string& path,
                         const VerifyOptions& options = {});
VerifyReport verify_reader(const QbinReader& reader,
                           const VerifyOptions& options = {});

}  // namespace io
}  // namespace qbin

#endif  // QWAN_QBIN_IO_VERIFY_HPP
