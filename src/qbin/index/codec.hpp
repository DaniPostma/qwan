// QWAN Qbin v2 index layer — binary codec.
//
// Little-endian scalar helpers, canonical unsigned/signed LEB128 varints
// (qbin-v2 section 8), CRC32C/CRC32 checksums (section 5), posting block
// encoding/decoding and skip record encoding.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>
#include <vector>

#include "types.hpp"

namespace qbin {
namespace index {

// ---------------------------------------------------------------------------
// Little-endian scalar helpers
// ---------------------------------------------------------------------------

inline void put_u16(uint8_t* p, uint16_t v) noexcept {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

inline void put_u32(uint8_t* p, uint32_t v) noexcept {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
    p[2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
}

inline void put_u64(uint8_t* p, uint64_t v) noexcept {
    for (int i = 0; i < 8; ++i) {
        p[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

inline uint16_t get_u16(const uint8_t* p) noexcept {
    return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                                 (static_cast<uint16_t>(p[1]) << 8));
}

inline uint32_t get_u32(const uint8_t* p) noexcept {
    return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) | (static_cast<uint32_t>(p[3]) << 24);
}

inline uint64_t get_u64(const uint8_t* p) noexcept {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(p[i]) << (8 * i);
    }
    return v;
}

// Overflow-checked u64 addition.
inline bool checked_add_u64(uint64_t a, uint64_t b, uint64_t& out) noexcept {
    if (a > UINT64_MAX - b) return false;
    out = a + b;
    return true;
}

// Overflow-checked u64 multiplication.
inline bool checked_mul_u64(uint64_t a, uint64_t b, uint64_t& out) noexcept {
    if (a != 0 && b > UINT64_MAX / a) return false;
    out = a * b;
    return true;
}

// ---------------------------------------------------------------------------
// Checksums
// ---------------------------------------------------------------------------

// CRC32C (Castagnoli, reflected polynomial 0x82F63B78).
uint32_t crc32c(const void* data, size_t len) noexcept;
uint32_t crc32c(const std::vector<uint8_t>& bytes) noexcept;
uint32_t crc32c(std::string_view bytes) noexcept;

// CRC32 (IEEE 802.3, reflected polynomial 0xEDB88320).
uint32_t crc32(const void* data, size_t len) noexcept;

// ---------------------------------------------------------------------------
// Varints (canonical unsigned LEB128 / ZigZag signed)
// ---------------------------------------------------------------------------

// Maximum bytes emitted by encode_uvarint (10).
constexpr size_t kMaxVarintBytes = 10;

size_t encode_uvarint(uint64_t value, uint8_t* out) noexcept;
void append_uvarint(std::vector<uint8_t>& out, uint64_t value);
size_t uvarint_size(uint64_t value) noexcept;

// Decodes a canonical uvarint at data[pos..size). On success advances pos and
// writes out; on failure returns false and leaves pos unspecified.
bool decode_uvarint(const uint8_t* data, size_t size, size_t& pos, uint64_t& out) noexcept;

size_t encode_ivarint(int64_t value, uint8_t* out) noexcept;
bool decode_ivarint(const uint8_t* data, size_t size, size_t& pos, int64_t& out) noexcept;

// ---------------------------------------------------------------------------
// Posting blocks and skip records
// ---------------------------------------------------------------------------

// Encodes `count` postings (must be 1..65535, strictly ascending doc ids,
// positive term frequencies) as a full block (16-byte header + delta-varint
// payload interleaved as [doc_delta][term_freq]) and appends it to `out`.
// Returns the written header.
PostingBlockHeader append_posting_block(std::vector<uint8_t>& out, const Posting* postings,
                                        size_t count);

// Convenience wrapper returning the encoded block bytes.
std::vector<uint8_t> encode_posting_block(const Posting* postings, size_t count);

// Decodes a block header at `offset` in `data[0..size)`. Validates bounds.
bool read_posting_block_header(const uint8_t* data, size_t size, size_t offset,
                               PostingBlockHeader& header, IndexError* err = nullptr);

// Reads and validates a full block (header, payload bounds, optional payload
// CRC32C) at `offset`, decodes postings into `out`, verifies the header's
// last_doc_id against the decoded postings, and sets `next_offset`.
bool decode_posting_block(const uint8_t* data, size_t size, size_t offset,
                          size_t& next_offset, PostingBlockHeader& header,
                          std::vector<Posting>& out, bool verify_crc = true,
                          IndexError* err = nullptr);

// Decodes a raw posting payload (without header) expecting `expected_count`
// postings. Rejects non-canonical varints, overflow, non-ascending doc ids,
// zero term frequencies and trailing bytes.
bool decode_posting_payload(const uint8_t* payload, size_t size, uint32_t expected_count,
                            std::vector<Posting>& out, IndexError* err = nullptr);

// Fixed-size skip record codec (24 bytes little-endian).
void write_skip_entry(uint8_t* p, const SkipEntry& entry) noexcept;
SkipEntry read_skip_entry(const uint8_t* p) noexcept;

}  // namespace index
}  // namespace qbin
