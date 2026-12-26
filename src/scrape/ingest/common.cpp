#include "common.hpp"

#include <array>
#include <cstring>
#include <limits>

namespace qwan::ingest {

namespace {

template <uint32_t Polynomial>
const std::array<uint32_t, 256>& crc_table() {
    struct Table {
        std::array<uint32_t, 256> entries{};
        Table() {
            for (uint32_t i = 0; i < 256; ++i) {
                uint32_t c = i;
                for (int k = 0; k < 8; ++k) {
                    c = (c & 1u) ? (Polynomial ^ (c >> 1)) : (c >> 1);
                }
                entries[i] = c;
            }
        }
    };
    static const Table table;
    return table.entries;
}

template <uint32_t Polynomial>
uint32_t crc_impl(const void* data, size_t size, uint32_t initial_crc) noexcept {
    const auto& table = crc_table<Polynomial>();
    uint32_t crc = initial_crc ^ 0xFFFFFFFFu;
    const uint8_t* p = static_cast<const uint8_t*>(data);
    for (size_t i = 0; i < size; ++i) {
        crc = table[(crc ^ p[i]) & 0xFFu] ^ (crc >> 8);
    }
    return crc ^ 0xFFFFFFFFu;
}

}  // namespace

const char* error_code_name(ErrorCode code) noexcept {
    switch (code) {
        case ErrorCode::ok: return "ok";
        case ErrorCode::invalid_argument: return "invalid_argument";
        case ErrorCode::not_found: return "not_found";
        case ErrorCode::duplicate: return "duplicate";
        case ErrorCode::io_error: return "io_error";
        case ErrorCode::corrupt_data: return "corrupt_data";
        case ErrorCode::unsupported_version: return "unsupported_version";
        case ErrorCode::budget_exceeded: return "budget_exceeded";
        case ErrorCode::internal_error: return "internal_error";
    }
    return "unknown";
}

uint64_t fnv1a64(const void* data, size_t size, uint64_t basis) noexcept {
    const uint8_t* p = static_cast<const uint8_t*>(data);
    uint64_t h = basis;
    for (size_t i = 0; i < size; ++i) {
        h ^= static_cast<uint64_t>(p[i]);
        h *= 1099511628211ULL;
    }
    return h;
}

uint32_t crc32c(const void* data, size_t size, uint32_t initial_crc) noexcept {
    return crc_impl<0x82F63B78u>(data, size, initial_crc);
}

uint32_t crc32(const void* data, size_t size, uint32_t initial_crc) noexcept {
    return crc_impl<0xEDB88320u>(data, size, initial_crc);
}

bool encode_uvarint(uint64_t value, std::vector<uint8_t>& out) {
    do {
        uint8_t byte = static_cast<uint8_t>(value & 0x7Fu);
        value >>= 7;
        if (value != 0) byte |= 0x80u;
        out.push_back(byte);
    } while (value != 0);
    return true;
}

bool decode_uvarint(const uint8_t* data, size_t size, size_t& pos, uint64_t& out) noexcept {
    uint64_t value = 0;
    uint32_t shift = 0;
    for (uint32_t i = 0; i < 10; ++i) {
        if (pos >= size) return false;
        const uint8_t byte = data[pos];
        if (i == 9 && (byte & 0xFEu) != 0) return false;  // 10th byte <= 1
        const uint64_t payload = static_cast<uint64_t>(byte & 0x7Fu);
        value |= payload << shift;
        ++pos;
        if ((byte & 0x80u) == 0) {
            // Reject non-canonical overlong encodings.
            if (i > 0 && payload == 0) return false;
            out = value;
            return true;
        }
        shift += 7;
    }
    return false;
}

uint64_t splitmix64(uint64_t x) noexcept {
    x += 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    return x ^ (x >> 31);
}

// ---------------------------------------------------------------------------
// ByteWriter
// ---------------------------------------------------------------------------

void ByteWriter::u16(uint16_t v) {
    bytes.push_back(static_cast<uint8_t>(v & 0xFFu));
    bytes.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}

void ByteWriter::u32(uint32_t v) {
    for (int i = 0; i < 4; ++i) bytes.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
}

void ByteWriter::u64(uint64_t v) {
    for (int i = 0; i < 8; ++i) bytes.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
}

void ByteWriter::f32(float v) {
    uint32_t bits = 0;
    static_assert(sizeof(float) == sizeof(uint32_t), "IEEE binary32 float required");
    std::memcpy(&bits, &v, sizeof(bits));
    u32(bits);
}

void ByteWriter::f64(double v) {
    uint64_t bits = 0;
    static_assert(sizeof(double) == sizeof(uint64_t), "IEEE binary64 double required");
    std::memcpy(&bits, &v, sizeof(bits));
    u64(bits);
}

void ByteWriter::raw(const void* data, size_t size) {
    if (size == 0) return;
    const uint8_t* p = static_cast<const uint8_t*>(data);
    bytes.insert(bytes.end(), p, p + size);
}

void ByteWriter::zeros(size_t count) {
    bytes.insert(bytes.end(), count, static_cast<uint8_t>(0));
}

void ByteWriter::patch_u32(size_t off, uint32_t v) {
    if (off + 4 > bytes.size()) return;
    for (int i = 0; i < 4; ++i) bytes[off + static_cast<size_t>(i)] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
}

void ByteWriter::patch_u64(size_t off, uint64_t v) {
    if (off + 8 > bytes.size()) return;
    for (int i = 0; i < 8; ++i) bytes[off + static_cast<size_t>(i)] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
}

void ByteWriter::align_to(size_t alignment, uint8_t pad) {
    if (alignment == 0) return;
    const size_t rem = bytes.size() % alignment;
    if (rem != 0) bytes.insert(bytes.end(), alignment - rem, pad);
}

// ---------------------------------------------------------------------------
// ByteReader
// ---------------------------------------------------------------------------

bool ByteReader::skip(size_t n) noexcept {
    if (!has(n)) return false;
    pos += n;
    return true;
}

bool ByteReader::align_to(size_t alignment) noexcept {
    if (alignment == 0) return true;
    const size_t rem = pos % alignment;
    if (rem == 0) return true;
    return skip(alignment - rem);
}

bool ByteReader::u8(uint8_t& out) noexcept {
    if (!has(1)) return false;
    out = data[pos++];
    return true;
}

bool ByteReader::u16(uint16_t& out) noexcept {
    if (!has(2)) return false;
    out = static_cast<uint16_t>(data[pos]) | (static_cast<uint16_t>(data[pos + 1]) << 8);
    pos += 2;
    return true;
}

bool ByteReader::u32(uint32_t& out) noexcept {
    if (!has(4)) return false;
    uint32_t v = 0;
    for (int i = 0; i < 4; ++i) v |= static_cast<uint32_t>(data[pos + static_cast<size_t>(i)]) << (8 * i);
    pos += 4;
    out = v;
    return true;
}

bool ByteReader::u64(uint64_t& out) noexcept {
    if (!has(8)) return false;
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) v |= static_cast<uint64_t>(data[pos + static_cast<size_t>(i)]) << (8 * i);
    pos += 8;
    out = v;
    return true;
}

