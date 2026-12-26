// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 extension wire primitives (Run 3, A25).
//
// Shared by the adapter (136-138), fast-weight (144-146), trace (104-106),
// integrity (6-7) and instant-training checkpoint (120-127) section codecs.
// Layout rules follow docs/spec/qbin-v3.md sections 1, 5, 6 and 8:
//   * little-endian fixed-width fields, no implicit padding in records;
//   * records are explicit field serialization (safe on any host);
//   * reserved bytes must be zero;
//   * all offsets/sizes are checked for overflow before use;
//   * CRC32C is Castagnoli (poly 0x82F63B78) and CRC32 is IEEE (0xEDB88320),
//     reflected, init 0xFFFFFFFF, final XOR 0xFFFFFFFF.
//
// This header is self-contained (C++17 standard library only).

#ifndef QWAN_QBIN_V3_WIRE_HPP
#define QWAN_QBIN_V3_WIRE_HPP

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <functional>
#include <limits>
#include <string>
#include <utility>
#include <vector>

namespace qbin {
namespace v3 {

// ---------------------------------------------------------------------------
// Section IDs, kinds and alignment (qbin-v3.md section 6.3)
// ---------------------------------------------------------------------------

namespace section_id {
constexpr uint32_t kIntegrityManifest = 6;
constexpr uint32_t kSignatures = 7;

constexpr uint32_t kTraceConfig = 104;
constexpr uint32_t kTraceEvents = 105;
constexpr uint32_t kTraceData = 106;

constexpr uint32_t kTrainState = 120;
constexpr uint32_t kTrainCheckpointDirectory = 121;
constexpr uint32_t kTrainCheckpointData = 122;
constexpr uint32_t kTrainOptimizerState = 123;
constexpr uint32_t kTrainDeltaDirectory = 124;
constexpr uint32_t kTrainDeltaData = 125;
constexpr uint32_t kTrainRollback = 126;
constexpr uint32_t kTrainHistory = 127;

constexpr uint32_t kAdapterConfig = 136;
constexpr uint32_t kAdapterDirectory = 137;
constexpr uint32_t kAdapterData = 138;

constexpr uint32_t kFastWeightConfig = 144;
constexpr uint32_t kFastWeightDirectory = 145;
constexpr uint32_t kFastWeightData = 146;
}  // namespace section_id

namespace section_kind {
constexpr uint16_t kControlIntegrity = 9;
constexpr uint16_t kAdapters = 13;
constexpr uint16_t kFastWeights = 14;
constexpr uint16_t kRuntimeCaches = 15;
constexpr uint16_t kTrainingState = 16;
}  // namespace section_kind

namespace section_flags {
constexpr uint16_t kRequired = 1u << 0;
constexpr uint16_t kBlob = 1u << 1;
constexpr uint16_t kStreaming = 1u << 3;
constexpr uint16_t kKnownMask = kRequired | kBlob | kStreaming;
}  // namespace section_flags

constexpr uint32_t kPayloadVersion1 = 1;
constexpr uint32_t kAlignment = 64;
constexpr uint32_t kUint32Max = 0xFFFFFFFFu;
constexpr uint64_t kUint64Max = 0xFFFFFFFFFFFFFFFFull;

// Optional validator for section-2 string IDs used by descriptors.
using StringIdValidator = std::function<bool(uint32_t)>;

inline bool is_power_of_two(uint64_t v) noexcept {
  return v != 0 && (v & (v - 1)) == 0;
}

inline bool checked_add(uint64_t a, uint64_t b, uint64_t& out) noexcept {
  if (b > std::numeric_limits<uint64_t>::max() - a) return false;
  out = a + b;
  return true;
}

inline bool checked_mul(uint64_t a, uint64_t b, uint64_t& out) noexcept {
  if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) return false;
  out = a * b;
  return true;
}

// Rounds `v` up to a multiple of `alignment` (power of two). Returns false on
// overflow or invalid alignment.
inline bool align_up(uint64_t v, uint64_t alignment, uint64_t& out) noexcept {
  if (!is_power_of_two(alignment)) return false;
  const uint64_t mask = alignment - 1;
  uint64_t added = 0;
  if (!checked_add(v, mask, added)) return false;
  out = added & ~mask;
  return true;
}

inline bool all_zero(const uint8_t* data, size_t size) noexcept {
  if (data == nullptr) return size == 0;
  for (size_t i = 0; i < size; ++i) {
    if (data[i] != 0) return false;
  }
  return true;
}

struct ByteView {
  const uint8_t* data = nullptr;
  size_t size = 0;

