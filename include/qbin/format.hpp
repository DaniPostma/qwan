#pragma once

// QWAN qbin v2 format core: constants, on-disk record structs, endian and
// alignment helpers, bounds-checked views, and header/footer/table
// serialization. Binary layout authority: docs/spec/qbin-v2.md.

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

#include "qbin/version.hpp"

namespace qbin {

// ---------------------------------------------------------------------------
// Format constants (docs/spec/qbin-v2.md sections 2-6)
// ---------------------------------------------------------------------------

constexpr std::size_t kHeaderSize = 128;
constexpr std::size_t kFooterSize = 64;
constexpr std::size_t kSectionEntrySize = 64;
constexpr std::size_t kHeaderSizeV2 = kHeaderSize;
constexpr std::size_t kDirectoryEntrySize = kSectionEntrySize;
constexpr std::uint64_t kDirectoryOffset = 128;
constexpr std::uint32_t kMaxSectionCount = 4096;
constexpr std::uint32_t kChecksumAlgCrc32c = 1;
constexpr std::uint32_t kMinSectionAlignment = 64;
constexpr std::uint32_t kDefaultSectionAlignment = 64;
constexpr std::uint32_t kSectionPayloadVersion = 1;

// Magic byte strings, including the trailing NUL padding bytes that are part
// of the on-disk 8-byte fields.
inline constexpr std::array<std::uint8_t, 8> kHeaderMagic = {
    0x51, 0x57, 0x42, 0x49, 0x4E, 0x32, 0x00, 0x00};  // "QWBIN2\0\0"
inline constexpr std::array<std::uint8_t, 8> kFooterMagic = {
    0x51, 0x57, 0x46, 0x54, 0x52, 0x32, 0x00, 0x00};  // "QWFTR2\0\0"
inline constexpr std::array<std::uint8_t, 8> kFooterEndMagic = {
    0x51, 0x45, 0x4E, 0x44, 0x32, 0x00, 0x00, 0x00};  // "QEND2\0\0\0"

// Header flags (section 3).
namespace header_flags {
constexpr std::uint32_t kLe = 1u << 0;
constexpr std::uint32_t kZeroCopyClean = 1u << 1;
constexpr std::uint32_t kStrictChecksums = 1u << 2;
constexpr std::uint32_t kDeterministicBuild = 1u << 3;
constexpr std::uint32_t kKnownMask = 0xFu;
constexpr std::uint32_t kRequiredMask = kLe | kZeroCopyClean;
}  // namespace header_flags

// Informational feature presence bits (section 3). Readers MUST use the
// directory, not these bits.
namespace feature_bits {
constexpr std::uint64_t kMeta = 1ull << 0;
constexpr std::uint64_t kStrings = 1ull << 1;
constexpr std::uint64_t kTokenizer = 1ull << 2;
constexpr std::uint64_t kTensors = 1ull << 3;
constexpr std::uint64_t kGraph = 1ull << 4;
constexpr std::uint64_t kIndex = 1ull << 5;
constexpr std::uint64_t kPatterns = 1ull << 6;
constexpr std::uint64_t kReasoning = 1ull << 7;
constexpr std::uint64_t kKnownMask = 0xFFull;
}  // namespace feature_bits

// ---------------------------------------------------------------------------
// Little-endian scalar helpers (endian-independent)
// ---------------------------------------------------------------------------

inline std::uint16_t read_le16(const std::uint8_t* p) noexcept {
    return static_cast<std::uint16_t>(p[0]) |
           static_cast<std::uint16_t>(static_cast<std::uint16_t>(p[1]) << 8);
}

inline std::uint32_t read_le32(const std::uint8_t* p) noexcept {
    return static_cast<std::uint32_t>(p[0]) |
           (static_cast<std::uint32_t>(p[1]) << 8) |
           (static_cast<std::uint32_t>(p[2]) << 16) |
           (static_cast<std::uint32_t>(p[3]) << 24);
}

inline std::uint64_t read_le64(const std::uint8_t* p) noexcept {
    return static_cast<std::uint64_t>(p[0]) |
           (static_cast<std::uint64_t>(p[1]) << 8) |
           (static_cast<std::uint64_t>(p[2]) << 16) |
           (static_cast<std::uint64_t>(p[3]) << 24) |
           (static_cast<std::uint64_t>(p[4]) << 32) |
           (static_cast<std::uint64_t>(p[5]) << 40) |
           (static_cast<std::uint64_t>(p[6]) << 48) |
           (static_cast<std::uint64_t>(p[7]) << 56);
}

inline std::int16_t read_le_i16(const std::uint8_t* p) noexcept {
    const std::uint16_t u = read_le16(p);
    std::int16_t v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}

inline std::int32_t read_le_i32(const std::uint8_t* p) noexcept {
    const std::uint32_t u = read_le32(p);
    std::int32_t v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}

inline std::int64_t read_le_i64(const std::uint8_t* p) noexcept {
    const std::uint64_t u = read_le64(p);
    std::int64_t v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}

inline float read_le_f32(const std::uint8_t* p) noexcept {
    const std::uint32_t u = read_le32(p);
    float v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}

inline double read_le_f64(const std::uint8_t* p) noexcept {
    const std::uint64_t u = read_le64(p);
    double v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}

inline void write_le16(std::uint8_t* p, std::uint16_t v) noexcept {
    p[0] = static_cast<std::uint8_t>(v & 0xFFu);
    p[1] = static_cast<std::uint8_t>((v >> 8) & 0xFFu);
}

inline void write_le32(std::uint8_t* p, std::uint32_t v) noexcept {
    p[0] = static_cast<std::uint8_t>(v & 0xFFu);
    p[1] = static_cast<std::uint8_t>((v >> 8) & 0xFFu);
    p[2] = static_cast<std::uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<std::uint8_t>((v >> 24) & 0xFFu);
}

inline void write_le64(std::uint8_t* p, std::uint64_t v) noexcept {
    for (int i = 0; i < 8; ++i) {
        p[i] = static_cast<std::uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

inline void write_le_i16(std::uint8_t* p, std::int16_t v) noexcept {
    std::uint16_t u;
    std::memcpy(&u, &v, sizeof(u));
    write_le16(p, u);
}

inline void write_le_i32(std::uint8_t* p, std::int32_t v) noexcept {
    std::uint32_t u;
    std::memcpy(&u, &v, sizeof(u));
    write_le32(p, u);
}

inline void write_le_i64(std::uint8_t* p, std::int64_t v) noexcept {
    std::uint64_t u;
    std::memcpy(&u, &v, sizeof(u));
    write_le64(p, u);
}

inline void write_le_f32(std::uint8_t* p, float v) noexcept {
    std::uint32_t u;
    std::memcpy(&u, &v, sizeof(u));
    write_le32(p, u);
}

inline void write_le_f64(std::uint8_t* p, double v) noexcept {
    std::uint64_t u;
    std::memcpy(&u, &v, sizeof(u));
    write_le64(p, u);
}

// ---------------------------------------------------------------------------
// Overflow-safe arithmetic and alignment helpers
// ---------------------------------------------------------------------------

inline bool checked_add(std::uint64_t a, std::uint64_t b,
                        std::uint64_t& out) noexcept {
    if (a > UINT64_MAX - b) return false;
    out = a + b;
    return true;
}

inline bool checked_mul(std::uint64_t a, std::uint64_t b,
                        std::uint64_t& out) noexcept {
    if (a != 0 && b > UINT64_MAX / a) return false;
    out = a * b;
    return true;
}

inline bool is_power_of_two(std::uint64_t v) noexcept {
    return v != 0 && (v & (v - 1)) == 0;
}

// Round `value` up to a multiple of `alignment` (a power of two). Returns
// false on invalid alignment (0 or non-power-of-two) or overflow.
inline bool align_up(std::uint64_t value, std::uint64_t alignment,
                     std::uint64_t& out) noexcept {
    if (!is_power_of_two(alignment)) return false;
    const std::uint64_t mask = alignment - 1;
    if (value > UINT64_MAX - mask) return false;
    out = (value + mask) & ~mask;
    return true;
}

// Spec formula: align64(x) = (x + 63) & ~63. Callers validating untrusted
// values must use align_up() to detect overflow.
inline constexpr std::uint64_t align64(std::uint64_t x) noexcept {
    return (x + 63u) & ~std::uint64_t(63u);
}

// ---------------------------------------------------------------------------
// Bounds-checked immutable byte view
// ---------------------------------------------------------------------------

class ByteView {
   public:
    ByteView() noexcept = default;
    ByteView(const std::uint8_t* data, std::size_t size) noexcept
        : data_(data), size_(size) {}
    ByteView(const void* data, std::size_t size) noexcept
        : data_(static_cast<const std::uint8_t*>(data)), size_(size) {}

    template <std::size_t N>
    explicit ByteView(const std::array<std::uint8_t, N>& a) noexcept
        : data_(a.data()), size_(N) {}

    explicit ByteView(const std::vector<std::uint8_t>& v) noexcept
        : data_(v.data()), size_(v.size()) {}

    static ByteView from_string(std::string_view s) noexcept {
        return ByteView(reinterpret_cast<const std::uint8_t*>(s.data()),
                        s.size());
    }

    const std::uint8_t* data() const noexcept { return data_; }
    std::size_t size() const noexcept { return size_; }
    bool empty() const noexcept { return size_ == 0; }

    const std::uint8_t* begin() const noexcept { return data_; }
    const std::uint8_t* end() const noexcept {
        return data_ ? data_ + size_ : nullptr;
    }

    // True iff [offset, offset + length) lies inside this view. Rejects
    // overflow in offset + length.
    bool contains(std::size_t offset, std::size_t length) const noexcept {
        if (offset > size_) return false;
        return length <= size_ - offset;
    }

    // Bounds-checked subview.
    bool slice(std::size_t offset, std::size_t length,
               ByteView& out) const noexcept {
        if (!contains(offset, length)) return false;
        out = ByteView(data_ ? data_ + offset : nullptr, length);
        return true;
    }

    // Bounds-checked scalar reads. Return false if out of bounds.
    bool read_u8(std::size_t offset, std::uint8_t& out) const noexcept {
        if (!contains(offset, 1)) return false;
        out = data_[offset];
        return true;
    }
    bool read_le16(std::size_t offset, std::uint16_t& out) const noexcept;
    bool read_le32(std::size_t offset, std::uint32_t& out) const noexcept;
    bool read_le64(std::size_t offset, std::uint64_t& out) const noexcept;

   private:
    const std::uint8_t* data_ = nullptr;
    std::size_t size_ = 0;
};

inline bool ByteView::read_le16(std::size_t offset,
                                std::uint16_t& out) const noexcept {
    if (!contains(offset, 2)) return false;
    out = qbin::read_le16(data_ + offset);
    return true;
}

inline bool ByteView::read_le32(std::size_t offset,
                                std::uint32_t& out) const noexcept {
    if (!contains(offset, 4)) return false;
    out = qbin::read_le32(data_ + offset);
    return true;
}

inline bool ByteView::read_le64(std::size_t offset,
                                std::uint64_t& out) const noexcept {
    if (!contains(offset, 8)) return false;
    out = qbin::read_le64(data_ + offset);
    return true;
}

// ---------------------------------------------------------------------------
// On-disk records (natural layout on little-endian hosts, no padding).
// Serialization/parsing below is explicit and independent of host endianness.
// ---------------------------------------------------------------------------

struct Header {
    std::array<std::uint8_t, 8> magic{};
    std::uint16_t version_major = kQbinVersion.major;
    std::uint16_t version_minor = kQbinVersion.minor;
    std::uint32_t header_size = static_cast<std::uint32_t>(kHeaderSize);
    std::uint32_t section_count = 0;
    std::uint32_t flags = header_flags::kLe | header_flags::kZeroCopyClean;
    std::uint32_t checksum_alg = kChecksumAlgCrc32c;
    std::uint32_t header_crc32c = 0;
    std::uint64_t directory_offset = kDirectoryOffset;
    std::uint64_t directory_size = 0;
    std::uint32_t directory_crc32c = 0;
    std::uint32_t reserved0 = 0;
    std::uint64_t file_size = 0;
    std::uint64_t footer_offset = 0;
    std::uint64_t created_unix = 0;
    std::uint64_t feature_bits = 0;
    std::uint64_t first_section_offset = 0;
    std::uint64_t reserved1 = 0;
    std::uint64_t reserved2 = 0;
    std::uint64_t reserved3 = 0;
    std::uint64_t reserved4 = 0;
};

struct Footer {
    std::array<std::uint8_t, 8> magic{};
    std::uint32_t footer_size = static_cast<std::uint32_t>(kFooterSize);
    std::uint32_t checksum_alg = kChecksumAlgCrc32c;
    std::uint64_t directory_offset = kDirectoryOffset;
    std::uint64_t directory_size = 0;
    std::uint32_t directory_crc32c = 0;
    std::uint32_t footer_crc32c = 0;
    std::uint64_t file_size = 0;
    std::uint32_t file_crc32c = 0;
    std::uint32_t reserved = 0;
    std::array<std::uint8_t, 8> end_magic{};
};

struct SectionEntry {
    std::uint32_t id = 0;
    std::uint16_t kind = 0;
    std::uint16_t flags = 0;
    std::uint64_t offset = 0;
    std::uint64_t size = 0;
    std::uint64_t count = 0;
    std::uint32_t crc32c = 0;
    std::uint32_t crc32 = 0;
    std::uint32_t alignment = kDefaultSectionAlignment;
    std::uint32_t payload_version = kSectionPayloadVersion;
    std::uint64_t reserved0 = 0;
    std::uint64_t reserved1 = 0;
};

static_assert(std::is_standard_layout<Header>::value, "Header must be POD");
static_assert(std::is_standard_layout<Footer>::value, "Footer must be POD");
static_assert(std::is_standard_layout<SectionEntry>::value,
              "SectionEntry must be POD");
static_assert(sizeof(Header) == kHeaderSize, "Header must be 128 bytes");
static_assert(sizeof(Footer) == kFooterSize, "Footer must be 64 bytes");
static_assert(sizeof(SectionEntry) == kSectionEntrySize,
              "SectionEntry must be 64 bytes");

static_assert(offsetof(Header, magic) == 0, "header offset");
static_assert(offsetof(Header, version_major) == 8, "header offset");
static_assert(offsetof(Header, version_minor) == 10, "header offset");
static_assert(offsetof(Header, header_size) == 12, "header offset");
static_assert(offsetof(Header, section_count) == 16, "header offset");
static_assert(offsetof(Header, flags) == 20, "header offset");
static_assert(offsetof(Header, checksum_alg) == 24, "header offset");
static_assert(offsetof(Header, header_crc32c) == 28, "header offset");
static_assert(offsetof(Header, directory_offset) == 32, "header offset");
static_assert(offsetof(Header, directory_size) == 40, "header offset");
static_assert(offsetof(Header, directory_crc32c) == 48, "header offset");
static_assert(offsetof(Header, reserved0) == 52, "header offset");
static_assert(offsetof(Header, file_size) == 56, "header offset");
static_assert(offsetof(Header, footer_offset) == 64, "header offset");
static_assert(offsetof(Header, created_unix) == 72, "header offset");
static_assert(offsetof(Header, feature_bits) == 80, "header offset");
static_assert(offsetof(Header, first_section_offset) == 88, "header offset");
static_assert(offsetof(Header, reserved1) == 96, "header offset");
static_assert(offsetof(Header, reserved4) == 120, "header offset");

static_assert(offsetof(Footer, magic) == 0, "footer offset");
static_assert(offsetof(Footer, footer_size) == 8, "footer offset");
static_assert(offsetof(Footer, checksum_alg) == 12, "footer offset");
static_assert(offsetof(Footer, directory_offset) == 16, "footer offset");
static_assert(offsetof(Footer, directory_size) == 24, "footer offset");
static_assert(offsetof(Footer, directory_crc32c) == 32, "footer offset");
static_assert(offsetof(Footer, footer_crc32c) == 36, "footer offset");
static_assert(offsetof(Footer, file_size) == 40, "footer offset");
static_assert(offsetof(Footer, file_crc32c) == 48, "footer offset");
static_assert(offsetof(Footer, reserved) == 52, "footer offset");
static_assert(offsetof(Footer, end_magic) == 56, "footer offset");

static_assert(offsetof(SectionEntry, id) == 0, "entry offset");
static_assert(offsetof(SectionEntry, kind) == 4, "entry offset");
static_assert(offsetof(SectionEntry, flags) == 6, "entry offset");
static_assert(offsetof(SectionEntry, offset) == 8, "entry offset");
static_assert(offsetof(SectionEntry, size) == 16, "entry offset");
static_assert(offsetof(SectionEntry, count) == 24, "entry offset");
static_assert(offsetof(SectionEntry, crc32c) == 32, "entry offset");
static_assert(offsetof(SectionEntry, crc32) == 36, "entry offset");
static_assert(offsetof(SectionEntry, alignment) == 40, "entry offset");
static_assert(offsetof(SectionEntry, payload_version) == 44, "entry offset");
static_assert(offsetof(SectionEntry, reserved0) == 48, "entry offset");
static_assert(offsetof(SectionEntry, reserved1) == 56, "entry offset");

// ---------------------------------------------------------------------------
// Serialization / parsing (implemented in src/qbin/format/format.cpp)
// ---------------------------------------------------------------------------

// Convenience constructors with required magic/constant fields populated.
// Callers still fill file_size, offsets, counts, CRC fields and directory.
Header make_header();
Footer make_footer();

// CRC32C of the 128-byte header with bytes 28..31 zeroed.
std::uint32_t compute_header_crc32c(const Header& header);
// CRC32C of the 64-byte footer with bytes 36..39 zeroed.
std::uint32_t compute_footer_crc32c(const Footer& footer);

// Writes exactly kHeaderSize bytes, recomputing and storing header_crc32c.
void serialize_header(const Header& header, std::uint8_t* out);
// Writes exactly kFooterSize bytes, recomputing and storing footer_crc32c.
void serialize_footer(const Footer& footer, std::uint8_t* out);
// Writes exactly kSectionEntrySize bytes.
void serialize_section_entry(const SectionEntry& entry, std::uint8_t* out);

// Decodes a header from the first 128 bytes of `bytes`. Checks size and magic;
// full structural/CRC validation is done by validate_header()/validate_file().
Status parse_header(ByteView bytes, Header& out);
// Decodes a footer from the first 64 bytes of `bytes`. Checks size and magic.
Status parse_footer(ByteView bytes, Footer& out);
// Decodes one section entry from the first 64 bytes of `bytes`.
Status parse_section_entry(ByteView bytes, SectionEntry& out);

// Serializes an array of section entries (directory bytes, no CRC header).
std::vector<std::uint8_t> serialize_directory(
    const std::vector<SectionEntry>& entries);
// Parses `count` entries from `bytes` (must contain at least count*64 bytes).
Status parse_directory(ByteView bytes, std::uint64_t count,
                       std::vector<SectionEntry>& out);

}  // namespace qbin