bool ByteReader::i32(int32_t& out) noexcept {
    uint32_t u = 0;
    if (!u32(u)) return false;
    out = static_cast<int32_t>(u);
    return true;
}

bool ByteReader::f32(float& out) noexcept {
    uint32_t bits = 0;
    if (!u32(bits)) return false;
    std::memcpy(&out, &bits, sizeof(out));
    return true;
}

bool ByteReader::f64(double& out) noexcept {
    uint64_t bits = 0;
    if (!u64(bits)) return false;
    std::memcpy(&out, &bits, sizeof(out));
    return true;
}

bool ByteReader::raw(void* out, size_t n) noexcept {
    if (!has(n)) return false;
    if (n != 0) std::memcpy(out, data + pos, n);
    pos += n;
    return true;
}

bool ByteReader::bytes(size_t n, std::string& out) {
    if (!has(n)) return false;
    out.assign(reinterpret_cast<const char*>(data + pos), n);
    pos += n;
    return true;
}

bool ByteReader::slice(size_t n, const uint8_t*& ptr) noexcept {
    if (!has(n)) return false;
    ptr = data + pos;
    pos += n;
    return true;
}

std::string hex_u64(uint64_t value) {
    static const char* digits = "0123456789abcdef";
    std::string out(16, '0');
    for (int i = 15; i >= 0; --i) {
        out[static_cast<size_t>(i)] = digits[value & 0xFu];
        value >>= 4;
    }
    return out;
}

bool checked_mul_u64(uint64_t a, uint64_t b, uint64_t& out) noexcept {
    if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) return false;
    out = a * b;
    return true;
}

bool checked_add_u64(uint64_t a, uint64_t b, uint64_t& out) noexcept {
    if (b > std::numeric_limits<uint64_t>::max() - a) return false;
    out = a + b;
    return true;
}

}  // namespace qwan::ingest
