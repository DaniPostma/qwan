// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — internal compatibility view (A03).
//
// A02's public format headers (include/qbin/format.hpp, varint.hpp, crc.hpp)
// were not present when this module was authored.  This file contains the
// subset of qbin v2 primitives that A03 needs, in namespace qbin::io so that
// it cannot collide with A02's public qbin::* definitions.  When A02 lands,
// these aliases can be redirected to the public headers without touching the
// on-disk layout implemented here.
//
// Normative reference: docs/spec/qbin-v2.md.
//
// Layout invariants implemented by this module (and checked by verify.cpp):
//   * Header:  128 bytes at file offset 0; little-endian; magic "QWBIN2\0\0".
//   * Directory: section_count * 64 bytes at offset 128; sorted by ascending
//     payload offset; unique IDs.
//   * first_section_offset = align64(128 + section_count * 64).
//   * Payload i starts at align_up(previous_end, max(64, entry.alignment));
//     gaps are zero bytes.
//   * footer_offset = align64(last_section_end), or first_section_offset if
//     there are no sections; footer is 64 bytes and ends with "QEND2\0\0\0".
//   * file_size = footer_offset + 64.
//   * CRC32C (Castagnoli, reflected 0x82F63B78) is the primary checksum;
//     CRC32 (IEEE, reflected 0xEDB88320) is stored alongside it.
//   * uvarint is canonical LEB128 (1..10 bytes, shortest form, 10th byte <=1).
//   * All multi-byte integers on disk are little-endian.

#ifndef QWAN_QBIN_IO_COMPAT_HPP
#define QWAN_QBIN_IO_COMPAT_HPP

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

namespace qbin {
namespace io {

// ---------------------------------------------------------------------------
// Constants and on-disk layout
// ---------------------------------------------------------------------------

constexpr uint32_t kHeaderSize = 128;
constexpr uint32_t kFooterSize = 64;
constexpr uint32_t kDirectoryEntrySize = 64;
constexpr uint32_t kMaxSections = 4096;
constexpr uint32_t kMinSectionAlignment = 64;
constexpr uint32_t kChecksumAlgCrc32c = 1;
constexpr uint32_t kPayloadVersionV2 = 1;

constexpr uint32_t kHeaderFlagLE = 1u << 0;
constexpr uint32_t kHeaderFlagZeroCopyClean = 1u << 1;
constexpr uint32_t kHeaderFlagStrictChecksums = 1u << 2;
constexpr uint32_t kHeaderFlagDeterministicBuild = 1u << 3;
constexpr uint32_t kHeaderFlagsKnownMask = 0x0Fu;
constexpr uint32_t kHeaderFlagsRequiredMask =
    kHeaderFlagLE | kHeaderFlagZeroCopyClean;
constexpr uint32_t kHeaderFlagsDefault =
    kHeaderFlagLE | kHeaderFlagZeroCopyClean | kHeaderFlagStrictChecksums |
    kHeaderFlagDeterministicBuild;

constexpr uint16_t kSectionFlagRequired = 1u << 0;
constexpr uint16_t kSectionFlagBlob = 1u << 1;
constexpr uint16_t kSectionFlagsKnownMask = 0x03u;

constexpr uint64_t kFeatureMeta = 1ull << 0;
constexpr uint64_t kFeatureStrings = 1ull << 1;
constexpr uint64_t kFeatureTokenizer = 1ull << 2;
constexpr uint64_t kFeatureTensors = 1ull << 3;
constexpr uint64_t kFeatureGraph = 1ull << 4;
constexpr uint64_t kFeatureIndex = 1ull << 5;
constexpr uint64_t kFeaturePatterns = 1ull << 6;
constexpr uint64_t kFeatureReasoning = 1ull << 7;
constexpr uint64_t kFeatureBitsKnownMask = 0xFFu;

inline constexpr uint8_t kHeaderMagic[8] = {0x51, 0x57, 0x42, 0x49,
                                            0x4E, 0x32, 0x00, 0x00};
inline constexpr uint8_t kFooterMagic[8] = {0x51, 0x57, 0x46, 0x54,
                                            0x52, 0x32, 0x00, 0x00};
inline constexpr uint8_t kEndMagic[8] = {0x51, 0x45, 0x4E, 0x44,
                                         0x32, 0x00, 0x00, 0x00};

// Provisional StringPool layout emitted by the writer's string helper.
// It is self-describing (magic "QSTR") so the verifier can recognise it while
// remaining forward-compatible with a future A02-canonical StringPoolHeader.
constexpr uint32_t kStringPoolMagic = 0x52545351u;  // bytes 'Q','S','T','R'
constexpr uint32_t kStringPoolHeaderSize = 32;
constexpr uint32_t kStringPoolEntrySize = 16;

// ---------------------------------------------------------------------------
// Errors and status
// ---------------------------------------------------------------------------

enum class ErrorCode : uint32_t {
  Ok = 0,
  IoError,
  InvalidArgument,
  InvalidState,
  MalformedFile,
  UnsupportedVersion,
  ChecksumMismatch,
  AlignmentError,
  BoundsError,
  LimitExceeded,
  NotFound,
  DuplicateSection,
  UnknownRequiredSection,
  BufferOverflow,
  OutOfMemory,
};

inline const char* error_code_name(ErrorCode code) noexcept {
  switch (code) {
    case ErrorCode::Ok:
      return "Ok";
    case ErrorCode::IoError:
      return "IoError";
    case ErrorCode::InvalidArgument:
      return "InvalidArgument";
    case ErrorCode::InvalidState:
      return "InvalidState";
    case ErrorCode::MalformedFile:
      return "MalformedFile";
    case ErrorCode::UnsupportedVersion:
      return "UnsupportedVersion";
    case ErrorCode::ChecksumMismatch:
      return "ChecksumMismatch";
    case ErrorCode::AlignmentError:
      return "AlignmentError";
    case ErrorCode::BoundsError:
      return "BoundsError";
    case ErrorCode::LimitExceeded:
      return "LimitExceeded";
    case ErrorCode::NotFound:
      return "NotFound";
    case ErrorCode::DuplicateSection:
      return "DuplicateSection";
    case ErrorCode::UnknownRequiredSection:
      return "UnknownRequiredSection";
    case ErrorCode::BufferOverflow:
      return "BufferOverflow";
    case ErrorCode::OutOfMemory:
      return "OutOfMemory";
  }
  return "Unknown";
}

// All throwing qbin::io APIs throw QbinException on failure.
class QbinException : public std::runtime_error {
 public:
  QbinException(ErrorCode code, const std::string& message)
      : std::runtime_error(message), code_(code) {}
  ErrorCode code() const noexcept { return code_; }

