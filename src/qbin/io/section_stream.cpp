// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — streaming section cursor/writer implementation (A03).

#include "section_stream.hpp"

#include <limits>

namespace qbin {
namespace io {

// ---------------------------------------------------------------------------
// SectionWriter
// ---------------------------------------------------------------------------

SectionWriter::SectionWriter(StreamLimits limits, std::size_t reserve_bytes)
    : limits_(limits) {
  if (limits_.max_varint_bytes == 0 || limits_.max_varint_bytes > 10) {
    limits_.max_varint_bytes = 10;
  }
  reserve(reserve_bytes);
}

void SectionWriter::ensure_extra_u64(uint64_t extra) {
  const uint64_t current = static_cast<uint64_t>(buf_.size());
  if (current > limits_.max_bytes || extra > limits_.max_bytes - current) {
    fail(ErrorCode::LimitExceeded,
         "section payload exceeds StreamLimits::max_bytes");
  }
  if (extra > static_cast<uint64_t>(std::numeric_limits<std::size_t>::max()) ||
      static_cast<std::size_t>(extra) >
          std::numeric_limits<std::size_t>::max() - buf_.size()) {
    fail(ErrorCode::LimitExceeded, "section payload exceeds addressable size");
  }
}

void SectionWriter::reserve(std::size_t n) {
  ensure_extra_u64(static_cast<uint64_t>(n));
  buf_.reserve(n);
}

void SectionWriter::truncate(std::size_t new_size) {
  if (new_size > buf_.size()) {
    fail(ErrorCode::BoundsError, "truncate beyond current writer size");
  }
  buf_.resize(new_size);
}

void SectionWriter::write_bytes(ByteSpan bytes) {
  if (bytes.size() == 0) return;
  if (bytes.data() == nullptr) {
    fail(ErrorCode::InvalidArgument, "write_bytes with null data and nonzero len");
  }
  ensure_extra_u64(static_cast<uint64_t>(bytes.size()));
  buf_.insert(buf_.end(), bytes.begin(), bytes.end());
}

void SectionWriter::write_bytes(const void* data, std::size_t len) {
  if (len == 0) return;
  if (data == nullptr) {
    fail(ErrorCode::InvalidArgument, "write_bytes with null data and nonzero len");
  }
  write_bytes(ByteSpan(static_cast<const uint8_t*>(data), len));
}

void SectionWriter::write_zeros(std::size_t count) {
  if (count == 0) return;
  ensure_extra_u64(static_cast<uint64_t>(count));
  buf_.insert(buf_.end(), count, static_cast<uint8_t>(0));
}

void SectionWriter::align_to(std::size_t alignment, uint8_t pad) {
  if (alignment == 0) {
    fail(ErrorCode::AlignmentError, "align_to alignment must be >= 1");
  }
  const uint64_t target = align_up(static_cast<uint64_t>(buf_.size()),
                                   static_cast<uint64_t>(alignment));
  if (target > static_cast<uint64_t>(std::numeric_limits<std::size_t>::max())) {
    fail(ErrorCode::LimitExceeded, "alignment padding exceeds addressable size");
  }
  const std::size_t delta = static_cast<std::size_t>(target) - buf_.size();
  if (delta == 0) return;
  ensure_extra_u64(static_cast<uint64_t>(delta));
  buf_.insert(buf_.end(), delta, pad);
}

void SectionWriter::write_u8(uint8_t v) {
  ensure_extra_u64(1);
  buf_.push_back(v);
}
void SectionWriter::write_i8(int8_t v) {
  write_u8(static_cast<uint8_t>(v));
}

void SectionWriter::write_u16(uint16_t v) {
  ensure_extra_u64(2);
  uint8_t tmp[2];
  store_le16(tmp, v);
  buf_.insert(buf_.end(), tmp, tmp + 2);
}
void SectionWriter::write_i16(int16_t v) {
  write_u16(static_cast<uint16_t>(v));
}

void SectionWriter::write_u32(uint32_t v) {
  ensure_extra_u64(4);
  uint8_t tmp[4];
  store_le32(tmp, v);
  buf_.insert(buf_.end(), tmp, tmp + 4);
}
void SectionWriter::write_i32(int32_t v) {
  write_u32(static_cast<uint32_t>(v));
}

void SectionWriter::write_u64(uint64_t v) {
  ensure_extra_u64(8);
  uint8_t tmp[8];
  store_le64(tmp, v);
  buf_.insert(buf_.end(), tmp, tmp + 8);
}
void SectionWriter::write_i64(int64_t v) {
  write_u64(static_cast<uint64_t>(v));
}

void SectionWriter::write_f32(float v) {
  uint32_t bits = 0;
  std::memcpy(&bits, &v, sizeof(bits));
  write_u32(bits);
}
void SectionWriter::write_f64(double v) {
  uint64_t bits = 0;
  std::memcpy(&bits, &v, sizeof(bits));
  write_u64(bits);
}
void SectionWriter::write_bool(bool v) { write_u8(v ? 1u : 0u); }

void SectionWriter::write_uvarint(uint64_t v) {
  uint8_t tmp[10];
  const std::size_t n = encode_uvarint(v, tmp);
  write_bytes(ByteSpan(tmp, n));
}
void SectionWriter::write_svarint(int64_t v) {
  uint8_t tmp[10];
  const std::size_t n = encode_svarint(v, tmp);
  write_bytes(ByteSpan(tmp, n));
}

void SectionWriter::write_string(std::string_view s) {
  if (static_cast<uint64_t>(s.size()) > limits_.max_string_bytes) {
    fail(ErrorCode::LimitExceeded,
         "string exceeds StreamLimits::max_string_bytes");
  }
  write_uvarint(static_cast<uint64_t>(s.size()));
  write_bytes(ByteSpan(reinterpret_cast<const uint8_t*>(s.data()), s.size()));
}

void SectionWriter::write_string_utf8(std::string_view s) {
  if (!is_valid_utf8(reinterpret_cast<const uint8_t*>(s.data()), s.size())) {
    fail(ErrorCode::MalformedFile, "write_string_utf8: invalid UTF-8 input");
  }
  write_string(s);
}

void SectionWriter::write_length_prefixed(ByteSpan bytes) {
  if (static_cast<uint64_t>(bytes.size()) > limits_.max_string_bytes) {
    fail(ErrorCode::LimitExceeded,
         "length-prefixed bytes exceed StreamLimits::max_string_bytes");
  }
  write_uvarint(static_cast<uint64_t>(bytes.size()));
  write_bytes(bytes);
}

void SectionWriter::patch_u32(std::size_t offset, uint32_t v) {
  if (offset > buf_.size() || 4 > buf_.size() - offset) {
    fail(ErrorCode::BoundsError, "patch_u32 outside writer buffer");
  }
  store_le32(buf_.data() + offset, v);
}

void SectionWriter::patch_u64(std::size_t offset, uint64_t v) {
  if (offset > buf_.size() || 8 > buf_.size() - offset) {
    fail(ErrorCode::BoundsError, "patch_u64 outside writer buffer");
  }
  store_le64(buf_.data() + offset, v);
}

void SectionWriter::patch_bytes(std::size_t offset, ByteSpan bytes) {
  if (offset > buf_.size() || bytes.size() > buf_.size() - offset) {
    fail(ErrorCode::BoundsError, "patch_bytes outside writer buffer");
  }
  if (bytes.size() != 0) {
    std::memcpy(buf_.data() + offset, bytes.data(), bytes.size());
  }
}

// ---------------------------------------------------------------------------
// SectionCursor
// ---------------------------------------------------------------------------

SectionCursor::SectionCursor(ByteSpan bytes, StreamLimits limits)
    : bytes_(bytes), limits_(limits) {
  if (limits_.max_varint_bytes == 0 || limits_.max_varint_bytes > 10) {
    limits_.max_varint_bytes = 10;
  }
  if (static_cast<uint64_t>(bytes_.size()) > limits_.max_bytes) {
    fail(ErrorCode::LimitExceeded,
         "section payload exceeds StreamLimits::max_bytes");
  }
}

void SectionCursor::require_available(uint64_t count) const {
  if (count > static_cast<uint64_t>(remaining())) {
    fail(ErrorCode::BoundsError,
         "read past end of section payload (" + std::to_string(count) +
             " requested, " + std::to_string(remaining()) + " remaining)");
  }
}

void SectionCursor::check_array_count(std::size_t count) const {
  if (static_cast<uint64_t>(count) > limits_.max_array_count) {
    fail(ErrorCode::LimitExceeded,
         "array exceeds StreamLimits::max_array_count");
  }
}

void SectionCursor::seek(std::size_t position) {
  if (position > bytes_.size()) {
    fail(ErrorCode::BoundsError, "cursor seek past end of section payload");
  }
  pos_ = position;
}

void SectionCursor::skip(uint64_t count) {
  require_available(count);
  pos_ += static_cast<std::size_t>(count);
}

void SectionCursor::require_end() const {
  if (pos_ != bytes_.size()) {
    fail(ErrorCode::MalformedFile,
         "trailing bytes after parsed section payload (" +
             std::to_string(bytes_.size() - pos_) + " bytes)");
  }
}

uint8_t SectionCursor::peek_u8() const {
  require_available(1);
  return bytes_.data()[pos_];
}

ByteSpan SectionCursor::read_bytes(uint64_t count) {
  require_available(count);
  const std::size_t n = static_cast<std::size_t>(count);
  ByteSpan out(bytes_.data() + pos_, n);
  pos_ += n;
  return out;
}

std::vector<uint8_t> SectionCursor::read_bytes_copy(std::size_t count) {
  ByteSpan s = read_bytes(static_cast<uint64_t>(count));
  return std::vector<uint8_t>(s.begin(), s.end());
}

void SectionCursor::skip_alignment(std::size_t alignment) {
  if (alignment == 0) {
    fail(ErrorCode::AlignmentError, "skip_alignment alignment must be >= 1");
  }
  const uint64_t target = align_up(static_cast<uint64_t>(pos_),
                                   static_cast<uint64_t>(alignment));
  if (target > static_cast<uint64_t>(bytes_.size())) {
    fail(ErrorCode::BoundsError, "alignment skip past end of section payload");
  }
  pos_ = static_cast<std::size_t>(target);
}

uint8_t SectionCursor::read_u8() {
  require_available(1);
  return bytes_.data()[pos_++];
}
int8_t SectionCursor::read_i8() {
  return static_cast<int8_t>(read_u8());
}
uint16_t SectionCursor::read_u16() {
  require_available(2);
  const uint16_t v = load_le16(bytes_.data() + pos_);
  pos_ += 2;
  return v;
}
int16_t SectionCursor::read_i16() {
  return static_cast<int16_t>(read_u16());
}
uint32_t SectionCursor::read_u32() {
  require_available(4);
  const uint32_t v = load_le32(bytes_.data() + pos_);
  pos_ += 4;
  return v;
}
int32_t SectionCursor::read_i32() {
  return static_cast<int32_t>(read_u32());
}
uint64_t SectionCursor::read_u64() {
  require_available(8);
  const uint64_t v = load_le64(bytes_.data() + pos_);
  pos_ += 8;
  return v;
}
int64_t SectionCursor::read_i64() {
  return static_cast<int64_t>(read_u64());
}
float SectionCursor::read_f32() {
  require_available(4);
  const float v = detail::decode_scalar_le<float>(bytes_.data() + pos_);
  pos_ += 4;
  return v;
}
double SectionCursor::read_f64() {
  require_available(8);
  const double v = detail::decode_scalar_le<double>(bytes_.data() + pos_);
  pos_ += 8;
  return v;
}
bool SectionCursor::read_bool() {
  const uint8_t b = read_u8();
  if (b > 1) {
    fail(ErrorCode::MalformedFile, "boolean byte must be 0 or 1");
  }
  return b != 0;
}

uint64_t SectionCursor::read_uvarint() {
  if (pos_ >= bytes_.size()) {
    fail(ErrorCode::BoundsError, "truncated varint at end of section payload");
  }
  std::size_t local = 0;
  uint64_t value = 0;
  decode_uvarint(bytes_.data() + pos_, remaining(), local, value);
  if (local > limits_.max_varint_bytes) {
    fail(ErrorCode::LimitExceeded,
         "varint exceeds StreamLimits::max_varint_bytes");
  }
  pos_ += local;
  return value;
}

int64_t SectionCursor::read_svarint() {
  return zigzag_decode(read_uvarint());
}

std::string_view SectionCursor::read_string_view(bool require_utf8) {
  const uint64_t len = read_uvarint();
  if (len > limits_.max_string_bytes) {
    fail(ErrorCode::LimitExceeded,
         "string length exceeds StreamLimits::max_string_bytes");
  }
  ByteSpan raw = read_bytes(len);
  if (require_utf8 && !is_valid_utf8(raw)) {
    fail(ErrorCode::MalformedFile, "string is not valid UTF-8");
  }
  return std::string_view(reinterpret_cast<const char*>(raw.data()),
                          static_cast<std::size_t>(len));
}

std::string SectionCursor::read_string(bool require_utf8) {
  const std::string_view v = read_string_view(require_utf8);
  return std::string(v.data(), v.size());
}

}  // namespace io
}  // namespace qbin
