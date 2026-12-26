// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — streaming section payload cursor and writer (A03).
//
// A section payload is a byte buffer whose serialization primitives are:
//   * fixed-width little-endian integers (u8/i8/u16/i16/u32/i32/u64/i64),
//   * IEEE-754 f32/f64 stored little-endian,
//   * canonical LEB128 uvarint and ZigZag+uvarint svarint,
//   * length-prefixed byte strings (uvarint byte length, no NUL terminator),
//   * arrays (either decoded element-wise or zero-copy typed views),
//   * raw byte spans and zero alignment padding.
//
// All read/write failures throw QbinException with a specific ErrorCode.
// Cursors never over-read: every length is bounds-checked before any pointer
// arithmetic. SectionWriter growth is bounded by StreamLimits::max_bytes;
// SectionCursor enforces string/array/varint limits.

#ifndef QWAN_QBIN_IO_SECTION_STREAM_HPP
#define QWAN_QBIN_IO_SECTION_STREAM_HPP

#include "qbin_io_compat.hpp"

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

namespace qbin {
namespace io {

struct StreamLimits {
  // Maximum total payload bytes addressed by a cursor or produced by a writer.
  uint64_t max_bytes = 16ull * 1024ull * 1024ull * 1024ull;
  // Maximum length of a single length-prefixed string.
  uint64_t max_string_bytes = 64ull * 1024ull * 1024ull;
  // Maximum element count of a single array read.
  uint64_t max_array_count = 256ull * 1024ull * 1024ull;
  // Maximum bytes accepted for one varint (never more than 10; spec allows 10).
  uint32_t max_varint_bytes = 10;
};

namespace detail {

template <typename T>
inline T decode_scalar_le(const uint8_t* p) {
  static_assert(std::is_trivially_copyable<T>::value,
                "decode_scalar_le requires a trivially copyable type");
  if constexpr (std::is_same<T, bool>::value) {
    return p[0] != 0;
  } else if constexpr (std::is_integral<T>::value) {
    using U = std::make_unsigned_t<T>;
    U u = 0;
    if constexpr (sizeof(T) == 1) {
      u = static_cast<U>(p[0]);
    } else if constexpr (sizeof(T) == 2) {
      u = static_cast<U>(load_le16(p));
    } else if constexpr (sizeof(T) == 4) {
      u = static_cast<U>(load_le32(p));
    } else if constexpr (sizeof(T) == 8) {
      u = static_cast<U>(load_le64(p));
    } else {
      static_assert(sizeof(T) == 1 || sizeof(T) == 2 || sizeof(T) == 4 ||
                        sizeof(T) == 8,
                    "unsupported integer width");
    }
    T out;
    std::memcpy(&out, &u, sizeof(T));
    return out;
  } else if constexpr (std::is_floating_point<T>::value) {
    if constexpr (sizeof(T) == 4) {
      const uint32_t bits = load_le32(p);
      T out;
      std::memcpy(&out, &bits, sizeof(T));
      return out;
    } else if constexpr (sizeof(T) == 8) {
      const uint64_t bits = load_le64(p);
      T out;
      std::memcpy(&out, &bits, sizeof(T));
      return out;
    } else {
      static_assert(sizeof(T) == 4 || sizeof(T) == 8,
                    "unsupported floating-point width");
    }
  } else {
    if (sizeof(T) > 1 && !host_is_little_endian()) {
      fail(ErrorCode::UnsupportedVersion,
           "typed array decode on big-endian host requires byte swapping");
    }
    T out;
    std::memcpy(&out, p, sizeof(T));
    return out;
  }
}

template <typename T>
inline void encode_scalar_le(T value, uint8_t* out) {
  static_assert(std::is_trivially_copyable<T>::value,
                "encode_scalar_le requires a trivially copyable type");
  if constexpr (std::is_same<T, bool>::value) {
    out[0] = value ? 1u : 0u;
  } else if constexpr (std::is_integral<T>::value) {
    using U = std::make_unsigned_t<T>;
    U u;
    std::memcpy(&u, &value, sizeof(T));
    if constexpr (sizeof(T) == 1) {
      out[0] = static_cast<uint8_t>(u);
    } else if constexpr (sizeof(T) == 2) {
      store_le16(out, static_cast<uint16_t>(u));
    } else if constexpr (sizeof(T) == 4) {
      store_le32(out, static_cast<uint32_t>(u));
    } else if constexpr (sizeof(T) == 8) {
      store_le64(out, static_cast<uint64_t>(u));
    } else {
      static_assert(sizeof(T) == 1 || sizeof(T) == 2 || sizeof(T) == 4 ||
                        sizeof(T) == 8,
                    "unsupported integer width");
    }
  } else if constexpr (std::is_floating_point<T>::value) {
    if constexpr (sizeof(T) == 4) {
      uint32_t bits = 0;
      std::memcpy(&bits, &value, sizeof(T));
      store_le32(out, bits);
    } else if constexpr (sizeof(T) == 8) {
      uint64_t bits = 0;
      std::memcpy(&bits, &value, sizeof(T));
      store_le64(out, bits);
    } else {
      static_assert(sizeof(T) == 4 || sizeof(T) == 8,
                    "unsupported floating-point width");
    }
  } else {
    if (sizeof(T) > 1 && !host_is_little_endian()) {
      fail(ErrorCode::UnsupportedVersion,
           "typed array encode on big-endian host requires byte swapping");
    }
    std::memcpy(out, &value, sizeof(T));
  }
}

}  // namespace detail

// ---------------------------------------------------------------------------
// SectionWriter — builds a section payload in a bounded byte buffer.
// ---------------------------------------------------------------------------
class SectionWriter {
 public:
  explicit SectionWriter(StreamLimits limits = {}, std::size_t reserve_bytes = 0);