 private:
  ErrorCode code_;
};

[[noreturn]] inline void fail(ErrorCode code, const std::string& message) {
  throw QbinException(code, message);
}

struct Status {
  ErrorCode code = ErrorCode::Ok;
  std::string message;

  bool ok() const noexcept { return code == ErrorCode::Ok; }
  explicit operator bool() const noexcept { return ok(); }
  static Status Ok() { return Status{}; }
  static Status Error(ErrorCode c, std::string msg) {
    Status s;
    s.code = c;
    s.message = std::move(msg);
    return s;
  }
};

// ---------------------------------------------------------------------------
// Minimal C++17 span (non-owning contiguous view)
// ---------------------------------------------------------------------------

template <typename T>
class Span {
 public:
  using element_type = T;
  using value_type = std::remove_const_t<T>;
  using pointer = T*;
  using const_pointer = const T*;
  using reference = T&;
  using const_reference = const T&;
  using iterator = T*;
  using const_iterator = const T*;
  using size_type = std::size_t;

  static constexpr size_type npos = static_cast<size_type>(-1);

  constexpr Span() noexcept = default;
  constexpr Span(pointer ptr, size_type count) noexcept
      : data_(ptr), size_(count) {}
  constexpr Span(pointer first, pointer last) noexcept
      : data_(first), size_(static_cast<size_type>(last - first)) {}

  template <std::size_t N>
  constexpr Span(element_type (&arr)[N]) noexcept : data_(arr), size_(N) {}

  template <typename U,
            typename = std::enable_if_t<
                std::is_convertible<U (*)[], element_type (*)[]>::value>>
  constexpr Span(U* ptr, size_type count) noexcept
      : data_(ptr), size_(count) {}

