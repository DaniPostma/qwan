#pragma once

// ---------------------------------------------------------------------------
// QWAN v1.1 codec primitives (zero external dependencies).
//
// FNV-1a hashing, little-endian loads, LEB128/zig-zag varints, delta postings,
// packed lane bit readers/writers, alignment, and header/footer validation.
// ---------------------------------------------------------------------------

#include "qwan/qbin_v1_1_format.hpp"

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace qwan::v1_1 {

inline uint64_t fnv1a64(const void* data, size_t size) {
    const uint8_t* p = static_cast<const uint8_t*>(data);
    uint64_t h = 1469598103934665603ull;
    for (size_t i = 0; i < size; ++i) {
        h ^= p[i];
        h *= 1099511628211ull;
    }
    return h;
}

inline uint64_t fnv1a64(const std::string& s) {
    return fnv1a64(s.data(), s.size());
}

// Rolling context hash for the generative n-gram table. The same function is
// used by the compiler and runtime; include the window length so a 1-gram and
// a 2-gram cannot collide by accident.
inline uint64_t gen_ctx_hash(const uint16_t* ids, size_t count) {
    uint64_t h = 1469598103934665603ull;
    for (size_t i = 0; i < count; ++i) {
        h ^= static_cast<uint64_t>(ids[i]);
        h *= 1099511628211ull;
    }
    h ^= static_cast<uint64_t>(count) + 0x9e3779b97f4a7c15ull;
    h *= 1099511628211ull;
    return h;
}

inline uint64_t gen_ctx_hash(const std::vector<uint16_t>& ids, size_t begin, size_t count) {
    uint64_t h = 1469598103934665603ull;
    for (size_t i = 0; i < count; ++i) {
        h ^= static_cast<uint64_t>(ids[begin + i]);
        h *= 1099511628211ull;
    }
    h ^= static_cast<uint64_t>(count) + 0x9e3779b97f4a7c15ull;
    h *= 1099511628211ull;
    return h;
}

inline uint64_t align_up(uint64_t v, uint64_t a) {
    return (v + a - 1) & ~(a - 1);
}

inline uint32_t load_u32le(const void* p) {
    const uint8_t* b = static_cast<const uint8_t*>(p);
    return static_cast<uint32_t>(b[0]) |
           (static_cast<uint32_t>(b[1]) << 8) |
           (static_cast<uint32_t>(b[2]) << 16) |
           (static_cast<uint32_t>(b[3]) << 24);
}

inline uint64_t load_u64le(const void* p) {
    const uint8_t* b = static_cast<const uint8_t*>(p);
    return static_cast<uint64_t>(b[0]) |
           (static_cast<uint64_t>(b[1]) << 8) |
           (static_cast<uint64_t>(b[2]) << 16) |
           (static_cast<uint64_t>(b[3]) << 24) |
           (static_cast<uint64_t>(b[4]) << 32) |
           (static_cast<uint64_t>(b[5]) << 40) |
           (static_cast<uint64_t>(b[6]) << 48) |
           (static_cast<uint64_t>(b[7]) << 56);
}

inline void store_u32le(void* p, uint32_t v) {
    uint8_t* b = static_cast<uint8_t*>(p);
    b[0] = static_cast<uint8_t>(v);
    b[1] = static_cast<uint8_t>(v >> 8);
    b[2] = static_cast<uint8_t>(v >> 16);
    b[3] = static_cast<uint8_t>(v >> 24);
}

inline void store_u64le(void* p, uint64_t v) {
    uint8_t* b = static_cast<uint8_t*>(p);
    for (int i = 0; i < 8; ++i) b[i] = static_cast<uint8_t>(v >> (i * 8));
}

inline void write_uleb128(std::vector<uint8_t>& out, uint64_t v) {
    do {
        uint8_t byte = static_cast<uint8_t>(v & 0x7f);
        v >>= 7;
        if (v) byte |= 0x80;
        out.push_back(byte);
    } while (v);
}

inline bool read_uleb128(const uint8_t* data, size_t size, size_t& pos, uint64_t& out) {
    out = 0;
    unsigned shift = 0;
    while (pos < size && shift < 64) {
        const uint8_t byte = data[pos++];
        out |= static_cast<uint64_t>(byte & 0x7f) << shift;
        if ((byte & 0x80) == 0) return true;
        shift += 7;
    }
    return false;
}

inline uint64_t zigzag_encode(int64_t v) {
    return (static_cast<uint64_t>(v) << 1) ^ static_cast<uint64_t>(v >> 63);
}

inline int64_t zigzag_decode(uint64_t v) {
    return static_cast<int64_t>(v >> 1) ^ -static_cast<int64_t>(v & 1);
}

// Sorted, strictly increasing ids -> delta + LEB128.
inline std::vector<uint8_t> encode_sorted_ids(const std::vector<uint32_t>& ids) {
    std::vector<uint8_t> out;
    out.reserve(ids.size() * 2);
    uint32_t prev = 0;
    for (uint32_t id : ids) {
        write_uleb128(out, static_cast<uint64_t>(id - prev));
        prev = id;
    }
    return out;
}

inline bool decode_sorted_ids(const uint8_t* data, size_t size,
                              std::vector<uint32_t>& out, size_t expected) {
    out.clear();
    if (expected) out.reserve(expected);
    size_t pos = 0;
    uint64_t acc = 0;
    while (pos < size) {
        uint64_t delta = 0;
        if (!read_uleb128(data, size, pos, delta)) return false;
        acc += delta;
        if (acc > 0xffffffffull) return false;
        out.push_back(static_cast<uint32_t>(acc));
    }
    return expected == 0 || out.size() == expected;
}

// 1/2/4/8-bit lane packing. `bits` is one of 1, 2, 4, 8.
inline void pack_lanes(const std::vector<uint8_t>& values, unsigned bits,
                       std::vector<uint8_t>& out) {
    out.clear();
    if (bits == 8) { out = values; return; }
    const unsigned per_byte = 8 / bits;
    uint8_t cur = 0;
    unsigned used = 0;
    const uint8_t mask = static_cast<uint8_t>((1u << bits) - 1u);
    for (uint8_t v : values) {
        cur |= static_cast<uint8_t>((v & mask) << used);
        used += bits;
        if (used == 8) { out.push_back(cur); cur = 0; used = 0; }
    }
    if (used) out.push_back(cur);
    (void)per_byte;
}

inline bool unpack_lanes(const uint8_t* data, size_t size, unsigned bits,
                         size_t count, std::vector<uint8_t>& out) {
    out.clear();
    out.reserve(count);
    if (bits == 8) {
        if (size < count) return false;
        out.assign(data, data + count);
        return true;
    }
    if (bits != 1 && bits != 2 && bits != 4) return false;
    const uint8_t mask = static_cast<uint8_t>((1u << bits) - 1u);
    const unsigned per_byte = 8 / bits;
    for (size_t i = 0; i < count; ++i) {
        const size_t byte = i / per_byte;
        if (byte >= size) return false;
        const unsigned shift = static_cast<unsigned>((i % per_byte) * bits);
        out.push_back(static_cast<uint8_t>((data[byte] >> shift) & mask));
    }
    return true;
}

inline uint64_t header_hash(const QbinHeaderV1_1& header) {
    return fnv1a64(&header, offsetof(QbinHeaderV1_1, header_hash64));
}

inline bool valid_magic(const void* data, size_t size) {
    return size >= 8 && std::memcmp(data, QBIN_V1_1_MAGIC, 8) == 0;
}

inline bool validate_header(const QbinHeaderV1_1& header, uint64_t file_size,
                            std::string& error) {
    if (std::memcmp(header.magic, QBIN_V1_1_MAGIC, 8) != 0) {
        error = "v1.1: bad magic";
        return false;
    }
    if (header.version_major != QBIN_VERSION_MAJOR ||
        header.version_minor != QBIN_VERSION_MINOR) {
        error = "v1.1: unsupported version";
        return false;
    }
    if (header.header_hash64 != header_hash(header)) {
        error = "v1.1: header hash mismatch";
        return false;
    }
    const uint64_t total = header.footer_off + sizeof(QbinFooterTrailer);
    if (total > file_size) {
        error = "v1.1: footer out of bounds";
        return false;
    }
    if (header.footer_off < sizeof(QbinHeaderV1_1)) {
        error = "v1.1: bad footer offset";
        return false;
    }
    return true;
}

inline bool validate_footer(const QbinHeaderV1_1& header, const void* file_base,
                            uint64_t file_size, std::string& error) {
    QbinFooterTrailer footer {};
    std::memcpy(&footer, static_cast<const uint8_t*>(file_base) + header.footer_off,
                sizeof(footer));
    if (std::memcmp(footer.end_magic, QBIN_V1_1_END, 8) != 0) {
        error = "v1.1: bad end magic";
        return false;
    }
    if (footer.total_file_size != file_size) {
        error = "v1.1: file size mismatch";
        return false;
    }
    // The compiler writes the hash lazily over the finished image. We only
    // require a non-zero hash when it was populated.
    if (footer.whole_file_hash64 != 0) {
        const uint64_t h = fnv1a64(file_base, static_cast<size_t>(header.footer_off));
        if (h != footer.whole_file_hash64) {
            error = "v1.1: whole-file hash mismatch";
            return false;
        }
    }
    return true;
}

}  // namespace qwan::v1_1