  const StreamLimits& limits() const noexcept { return limits_; }
  std::size_t size() const noexcept { return buf_.size(); }
  bool empty() const noexcept { return buf_.empty(); }
  const uint8_t* data() const noexcept { return buf_.data(); }
  uint8_t* data() noexcept { return buf_.data(); }
  ByteSpan bytes() const noexcept { return ByteSpan(buf_); }
  const std::vector<uint8_t>& buffer() const noexcept { return buf_; }
  std::vector<uint8_t> take() && noexcept { return std::move(buf_); }
  void clear() noexcept { buf_.clear(); }
  void reserve(std::size_t n);
  void truncate(std::size_t new_size);

  // Raw bytes and alignment.
  void write_bytes(ByteSpan bytes);
  void write_bytes(const void* data, std::size_t len);
  void write_zeros(std::size_t count);
  // Pads with `pad` to the next multiple of `alignment` (power of two).
  void align_to(std::size_t alignment, uint8_t pad = 0);

  // Fixed-width little-endian primitives.
  void write_u8(uint8_t v);
  void write_i8(int8_t v);
  void write_u16(uint16_t v);
  void write_i16(int16_t v);
  void write_u32(uint32_t v);
  void write_i32(int32_t v);
  void write_u64(uint64_t v);
  void write_i64(int64_t v);
  void write_f32(float v);
  void write_f64(double v);
  void write_bool(bool v);

  // Canonical varints.
  void write_uvarint(uint64_t v);
  void write_svarint(int64_t v);
  void write_varint(uint64_t v) { write_uvarint(v); }
  void write_ivarint(int64_t v) { write_svarint(v); }

  // Length-prefixed string/bytes: uvarint length followed by raw bytes.
  // write_string does not validate UTF-8; write_string_utf8 does.
  void write_string(std::string_view s);
  void write_string_utf8(std::string_view s);
  void write_length_prefixed(ByteSpan bytes);

  template <typename T>
  void write_array(Span<const T> values) {
    const uint64_t count = static_cast<uint64_t>(values.size());
    if (count > limits_.max_array_count) {
      fail(ErrorCode::LimitExceeded, "array exceeds StreamLimits::max_array_count");
    }
    const uint64_t total = checked_mul_u64(count, sizeof(T),
                                           ErrorCode::LimitExceeded,
                                           "array byte size");
    ensure_extra_u64(total);
    buf_.resize(buf_.size() + static_cast<std::size_t>(total));
    uint8_t* dst = buf_.data() + buf_.size() - static_cast<std::size_t>(total);
    for (std::size_t i = 0; i < values.size(); ++i) {
      detail::encode_scalar_le<T>(values[i], dst + i * sizeof(T));
    }
  }

  template <typename T>
  void write_array(const std::vector<T>& values) {
    write_array<T>(Span<const T>(values));
  }

  // Patch helpers for fixed-point header/offset fields within the payload.
  void patch_u32(std::size_t offset, uint32_t v);
  void patch_u64(std::size_t offset, uint64_t v);
  void patch_bytes(std::size_t offset, ByteSpan bytes);

 private:
  void ensure_extra_u64(uint64_t extra);