  template <typename U, typename = std::enable_if_t<
                            std::is_convertible<U (*)[], element_type (*)[]>::value>>
  constexpr Span(Span<U> other) noexcept
      : data_(other.data()), size_(other.size()) {}

  Span(std::vector<value_type>& v) noexcept
      : data_(v.data()), size_(v.size()) {}
  Span(const std::vector<value_type>& v) noexcept
      : data_(v.data()), size_(v.size()) {}

  template <std::size_t N>
  Span(std::array<value_type, N>& a) noexcept : data_(a.data()), size_(N) {}
  template <std::size_t N>
  Span(const std::array<value_type, N>& a) noexcept
      : data_(a.data()), size_(N) {}

  constexpr pointer data() const noexcept { return data_; }
  constexpr size_type size() const noexcept { return size_; }
  constexpr size_type size_bytes() const noexcept {
    return size_ * sizeof(element_type);
  }
  constexpr bool empty() const noexcept { return size_ == 0; }
  constexpr pointer begin() const noexcept { return data_; }
  constexpr pointer end() const noexcept { return data_ + size_; }

  constexpr reference operator[](size_type index) const noexcept {
    return data_[index];
  }
  constexpr reference front() const noexcept { return data_[0]; }
  constexpr reference back() const noexcept { return data_[size_ - 1]; }

  constexpr Span subspan(size_type offset,
                         size_type count = npos) const noexcept {
    if (offset > size_) return Span();
    const size_type available = size_ - offset;
    const size_type n = (count == npos || count > available) ? available : count;
    return Span(data_ + offset, n);
  }
  constexpr Span first(size_type count) const noexcept {
    return subspan(0, count);
  }
  constexpr Span last(size_type count) const noexcept {
    if (count > size_) count = size_;
    return subspan(size_ - count, count);
  }