  ByteView() = default;
  ByteView(const uint8_t* p, size_t n) : data(p), size(n) {}
  ByteView(const std::vector<uint8_t>& v)
      : data(v.data()), size(v.size()) {}

  bool empty() const noexcept { return size == 0; }
  const uint8_t* begin() const noexcept { return data; }
  const uint8_t* end() const noexcept { return data ? data + size : nullptr; }
  uint8_t operator[](size_t i) const noexcept { return data[i]; }

  bool sub(size_t off, size_t len, ByteView& out) const noexcept {
    if (off > size || len > size - off) return false;
    if (data == nullptr && len != 0) return false;
    out = ByteView(data + off, len);
    return true;
  }
};

// ---------------------------------------------------------------------------
// Little-endian scalar access
// ---------------------------------------------------------------------------

inline uint16_t load_u16(const uint8_t* p) noexcept {
  return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                               (static_cast<uint16_t>(p[1]) << 8));
}
inline uint32_t load_u32(const uint8_t* p) noexcept {
  return static_cast<uint32_t>(p[0]) |
         (static_cast<uint32_t>(p[1]) << 8) |
         (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}
inline uint64_t load_u64(const uint8_t* p) noexcept {
  return static_cast<uint64_t>(p[0]) |
         (static_cast<uint64_t>(p[1]) << 8) |
         (static_cast<uint64_t>(p[2]) << 16) |
         (static_cast<uint64_t>(p[3]) << 24) |
         (static_cast<uint64_t>(p[4]) << 32) |
         (static_cast<uint64_t>(p[5]) << 40) |
         (static_cast<uint64_t>(p[6]) << 48) |
         (static_cast<uint64_t>(p[7]) << 56);
}
inline float load_f32(const uint8_t* p) noexcept {
  const uint32_t bits = load_u32(p);
  float v = 0.0f;
  std::memcpy(&v, &bits, sizeof(v));
  return v;
}
inline double load_f64(const uint8_t* p) noexcept {
  const uint64_t bits = load_u64(p);
  double v = 0.0;
  std::memcpy(&v, &bits, sizeof(v));
  return v;
}
inline void store_u16(uint8_t* p, uint16_t v) noexcept {
  p[0] = static_cast<uint8_t>(v & 0xFFu);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}
inline void store_u32(uint8_t* p, uint32_t v) noexcept {
  for (int i = 0; i < 4; ++i) {
    p[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
  }
}
inline void store_u64(uint8_t* p, uint64_t v) noexcept {
  for (int i = 0; i < 8; ++i) {
    p[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
  }
}
inline void store_f32(uint8_t* p, float v) noexcept {
  uint32_t bits = 0;
  std::memcpy(&bits, &v, sizeof(bits));
  store_u32(p, bits);
}
inline void store_f64(uint8_t* p, double v) noexcept {
  uint64_t bits = 0;
  std::memcpy(&bits, &v, sizeof(bits));
  store_u64(p, bits);
}

// ---------------------------------------------------------------------------
// Dtype codes and packed byte sizes (qbin-v3.md section 11.3)
// ---------------------------------------------------------------------------

namespace dtype {
constexpr uint16_t kReserved = 0;
constexpr uint16_t kF32 = 1;
constexpr uint16_t kF16 = 2;
constexpr uint16_t kI8 = 3;
constexpr uint16_t kI4 = 4;
constexpr uint16_t kI32 = 5;
constexpr uint16_t kU8 = 6;
constexpr uint16_t kBF16 = 7;
constexpr uint16_t kI16 = 8;
constexpr uint16_t kU16 = 9;
constexpr uint16_t kU32 = 10;
constexpr uint16_t kI64 = 11;
constexpr uint16_t kU64 = 12;
constexpr uint16_t kF8E4M3 = 13;
constexpr uint16_t kF8E5M2 = 14;
constexpr uint16_t kI2 = 15;
constexpr uint16_t kI3 = 16;
constexpr uint16_t kU2 = 17;
constexpr uint16_t kU3 = 18;
constexpr uint16_t kU4 = 19;
constexpr uint16_t kMax = 19;
}  // namespace dtype

inline bool valid_dtype(uint16_t code) noexcept {
  return code >= 1 && code <= dtype::kMax;
}

// Returns bit width per element, or 0 for invalid codes.
inline uint32_t dtype_bits(uint16_t code) noexcept {
  switch (code) {
    case dtype::kF32: case dtype::kI32: case dtype::kU32: return 32;
    case dtype::kF16: case dtype::kBF16: case dtype::kI16:
    case dtype::kU16: return 16;
    case dtype::kI8: case dtype::kU8: case dtype::kF8E4M3:
    case dtype::kF8E5M2: return 8;
    case dtype::kI4: case dtype::kU4: return 4;
    case dtype::kI2: case dtype::kU2: return 2;
    case dtype::kI3: case dtype::kU3: return 3;
    case dtype::kI64: case dtype::kU64: return 64;
    default: return 0;
  }
}

// Packed byte size for `elems` logical elements (section 11.3 formulas),
// checked for overflow. Returns false for invalid dtype.
inline bool packed_dtype_bytes(uint16_t code, uint64_t elems,
                               uint64_t& out) noexcept {
  switch (code) {
    case dtype::kF32: case dtype::kI32: case dtype::kU32:
      return checked_mul(elems, 4u, out);
    case dtype::kF16: case dtype::kBF16: case dtype::kI16:
    case dtype::kU16:
      return checked_mul(elems, 2u, out);
    case dtype::kI8: case dtype::kU8: case dtype::kF8E4M3:
    case dtype::kF8E5M2:
      out = elems;
      return true;
    case dtype::kI64: case dtype::kU64:
      return checked_mul(elems, 8u, out);
    case dtype::kI4: case dtype::kU4:
      if (elems > kUint64Max - 1u) return false;
      out = (elems + 1u) / 2u;
      return true;
    case dtype::kI2: case dtype::kU2:
      if (elems > kUint64Max - 3u) return false;
      out = (elems + 3u) / 4u;
      return true;
    case dtype::kI3: case dtype::kU3: {
      uint64_t bits = 0;
      if (elems > kUint64Max / 3u) return false;
      bits = elems * 3u;
      if (bits > kUint64Max - 7u) return false;
      out = (bits + 7u) / 8u;
      return true;
    }
    default:
      return false;
  }
}

// Returns the number of bytes per element for unpacked dtypes (0 for packed).
inline uint32_t dtype_storage_width(uint16_t code) noexcept {
  if (code == dtype::kI4 || code == dtype::kU4 || code == dtype::kI2 ||
      code == dtype::kU2 || code == dtype::kI3 || code == dtype::kU3) {
    return 0;
  }
  const uint32_t bits = dtype_bits(code);
  return bits == 0 ? 0 : bits / 8u;
}

inline bool dtype_is_float(uint16_t code) noexcept {
  return code == dtype::kF32 || code == dtype::kF16 ||
         code == dtype::kBF16 || code == dtype::kF8E4M3 ||
         code == dtype::kF8E5M2;
}

inline bool dtype_is_packed_subbyte(uint16_t code) noexcept {
  return code == dtype::kI4 || code == dtype::kU4 || code == dtype::kI2 ||
         code == dtype::kU2 || code == dtype::kI3 || code == dtype::kU3;
}

// ---------------------------------------------------------------------------
// CRC32C / CRC32 (qbin-v3.md section 5.1)
// ---------------------------------------------------------------------------

namespace detail {
inline const uint32_t* crc32c_table() noexcept {
  static const uint32_t* table = [] {
    static uint32_t t[256];
    for (uint32_t i = 0; i < 256; ++i) {
      uint32_t c = i;
      for (int k = 0; k < 8; ++k) {
        c = (c & 1u) ? ((c >> 1) ^ 0x82F63B78u) : (c >> 1);
      }
      t[i] = c;
    }
    return t;
  }();
  return table;
}
inline const uint32_t* crc32_table() noexcept {
  static const uint32_t* table = [] {
    static uint32_t t[256];
    for (uint32_t i = 0; i < 256; ++i) {
      uint32_t c = i;
      for (int k = 0; k < 8; ++k) {
        c = (c & 1u) ? ((c >> 1) ^ 0xEDB88320u) : (c >> 1);
      }
      t[i] = c;
    }
    return t;
  }();
  return table;
}
}  // namespace detail

inline uint32_t crc32c_update(uint32_t crc, const uint8_t* data,
                              size_t len) noexcept {
  const uint32_t* table = detail::crc32c_table();
  uint32_t state = crc ^ 0xFFFFFFFFu;
  if (data != nullptr) {
    for (size_t i = 0; i < len; ++i) {
      state = table[(state ^ data[i]) & 0xFFu] ^ (state >> 8);
    }
  }
  return state ^ 0xFFFFFFFFu;
}

inline uint32_t crc32_update(uint32_t crc, const uint8_t* data,
                             size_t len) noexcept {
  const uint32_t* table = detail::crc32_table();
  uint32_t state = crc ^ 0xFFFFFFFFu;
  if (data != nullptr) {
    for (size_t i = 0; i < len; ++i) {
      state = table[(state ^ data[i]) & 0xFFu] ^ (state >> 8);
    }
  }
  return state ^ 0xFFFFFFFFu;
}

inline uint32_t crc32c_bytes(const uint8_t* data, size_t len) noexcept {
  return crc32c_update(0, data, len);
}
inline uint32_t crc32c_bytes(ByteView v) noexcept {
  return crc32c_bytes(v.data, v.size);
}
inline uint32_t crc32_bytes(const uint8_t* data, size_t len) noexcept {
  return crc32_update(0, data, len);
}
inline uint32_t crc32_bytes(ByteView v) noexcept {
  return crc32_bytes(v.data, v.size);
}

// ---------------------------------------------------------------------------
// Growable deterministic writer
// ---------------------------------------------------------------------------

class ByteWriter {
 public:
  ByteWriter() = default;
  explicit ByteWriter(size_t reserve_bytes) { bytes_.reserve(reserve_bytes); }

  void u8(uint8_t v) { bytes_.push_back(v); }
  void u16(uint16_t v) {
    bytes_.push_back(static_cast<uint8_t>(v & 0xFFu));
    bytes_.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
  }
  void u32(uint32_t v) {
    for (int i = 0; i < 4; ++i) {
      bytes_.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
    }
  }
  void u64(uint64_t v) {
    for (int i = 0; i < 8; ++i) {
      bytes_.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
    }
  }
  void f32(float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    u32(bits);
  }
  void f64(double v) {
    uint64_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    u64(bits);
  }
  void bytes(const uint8_t* data, size_t size) {
    if (size != 0) bytes_.insert(bytes_.end(), data, data + size);
  }
  void bytes(ByteView v) { bytes(v.data, v.size); }
  void zeros(size_t count) { bytes_.insert(bytes_.end(), count, 0); }
  void jump_to(size_t offset) {
    if (offset > bytes_.size()) bytes_.insert(bytes_.end(), offset - bytes_.size(), 0);
  }
  bool align_to(uint64_t alignment) {
    uint64_t target = 0;
    if (!align_up(static_cast<uint64_t>(bytes_.size()), alignment, target)) {
      return false;
    }
    if (target > static_cast<uint64_t>(bytes_.size())) {
      if (target > std::numeric_limits<size_t>::max()) return false;
      bytes_.insert(bytes_.end(), static_cast<size_t>(target) - bytes_.size(), 0);
    }
    return true;
  }
  void patch_u32(size_t offset, uint32_t v) {
    if (offset <= bytes_.size() && bytes_.size() - offset >= 4) {
      store_u32(bytes_.data() + offset, v);
    }
  }
  void patch_u64(size_t offset, uint64_t v) {
    if (offset <= bytes_.size() && bytes_.size() - offset >= 8) {
      store_u64(bytes_.data() + offset, v);
    }
  }
  size_t size() const noexcept { return bytes_.size(); }
  bool empty() const noexcept { return bytes_.empty(); }
  const uint8_t* data() const noexcept { return bytes_.data(); }
  uint8_t* data() noexcept { return bytes_.data(); }
  ByteView view() const noexcept { return ByteView(bytes_); }
  const std::vector<uint8_t>& buffer() const noexcept { return bytes_; }
  std::vector<uint8_t> take() noexcept { return std::move(bytes_); }
  void clear() noexcept { bytes_.clear(); }
  void resize(size_t n) { bytes_.resize(n, 0); }

 private:
  std::vector<uint8_t> bytes_;
};

// ---------------------------------------------------------------------------
// Bounds-checked deterministic reader
// ---------------------------------------------------------------------------

class ByteReader {
 public:
  ByteReader() = default;
  explicit ByteReader(ByteView view) : view_(view) {}

  void reset(ByteView view) {
    view_ = view;
    pos_ = 0;
    failed_ = false;
  }
  bool failed() const noexcept { return failed_; }
  bool ok() const noexcept { return !failed_; }
  size_t pos() const noexcept { return pos_; }
  size_t remaining() const noexcept {
    return pos_ <= view_.size ? view_.size - pos_ : 0;
  }
  bool at_end() const noexcept { return !failed_ && pos_ == view_.size; }
  const uint8_t* cursor() const noexcept {
    return view_.data != nullptr ? view_.data + pos_ : nullptr;
  }

  void fail() noexcept { failed_ = true; }

  bool need(size_t n) noexcept {
    if (failed_ || pos_ > view_.size || n > view_.size - pos_) {
      failed_ = true;
      return false;
    }
    return true;
  }

  uint8_t u8() {
    if (!need(1)) return 0;
    return view_.data[pos_++];
  }
  uint16_t u16() {
    if (!need(2)) return 0;
    const uint16_t v = load_u16(view_.data + pos_);
    pos_ += 2;
    return v;
  }
  uint32_t u32() {
    if (!need(4)) return 0;
    const uint32_t v = load_u32(view_.data + pos_);
    pos_ += 4;
    return v;
  }
  uint64_t u64() {
    if (!need(8)) return 0;
    const uint64_t v = load_u64(view_.data + pos_);
    pos_ += 8;
    return v;
  }
  float f32() {
    if (!need(4)) return 0.0f;
    const float v = load_f32(view_.data + pos_);
    pos_ += 4;
    return v;
  }
  double f64() {
    if (!need(8)) return 0.0;
    const double v = load_f64(view_.data + pos_);
    pos_ += 8;
    return v;
  }
  bool bytes(size_t n, ByteView& out) {
    if (!need(n)) return false;
    out = ByteView(view_.data + pos_, n);
    pos_ += n;
    return true;
  }
  bool skip(size_t n) { return need(n) && (pos_ += n, true); }
  bool expect_zero(size_t n) {
    ByteView z;
    if (!bytes(n, z)) return false;
    return all_zero(z.data, z.size);
  }
  bool expect_at_end() {
    if (failed_ || pos_ != view_.size) {
      failed_ = true;
      return false;
    }
    return true;
  }

 private:
  ByteView view_;
  size_t pos_ = 0;
  bool failed_ = false;
};

// ---------------------------------------------------------------------------
// Validation helpers and encoded section descriptor
// ---------------------------------------------------------------------------

inline bool set_error(std::string* error, const char* code,
                      const std::string& detail) {
  if (error != nullptr) {
    *error = std::string(code) + ": " + detail;
  }
  return false;
}

inline bool check_string_id(StringIdValidator* validator, uint32_t id,
                            const char* field, std::string* error,
                            bool allow_zero) {
  if (id == 0) {
    if (allow_zero) return true;
    return set_error(error, "bad_string_id",
                     std::string(field) + " must be a non-empty string id");
  }
  if (validator != nullptr && *validator && !(*validator)(id)) {
    return set_error(error, "bad_string_id",
                     std::string(field) + " references unknown string id " +
                         std::to_string(id));
  }
  return true;
}

inline bool check_reserved_zero(const uint8_t* data, size_t offset, size_t size,
                                const char* field, std::string* error) {
  if (!all_zero(data + offset, size)) {
    return set_error(error, "invalid_reserved",
                     std::string(field) + " must be zero");
  }
  return true;
}

// One section payload ready to be handed to a v3 writer. The writer supplies
// the absolute file offset/alignment and copies the directory CRC fields.
struct EncodedSection {
  uint32_t id = 0;
  uint16_t kind = 0;
  uint16_t flags = 0;
  uint32_t payload_version = kPayloadVersion1;
  uint32_t alignment = kAlignment;
  uint64_t count = 0;
  // Optional absolute file offset, filled by the container writer after
  // layout. Zero means "not laid out yet".
  uint64_t offset = 0;
  std::vector<uint8_t> payload;
  uint32_t crc32c = 0;
  uint32_t crc32 = 0;
};

inline EncodedSection make_section(uint32_t id, uint16_t kind,
                                   uint16_t flags, uint64_t count,
                                   std::vector<uint8_t> payload,
                                   uint32_t payload_version = kPayloadVersion1,
                                   uint32_t alignment = kAlignment) {
  EncodedSection s;
  s.id = id;
  s.kind = kind;
  s.flags = flags;
  s.payload_version = payload_version;
  s.alignment = alignment;
  s.count = count;
  s.payload = std::move(payload);
  s.crc32c = crc32c_bytes(s.payload.data(), s.payload.size());
  s.crc32 = crc32_bytes(s.payload.data(), s.payload.size());
  return s;
}

// Finds a section by id in a section-slice vector.
struct RawSection {
  uint32_t id = 0;
  uint16_t kind = 0;
  uint16_t flags = 0;
  uint64_t count = 0;
  uint64_t offset = 0;  // optional absolute file offset (0 = unknown)
  ByteView payload;
};

inline const RawSection* find_raw_section(const std::vector<RawSection>& sections,
                                          uint32_t id) noexcept {
  for (const RawSection& s : sections) {
    if (s.id == id) return &s;
  }
  return nullptr;
}

// Converts an EncodedSection collection into read-only raw section views.
inline std::vector<RawSection> to_raw_sections(
    const std::vector<EncodedSection>& sections) {
  std::vector<RawSection> out;
  out.reserve(sections.size());
  for (const EncodedSection& s : sections) {
    RawSection r;
    r.id = s.id;
    r.kind = s.kind;
    r.flags = s.flags;
    r.count = s.count;
    r.offset = s.offset;
    r.payload = ByteView(s.payload);
    out.push_back(r);
  }
  return out;
}

}  // namespace v3
}  // namespace qbin

#endif  // QWAN_QBIN_V3_WIRE_HPP
