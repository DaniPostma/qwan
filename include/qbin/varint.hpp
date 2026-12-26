#pragma once

// Canonical unsigned LEB128 (uvarint), ZigZag + SLEB128 (ivarint), and
// length-prefixed byte strings. Authority: docs/spec/qbin-v2.md section 8.

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

#include "qbin/format.hpp"

namespace qbin {

constexpr std::size_t kMaxVarintBytes = 10;
constexpr std::size_t kMaxSleb128Bytes = 10;

// --- ZigZag ---------------------------------------------------------------

inline std::uint64_t zigzag_encode(std::int64_t value) noexcept {
    const std::uint64_t u = static_cast<std::uint64_t>(value);
    return (u << 1) ^ (0ull - (u >> 63));
}

inline std::int64_t zigzag_decode(std::uint64_t zz) noexcept {
    const std::uint64_t magnitude = zz >> 1;
    if (zz & 1ull) {
        return -static_cast<std::int64_t>(magnitude) - 1;
    }
    return static_cast<std::int64_t>(magnitude);
}

// --- Encoding (no heap allocation; caller provides >= 10 bytes) ------------

// Returns number of bytes written (1..10).
std::size_t encode_uvarint(std::uint64_t value,
                           std::uint8_t out[kMaxVarintBytes]) noexcept;

// Returns number of bytes written (1..10).
std::size_t encode_ivarint(std::int64_t value,
                           std::uint8_t out[kMaxSleb128Bytes]) noexcept;

// Returns number of bytes written (1..10).
std::size_t encode_sleb128(std::int64_t value,
                           std::uint8_t out[kMaxSleb128Bytes]) noexcept;

void append_uvarint(std::vector<std::uint8_t>& out, std::uint64_t value);
void append_ivarint(std::vector<std::uint8_t>& out, std::int64_t value);
void append_sleb128(std::vector<std::uint8_t>& out, std::int64_t value);

// --- Decoding (canonical, overflow- and truncation-checked) ----------------

// Decodes one canonical uvarint from the start of `input`. On success sets
// `out` and `consumed` (1..10). Rejects truncation, >10 bytes, overflow of
// 64 bits, and non-canonical/overlong encodings.
Status decode_uvarint(ByteView input, std::uint64_t& out,
                      std::size_t& consumed);

// Decodes one canonical ZigZag/SLEB128 signed varint. Spec v2.0 stores signed
// values as ZigZag-mapped uvarints; this helper accepts both that canonical
// S-leb128 form (same bytes as ZigZag uvarint) and rejects non-canonical bytes.
Status decode_ivarint(ByteView input, std::int64_t& out,
                      std::size_t& consumed);

// Parses a full buffer that must contain exactly one varint and nothing else.
Status decode_uvarint_exact(ByteView input, std::uint64_t& out);
Status decode_ivarint_exact(ByteView input, std::int64_t& out);

// Plain two's-complement SLEB128 (separate from qbin's ZigZag ivarint).
Status decode_sleb128(ByteView input, std::int64_t& out,
                      std::size_t& consumed);
Status decode_sleb128_exact(ByteView input, std::int64_t& out);

// --- Length-prefixed byte strings ------------------------------------------

// Appends uvarint(length) followed by the raw bytes.
void append_length_prefixed(std::vector<std::uint8_t>& out,
                            std::string_view value);

// Decodes uvarint(length) + bytes, returning a zero-copy view into `input`.
// `max_length` bounds the decoded payload length (default: SIZE_MAX).
// Rejects length > max_length, length > SIZE_MAX, and truncation.
Status decode_length_prefixed(ByteView input, std::string_view& out,
                              std::size_t& consumed,
                              std::uint64_t max_length = UINT64_MAX);

// Convenience copy variant (for callers that need an owned std::string).
Status decode_length_prefixed_string(
    ByteView input, std::string& out, std::size_t& consumed,
    std::uint64_t max_length = UINT64_MAX);

}  // namespace qbin