 private:
  pointer data_ = nullptr;
  size_type size_ = 0;
};

using ByteSpan = Span<const uint8_t>;
using MutableByteSpan = Span<uint8_t>;

// ---------------------------------------------------------------------------
// Little-endian integer load/store
// ---------------------------------------------------------------------------

inline uint16_t load_le16(const uint8_t* p) noexcept {
  return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                               (static_cast<uint16_t>(p[1]) << 8));
}
inline uint32_t load_le32(const uint8_t* p) noexcept {
  return static_cast<uint32_t>(p[0]) |
         (static_cast<uint32_t>(p[1]) << 8) |
         (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}
inline uint64_t load_le64(const uint8_t* p) noexcept {
  return static_cast<uint64_t>(p[0]) |
         (static_cast<uint64_t>(p[1]) << 8) |
         (static_cast<uint64_t>(p[2]) << 16) |
         (static_cast<uint64_t>(p[3]) << 24) |
         (static_cast<uint64_t>(p[4]) << 32) |
         (static_cast<uint64_t>(p[5]) << 40) |
         (static_cast<uint64_t>(p[6]) << 48) |
         (static_cast<uint64_t>(p[7]) << 56);
}
inline void store_le16(uint8_t* p, uint16_t v) noexcept {
  p[0] = static_cast<uint8_t>(v & 0xFFu);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}
inline void store_le32(uint8_t* p, uint32_t v) noexcept {
  p[0] = static_cast<uint8_t>(v & 0xFFu);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
  p[2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
  p[3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
}
inline void store_le64(uint8_t* p, uint64_t v) noexcept {
  p[0] = static_cast<uint8_t>(v & 0xFFu);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
  p[2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
  p[3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
  p[4] = static_cast<uint8_t>((v >> 32) & 0xFFu);
  p[5] = static_cast<uint8_t>((v >> 40) & 0xFFu);
  p[6] = static_cast<uint8_t>((v >> 48) & 0xFFu);
  p[7] = static_cast<uint8_t>((v >> 56) & 0xFFu);
}

inline bool host_is_little_endian() noexcept {
  const uint16_t v = 1;
  uint8_t b = 0;
  std::memcpy(&b, &v, 1);
  return b == 1;
}

// ---------------------------------------------------------------------------
// Alignment helpers
// ---------------------------------------------------------------------------

inline bool is_power_of_two(uint64_t x) noexcept {
  return x != 0 && (x & (x - 1)) == 0;
}

// Rounds value up to a multiple of alignment. Rejects non-power-of-two
// alignments and u64 overflow.
inline uint64_t align_up(uint64_t value, uint64_t alignment) {
  if (!is_power_of_two(alignment)) {
    fail(ErrorCode::AlignmentError, "alignment is not a power of two");
  }
  const uint64_t mask = alignment - 1;
  if (value > std::numeric_limits<uint64_t>::max() - mask) {
    fail(ErrorCode::BufferOverflow, "alignment arithmetic overflow");
  }
  return (value + mask) & ~mask;
}

inline uint64_t align64(uint64_t value) { return align_up(value, 64); }

inline uint64_t checked_add_u64(uint64_t a, uint64_t b, ErrorCode code,
                                const char* what) {
  if (a > std::numeric_limits<uint64_t>::max() - b) {
    fail(code, std::string(what) + ": u64 addition overflow");
  }
  return a + b;
}

inline uint64_t checked_mul_u64(uint64_t a, uint64_t b, ErrorCode code,
                                const char* what) {
  if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) {
    fail(code, std::string(what) + ": u64 multiplication overflow");
  }
  return a * b;
}

// ---------------------------------------------------------------------------
// CRC32C (Castagnoli) and CRC32 (IEEE 802.3)
// ---------------------------------------------------------------------------

namespace detail {

inline const std::array<uint32_t, 256>& crc32c_table() {
  static const std::array<uint32_t, 256> table = [] {
    std::array<uint32_t, 256> t{};
    for (uint32_t i = 0; i < 256; ++i) {
      uint32_t c = i;
      for (int k = 0; k < 8; ++k) {
        c = (c & 1u) ? (0x82F63B78u ^ (c >> 1)) : (c >> 1);
      }
      t[i] = c;
    }
    return t;
  }();
  return table;
}

inline const std::array<uint32_t, 256>& crc32_table() {
  static const std::array<uint32_t, 256> table = [] {
    std::array<uint32_t, 256> t{};
    for (uint32_t i = 0; i < 256; ++i) {
      uint32_t c = i;
      for (int k = 0; k < 8; ++k) {
        c = (c & 1u) ? (0xEDB88320u ^ (c >> 1)) : (c >> 1);
      }
      t[i] = c;
    }
    return t;
  }();
  return table;
}

}  // namespace detail

class Crc32c {
 public:
  void reset() noexcept { state_ = 0xFFFFFFFFu; }
  void update(const uint8_t* data, std::size_t len) noexcept {
    const auto& table = detail::crc32c_table();
    uint32_t c = state_;
    for (std::size_t i = 0; i < len; ++i) {
      c = table[(c ^ data[i]) & 0xFFu] ^ (c >> 8);
    }
    state_ = c;
  }
  void update(ByteSpan bytes) noexcept { update(bytes.data(), bytes.size()); }
  uint32_t value() const noexcept { return state_ ^ 0xFFFFFFFFu; }

 private:
  uint32_t state_ = 0xFFFFFFFFu;
};

class Crc32 {
 public:
  void reset() noexcept { state_ = 0xFFFFFFFFu; }
  void update(const uint8_t* data, std::size_t len) noexcept {
    const auto& table = detail::crc32_table();
    uint32_t c = state_;
    for (std::size_t i = 0; i < len; ++i) {
      c = table[(c ^ data[i]) & 0xFFu] ^ (c >> 8);
    }
    state_ = c;
  }
  void update(ByteSpan bytes) noexcept { update(bytes.data(), bytes.size()); }
  uint32_t value() const noexcept { return state_ ^ 0xFFFFFFFFu; }

 private:
  uint32_t state_ = 0xFFFFFFFFu;
};

inline uint32_t crc32c(const uint8_t* data, std::size_t len) noexcept {
  Crc32c c;
  c.update(data, len);
  return c.value();
}
inline uint32_t crc32c(ByteSpan bytes) noexcept {
  return crc32c(bytes.data(), bytes.size());
}
inline uint32_t crc32(const uint8_t* data, std::size_t len) noexcept {
  Crc32 c;
  c.update(data, len);
  return c.value();
}
inline uint32_t crc32(ByteSpan bytes) noexcept {
  return crc32(bytes.data(), bytes.size());
}

// ---------------------------------------------------------------------------
// Canonical LEB128 varints and ZigZag signed varints
// ---------------------------------------------------------------------------

inline uint64_t zigzag_encode(int64_t value) noexcept {
  const uint64_t ux = static_cast<uint64_t>(value);
  const uint64_t sign = (value < 0) ? ~uint64_t(0) : uint64_t(0);
  return (ux << 1) ^ sign;
}

inline int64_t zigzag_decode(uint64_t zz) noexcept {
  const uint64_t ux = (zz >> 1) ^ (uint64_t(0) - (zz & 1u));
  return static_cast<int64_t>(ux);
}

// Writes the canonical encoding into out (must hold at least 10 bytes).
// Returns the number of bytes written (1..10).
inline std::size_t encode_uvarint(uint64_t value, uint8_t out[10]) noexcept {
  std::size_t n = 0;
  do {
    uint8_t byte = static_cast<uint8_t>(value & 0x7Fu);
    value >>= 7;
    if (value != 0) byte |= 0x80u;
    out[n++] = byte;
  } while (value != 0);
  return n;
}

inline std::size_t encode_svarint(int64_t value, uint8_t out[10]) noexcept {
  return encode_uvarint(zigzag_encode(value), out);
}

inline void append_uvarint(std::vector<uint8_t>& out, uint64_t value) {
  uint8_t tmp[10];
  const std::size_t n = encode_uvarint(value, tmp);
  out.insert(out.end(), tmp, tmp + n);
}

inline void append_svarint(std::vector<uint8_t>& out, int64_t value) {
  append_uvarint(out, zigzag_encode(value));
}

// Decodes one canonical uvarint from data[pos..len), advancing pos. Throws
// QbinException(BoundsError) on truncation and QbinException(MalformedFile)
// on non-canonical/overlong/overflow encodings.
inline void decode_uvarint(const uint8_t* data, std::size_t len, std::size_t& pos,
                           uint64_t& out) {
  uint64_t result = 0;
  unsigned shift = 0;
  for (unsigned i = 0; i < 10; ++i) {
    if (pos >= len) {
      fail(ErrorCode::BoundsError, "truncated varint");
    }
    const uint8_t byte = data[pos++];
    if (i == 9) {
      // 10th byte may only carry bit 0 (no continuation, no high bits).
      if (byte > 0x01u) {
        fail(ErrorCode::MalformedFile,
             "invalid 10th varint byte (overflow or overlong encoding)");
      }
    }
    result |= static_cast<uint64_t>(byte & 0x7Fu) << shift;
    if ((byte & 0x80u) == 0) {
      if (i > 0 && byte == 0) {
        fail(ErrorCode::MalformedFile, "non-canonical overlong varint");
      }
      out = result;
      return;
    }
    shift += 7;
  }
  fail(ErrorCode::MalformedFile, "varint longer than 10 bytes");
}

inline uint64_t decode_uvarint(ByteSpan bytes, std::size_t& pos) {
  uint64_t value = 0;
  decode_uvarint(bytes.data(), bytes.size(), pos, value);
  return value;
}

inline int64_t decode_svarint(const uint8_t* data, std::size_t len,
                              std::size_t& pos) {
  uint64_t zz = 0;
  decode_uvarint(data, len, pos, zz);
  return zigzag_decode(zz);
}

// ---------------------------------------------------------------------------
// UTF-8 validation (strict; rejects overlong, surrogates, > U+10FFFF)
// ---------------------------------------------------------------------------

inline bool is_valid_utf8(const uint8_t* data, std::size_t len) noexcept {
  std::size_t i = 0;
  while (i < len) {
    const uint8_t c = data[i];
    if (c <= 0x7Fu) {
      ++i;
      continue;
    }
    std::size_t need = 0;
    uint32_t cp = 0;
    if ((c & 0xE0u) == 0xC0u) {
      need = 1;
      cp = c & 0x1Fu;
      if (cp < 2) return false;  // overlong
    } else if ((c & 0xF0u) == 0xE0u) {
      need = 2;
      cp = c & 0x0Fu;
    } else if ((c & 0xF8u) == 0xF0u) {
      need = 3;
      cp = c & 0x07u;
      if (cp > 4) return false;
    } else {
      return false;  // stray continuation or invalid lead
    }
    if (i + need >= len) return false;
    for (std::size_t j = 1; j <= need; ++j) {
      const uint8_t b = data[i + j];
      if ((b & 0xC0u) != 0x80u) return false;
      cp = (cp << 6) | static_cast<uint32_t>(b & 0x3Fu);
    }
    if (need == 2) {
      if (cp < 0x800u) return false;
      if (cp >= 0xD800u && cp <= 0xDFFFu) return false;
    } else if (need == 3) {
      if (cp < 0x10000u || cp > 0x10FFFFu) return false;
    }
    i += need + 1;
  }
  return true;
}

inline bool is_valid_utf8(ByteSpan bytes) noexcept {
  return is_valid_utf8(bytes.data(), bytes.size());
}

// ---------------------------------------------------------------------------
// Header / Footer / Directory entry
// ---------------------------------------------------------------------------

struct Header {
  uint16_t version_major = 2;
  uint16_t version_minor = 0;
  uint32_t header_size = kHeaderSize;
  uint32_t section_count = 0;
  uint32_t flags = kHeaderFlagsDefault;
  uint32_t checksum_alg = kChecksumAlgCrc32c;
  uint32_t header_crc32c = 0;
  uint64_t directory_offset = kHeaderSize;
  uint64_t directory_size = 0;
  uint32_t directory_crc32c = 0;
  uint32_t reserved0 = 0;
  uint64_t file_size = 0;
  uint64_t footer_offset = 0;
  uint64_t created_unix = 0;
  uint64_t feature_bits = 0;
  uint64_t first_section_offset = 0;
  uint64_t reserved1 = 0;
  uint64_t reserved2 = 0;
  uint64_t reserved3 = 0;
  uint64_t reserved4 = 0;
};

struct Footer {
  uint32_t footer_size = kFooterSize;
  uint32_t checksum_alg = kChecksumAlgCrc32c;
  uint64_t directory_offset = kHeaderSize;
  uint64_t directory_size = 0;
  uint32_t directory_crc32c = 0;
  uint32_t footer_crc32c = 0;
  uint64_t file_size = 0;
  uint32_t file_crc32c = 0;
  uint32_t reserved = 0;
};

struct SectionEntry {
  uint32_t id = 0;
  uint16_t kind = 0;
  uint16_t flags = 0;
  uint64_t offset = 0;
  uint64_t size = 0;
  uint64_t count = 0;
  uint32_t crc32c = 0;
  uint32_t crc32 = 0;
  uint32_t alignment = kMinSectionAlignment;
  uint32_t payload_version = kPayloadVersionV2;
  uint64_t reserved0 = 0;
  uint64_t reserved1 = 0;
};

inline bool magic_equals(const uint8_t* p, const uint8_t (&magic)[8]) noexcept {
  return std::memcmp(p, magic, 8) == 0;
}

// Encodes a header into 128 bytes, computing and storing header_crc32c over
// the 128 bytes with the CRC field zeroed. Returns the CRC.
inline uint32_t encode_header(const Header& h, uint8_t out[kHeaderSize]) noexcept {
  std::memset(out, 0, kHeaderSize);
  std::memcpy(out + 0, kHeaderMagic, 8);
  store_le16(out + 8, h.version_major);
  store_le16(out + 10, h.version_minor);
  store_le32(out + 12, h.header_size);
  store_le32(out + 16, h.section_count);
  store_le32(out + 20, h.flags);
  store_le32(out + 24, h.checksum_alg);
  store_le32(out + 28, 0);  // header_crc32c zeroed for checksum
  store_le64(out + 32, h.directory_offset);
  store_le64(out + 40, h.directory_size);
  store_le32(out + 48, h.directory_crc32c);
  store_le32(out + 52, h.reserved0);
  store_le64(out + 56, h.file_size);
  store_le64(out + 64, h.footer_offset);
  store_le64(out + 72, h.created_unix);
  store_le64(out + 80, h.feature_bits);
  store_le64(out + 88, h.first_section_offset);
  store_le64(out + 96, h.reserved1);
  store_le64(out + 104, h.reserved2);
  store_le64(out + 112, h.reserved3);
  store_le64(out + 120, h.reserved4);
  const uint32_t crc = crc32c(out, kHeaderSize);
  store_le32(out + 28, crc);
  return crc;
}

inline Header decode_header(const uint8_t* in) noexcept {
  Header h;
  h.version_major = load_le16(in + 8);
  h.version_minor = load_le16(in + 10);
  h.header_size = load_le32(in + 12);
  h.section_count = load_le32(in + 16);
  h.flags = load_le32(in + 20);
  h.checksum_alg = load_le32(in + 24);
  h.header_crc32c = load_le32(in + 28);
  h.directory_offset = load_le64(in + 32);
  h.directory_size = load_le64(in + 40);
  h.directory_crc32c = load_le32(in + 48);
  h.reserved0 = load_le32(in + 52);
  h.file_size = load_le64(in + 56);
  h.footer_offset = load_le64(in + 64);
  h.created_unix = load_le64(in + 72);
  h.feature_bits = load_le64(in + 80);
  h.first_section_offset = load_le64(in + 88);
  h.reserved1 = load_le64(in + 96);
  h.reserved2 = load_le64(in + 104);
  h.reserved3 = load_le64(in + 112);
  h.reserved4 = load_le64(in + 120);
  return h;
}

inline uint32_t encode_footer(const Footer& f, uint8_t out[kFooterSize]) noexcept {
  std::memset(out, 0, kFooterSize);
  std::memcpy(out + 0, kFooterMagic, 8);
  store_le32(out + 8, f.footer_size);
  store_le32(out + 12, f.checksum_alg);
  store_le64(out + 16, f.directory_offset);
  store_le64(out + 24, f.directory_size);
  store_le32(out + 32, f.directory_crc32c);
  store_le32(out + 36, 0);  // footer_crc32c zeroed for checksum
  store_le64(out + 40, f.file_size);
  store_le32(out + 48, f.file_crc32c);
  store_le32(out + 52, f.reserved);
  std::memcpy(out + 56, kEndMagic, 8);
  const uint32_t crc = crc32c(out, kFooterSize);
  store_le32(out + 36, crc);
  return crc;
}

inline Footer decode_footer(const uint8_t* in) noexcept {
  Footer f;
  f.footer_size = load_le32(in + 8);
  f.checksum_alg = load_le32(in + 12);
  f.directory_offset = load_le64(in + 16);
  f.directory_size = load_le64(in + 24);
  f.directory_crc32c = load_le32(in + 32);
  f.footer_crc32c = load_le32(in + 36);
  f.file_size = load_le64(in + 40);
  f.file_crc32c = load_le32(in + 48);
  f.reserved = load_le32(in + 52);
  return f;
}

inline void encode_section_entry(const SectionEntry& e,
                                 uint8_t out[kDirectoryEntrySize]) noexcept {
  std::memset(out, 0, kDirectoryEntrySize);
  store_le32(out + 0, e.id);
  store_le16(out + 4, e.kind);
  store_le16(out + 6, e.flags);
  store_le64(out + 8, e.offset);
  store_le64(out + 16, e.size);
  store_le64(out + 24, e.count);
  store_le32(out + 32, e.crc32c);
  store_le32(out + 36, e.crc32);
  store_le32(out + 40, e.alignment);
  store_le32(out + 44, e.payload_version);
  store_le64(out + 48, e.reserved0);
  store_le64(out + 56, e.reserved1);
}

inline SectionEntry decode_section_entry(const uint8_t* in) noexcept {
  SectionEntry e;
  e.id = load_le32(in + 0);
  e.kind = load_le16(in + 4);
  e.flags = load_le16(in + 6);
  e.offset = load_le64(in + 8);
  e.size = load_le64(in + 16);
  e.count = load_le64(in + 24);
  e.crc32c = load_le32(in + 32);
  e.crc32 = load_le32(in + 36);
  e.alignment = load_le32(in + 40);
  e.payload_version = load_le32(in + 44);
  e.reserved0 = load_le64(in + 48);
  e.reserved1 = load_le64(in + 56);
  return e;
}

// ---------------------------------------------------------------------------
// Section kind / ID tables (spec section 7)
// ---------------------------------------------------------------------------

inline bool is_known_section_kind(uint16_t kind) noexcept {
  return kind >= 1 && kind <= 8;
}

// Returns the expected kind for a known v2.0 section ID, or 0 if the ID is not
// part of the v2.0 table (reserved or experimental).
inline uint16_t kind_for_section_id(uint32_t id) noexcept {
  switch (id) {
    case 1:
      return 1;
    case 2:
      return 2;
    case 16:
    case 17:
    case 18:
    case 19:
      return 3;
    case 32:
    case 33:
      return 4;
    case 48:
    case 49:
    case 50:
    case 51:
    case 52:
      return 5;
    case 64:
    case 65:
    case 66:
    case 67:
    case 68:
    case 69:
    case 70:
      return 6;
    case 80:
    case 82:
    case 83:
    case 84:
      return 7;
    case 96:
    case 97:
    case 98:
    case 99:
    case 100:
    case 101:
    case 102:
    case 103:
      return 8;
    default:
      return 0;
  }
}

inline bool is_known_section_id(uint32_t id) noexcept {
  return kind_for_section_id(id) != 0;
}

inline uint32_t max_payload_version_for_id(uint32_t id) noexcept {
  return is_known_section_id(id) ? kPayloadVersionV2 : 0u;
}

// Informational feature bit corresponding to a section grouping kind.
inline uint64_t feature_bit_for_kind(uint16_t kind) noexcept {
  switch (kind) {
    case 1:
      return kFeatureMeta;
    case 2:
      return kFeatureStrings;
    case 3:
      return kFeatureTokenizer;
    case 4:
      return kFeatureTensors;
    case 5:
      return kFeatureGraph;
    case 6:
      return kFeatureIndex;
    case 7:
      return kFeaturePatterns;
    case 8:
      return kFeatureReasoning;
    default:
      return 0;
  }
}

// ---------------------------------------------------------------------------
// Provisional StringPool payload layout (see writer string helper)
// ---------------------------------------------------------------------------
//
// StringPoolHeader (32 bytes):
//   0  u32 magic = "QSTR" (0x52545351 LE)
//   4  u32 count
//   8  u32 entry_size = 16
//   12 u32 flags = 0
//   16 u64 data_offset = align64(32 + count * 16), relative to section start
//   24 u64 data_size = total string bytes (no NUL terminators)
// StringPoolEntry[count] (16 bytes each):
//   0  u32 offset (relative to data_offset)
//   4  u32 length
//   8  u32 hash32 = CRC32C(string bytes)
//   12 u32 reserved0 = 0
// Padding to data_offset is zero. Data is the concatenation of strings sorted
// bytewise lexicographically and deduplicated.

inline void encode_string_pool_header(const StringPoolHeader& h,
                                      uint8_t out[kStringPoolHeaderSize]) noexcept {
  store_le32(out + 0, h.magic);
  store_le32(out + 4, h.count);
  store_le32(out + 8, h.entry_size);
  store_le32(out + 12, h.flags);
  store_le64(out + 16, h.data_offset);
  store_le64(out + 24, h.data_size);
}

inline void decode_string_pool_header(const uint8_t* in,
                                      StringPoolHeader& h) noexcept {
  h.magic = load_le32(in + 0);
  h.count = load_le32(in + 4);
  h.entry_size = load_le32(in + 8);
  h.flags = load_le32(in + 12);
  h.data_offset = load_le64(in + 16);
  h.data_size = load_le64(in + 24);
}

inline void encode_string_pool_entry(const StringPoolEntry& e,
                                     uint8_t out[kStringPoolEntrySize]) noexcept {
  store_le32(out + 0, e.offset);
  store_le32(out + 4, e.length);
  store_le32(out + 8, e.hash32);
  store_le32(out + 12, e.reserved);
}

inline void decode_string_pool_entry(const uint8_t* in,
                                     StringPoolEntry& e) noexcept {
  e.offset = load_le32(in + 0);
  e.length = load_le32(in + 4);
  e.hash32 = load_le32(in + 8);
  e.reserved = load_le32(in + 12);
}

}  // namespace io
}  // namespace qbin

#endif  // QWAN_QBIN_IO_COMPAT_HPP