  std::vector<uint8_t> buf_;
  StreamLimits limits_;
};

// ---------------------------------------------------------------------------
// SectionCursor — bounds-checked sequential reader over a section payload.
// All byte spans returned by the cursor alias the underlying buffer and are
// valid only while that buffer remains alive and unmodified.
// ---------------------------------------------------------------------------
class SectionCursor {
 public:
  explicit SectionCursor(ByteSpan bytes, StreamLimits limits = {});

  const StreamLimits& limits() const noexcept { return limits_; }
  ByteSpan bytes() const noexcept { return bytes_; }
  std::size_t size() const noexcept { return bytes_.size(); }
  std::size_t position() const noexcept { return pos_; }
  std::size_t remaining() const noexcept { return bytes_.size() - pos_; }
  bool at_end() const noexcept { return pos_ == bytes_.size(); }
  const uint8_t* current() const noexcept { return bytes_.data() + pos_; }

  void seek(std::size_t position);
  void skip(uint64_t count);
  void require_end() const;
  uint8_t peek_u8() const;

  // Zero-copy byte span of the next `count` bytes.
  ByteSpan read_bytes(uint64_t count);
  std::vector<uint8_t> read_bytes_copy(std::size_t count);
  void skip_alignment(std::size_t alignment);

  uint8_t read_u8();
  int8_t read_i8();
  uint16_t read_u16();
  int16_t read_i16();
  uint32_t read_u32();
  int32_t read_i32();
  uint64_t read_u64();
  int64_t read_i64();
  float read_f32();
  double read_f64();
  bool read_bool();

  uint64_t read_uvarint();
  uint64_t read_varint() { return read_uvarint(); }
  int64_t read_svarint();
  int64_t read_ivarint() { return read_svarint(); }

  // Reads a uvarint length and returns a view / copy of the string bytes.
  // When require_utf8 is true, invalid UTF-8 throws MalformedFile.
  std::string_view read_string_view(bool require_utf8 = true);
  std::string read_string(bool require_utf8 = true);

  // Decodes `count` elements into a new vector (works on any host endianness
  // and unaligned positions).
  template <typename T>
  std::vector<T> read_array(std::size_t count) {
    static_assert(std::is_trivially_copyable<T>::value,
                  "read_array requires a trivially copyable type");
    check_array_count(count);
    const uint64_t bytes =
        checked_mul_u64(static_cast<uint64_t>(count), sizeof(T),
                        ErrorCode::BoundsError, "array byte size");
    if (bytes > remaining()) {
      fail(ErrorCode::BoundsError, "array exceeds remaining section bytes");
    }
    std::vector<T> out;
    out.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
      out.push_back(detail::decode_scalar_le<T>(
          bytes_.data() + pos_ + i * sizeof(T)));
    }
    pos_ += static_cast<std::size_t>(bytes);
    return out;
  }

  // Zero-copy typed view over the next `count` elements. Requires host
  // little-endian byte order (for sizeof(T) > 1), natural alignment of the
  // current pointer, and a trivially copyable T.
  template <typename T>
  Span<const T> read_view_array(std::size_t count) {
    static_assert(std::is_trivially_copyable<T>::value,
                  "read_view_array requires a trivially copyable type");
    if (sizeof(T) > 1 && !host_is_little_endian()) {
      fail(ErrorCode::UnsupportedVersion,
           "zero-copy typed view requires a little-endian host");
    }
    check_array_count(count);
    const uint64_t byte_count =
        checked_mul_u64(static_cast<uint64_t>(count), sizeof(T),
                        ErrorCode::BoundsError, "array byte size");
    if (byte_count > remaining()) {
      fail(ErrorCode::BoundsError, "array view exceeds remaining section bytes");
    }
    const uint8_t* ptr = bytes_.data() + pos_;
    if (alignof(T) > 1 &&
        (reinterpret_cast<std::uintptr_t>(ptr) % alignof(T)) != 0) {
      fail(ErrorCode::AlignmentError, "typed array view is not naturally aligned");
    }
    pos_ += static_cast<std::size_t>(byte_count);
    return Span<const T>(reinterpret_cast<const T*>(ptr), count);
  }

 private:
  void require_available(uint64_t count) const;
  void check_array_count(std::size_t count) const;

  ByteSpan bytes_;
  std::size_t pos_ = 0;
  StreamLimits limits_;
};

}  // namespace io
}  // namespace qbin

#endif  // QWAN_QBIN_IO_SECTION_STREAM_HPP
