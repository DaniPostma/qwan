#include "qbin/varint.hpp"

#include <cstring>
#include <limits>

namespace qbin {
namespace {

Status err(ErrorCode code, const char* msg) {
    return Status(code, msg);
}

}  // namespace

std::size_t encode_uvarint(std::uint64_t value,
                           std::uint8_t out[kMaxVarintBytes]) noexcept {
    std::size_t n = 0;
    while (value >= 0x80u) {
        out[n++] = static_cast<std::uint8_t>((value & 0x7Fu) | 0x80u);
        value >>= 7;
    }
    out[n++] = static_cast<std::uint8_t>(value);
    return n;
}

std::size_t encode_ivarint(std::int64_t value,
                           std::uint8_t out[kMaxVarintBytes]) noexcept {
    return encode_uvarint(zigzag_encode(value), out);
}

std::size_t encode_sleb128(std::int64_t value,
                           std::uint8_t out[kMaxSleb128Bytes]) noexcept {
    std::size_t n = 0;
    bool more = true;
    while (more) {
        const std::uint8_t byte = static_cast<std::uint8_t>(value & 0x7F);
        value >>= 7;  // arithmetic shift for signed values
        const bool sign_bit = (byte & 0x40u) != 0;
        if ((value == 0 && !sign_bit) || (value == -1 && sign_bit)) {
            more = false;
        } else {
            out[n++] = static_cast<std::uint8_t>(byte | 0x80u);
            continue;
        }
        out[n++] = byte;
    }
    return n;
}

void append_uvarint(std::vector<std::uint8_t>& out, std::uint64_t value) {
    std::uint8_t buf[kMaxVarintBytes];
    const std::size_t n = encode_uvarint(value, buf);
    out.insert(out.end(), buf, buf + n);
}

void append_ivarint(std::vector<std::uint8_t>& out, std::int64_t value) {
    append_uvarint(out, zigzag_encode(value));
}

void append_sleb128(std::vector<std::uint8_t>& out, std::int64_t value) {
    std::uint8_t buf[kMaxSleb128Bytes];
    const std::size_t n = encode_sleb128(value, buf);
    out.insert(out.end(), buf, buf + n);
}

Status decode_uvarint(ByteView input, std::uint64_t& out,
                      std::size_t& consumed) {
    std::uint64_t result = 0;
    for (std::size_t i = 0; i < kMaxVarintBytes; ++i) {
        if (i >= input.size()) {
            return err(ErrorCode::kTruncated, "truncated uvarint");
        }
        const std::uint8_t byte = input.data()[i];
        if (i == kMaxVarintBytes - 1) {
            if ((byte & 0x80u) != 0) {
                return err(ErrorCode::kInvalidFormat,
                           "uvarint exceeds 10 bytes");
            }
            if (byte > 1u) {
                return err(ErrorCode::kOverflow, "uvarint overflows u64");
            }
            if (byte == 0u) {
                return err(ErrorCode::kInvalidFormat, "overlong uvarint");
            }
            result |= static_cast<std::uint64_t>(byte) << 63;
            out = result;
            consumed = kMaxVarintBytes;
            return Status::success();
        }
        result |= static_cast<std::uint64_t>(byte & 0x7Fu) << (7u * i);
        if ((byte & 0x80u) == 0) {
            if (i > 0 && byte == 0u) {
                return err(ErrorCode::kInvalidFormat, "overlong uvarint");
            }
            out = result;
            consumed = i + 1;
            return Status::success();
        }
    }
    return err(ErrorCode::kInvalidFormat, "uvarint exceeds 10 bytes");
}

Status decode_sleb128(ByteView input, std::int64_t& out,
                      std::size_t& consumed) {
    std::uint64_t result = 0;
    std::size_t shift = 0;
    for (std::size_t i = 0; i < kMaxSleb128Bytes; ++i) {
        if (i >= input.size()) {
            return err(ErrorCode::kTruncated, "truncated sleb128");
        }
        const std::uint8_t byte = input.data()[i];
        if ((byte & 0x80u) != 0 && i == kMaxSleb128Bytes - 1) {
            return err(ErrorCode::kInvalidFormat, "sleb128 exceeds 10 bytes");
        }
        if (i == kMaxSleb128Bytes - 1) {
            // After 9 bytes, 63 payload bits are accumulated. The 10th byte
            // may only carry the sign bit and its extension: 0x00 for
            // non-negative values, 0x7F for negative values.
            if (byte != 0x00u && byte != 0x7Fu) {
                return err(ErrorCode::kOverflow, "sleb128 overflows i64");
            }
            const bool prev_sign = (input.data()[8] & 0x40u) != 0;
            if ((!prev_sign && byte == 0x00u) ||
                (prev_sign && byte == 0x7Fu)) {
                return err(ErrorCode::kInvalidFormat, "overlong sleb128");
            }
            if (byte == 0x7Fu) {
                result |= (~0ull) << 63;
            }
            std::memcpy(&out, &result, sizeof(out));
            consumed = kMaxSleb128Bytes;
            return Status::success();
        }
        result |= static_cast<std::uint64_t>(byte & 0x7Fu) << shift;
        shift += 7;
        if ((byte & 0x80u) == 0) {
            if (i > 0) {
                const bool prev_sign = (input.data()[i - 1] & 0x40u) != 0;
                if ((!prev_sign && byte == 0x00u) ||
                    (prev_sign && byte == 0x7Fu)) {
                    return err(ErrorCode::kInvalidFormat,
                               "overlong sleb128");
                }
            }
            if ((byte & 0x40u) != 0) {
                result |= (~0ull) << shift;
            }
            std::memcpy(&out, &result, sizeof(out));
            consumed = i + 1;
            return Status::success();
        }
    }
    return err(ErrorCode::kInvalidFormat, "sleb128 exceeds 10 bytes");
}

Status decode_ivarint(ByteView input, std::int64_t& out,
                      std::size_t& consumed) {
    std::uint64_t zz = 0;
    Status st = decode_uvarint(input, zz, consumed);
    if (!st.ok()) return st;
    out = zigzag_decode(zz);
    return Status::success();
}

Status decode_uvarint_exact(ByteView input, std::uint64_t& out) {
    std::size_t consumed = 0;
    Status st = decode_uvarint(input, out, consumed);
    if (!st.ok()) return st;
    if (consumed != input.size()) {
        return err(ErrorCode::kInvalidFormat, "trailing bytes after uvarint");
    }
    return Status::success();
}

Status decode_ivarint_exact(ByteView input, std::int64_t& out) {
    std::size_t consumed = 0;
    Status st = decode_ivarint(input, out, consumed);
    if (!st.ok()) return st;
    if (consumed != input.size()) {
        return err(ErrorCode::kInvalidFormat, "trailing bytes after ivarint");
    }
    return Status::success();
}

Status decode_sleb128_exact(ByteView input, std::int64_t& out) {
    std::size_t consumed = 0;
    Status st = decode_sleb128(input, out, consumed);
    if (!st.ok()) return st;
    if (consumed != input.size()) {
        return err(ErrorCode::kInvalidFormat, "trailing bytes after sleb128");
    }
    return Status::success();
}

void append_length_prefixed(std::vector<std::uint8_t>& out,
                            std::string_view value) {
    append_uvarint(out, static_cast<std::uint64_t>(value.size()));
    out.insert(out.end(),
               reinterpret_cast<const std::uint8_t*>(value.data()),
               reinterpret_cast<const std::uint8_t*>(value.data()) +
                   value.size());
}

Status decode_length_prefixed(ByteView input, std::string_view& out,
                              std::size_t& consumed, std::uint64_t max_length) {
    std::uint64_t length = 0;
    std::size_t prefix = 0;
    Status st = decode_uvarint(input, length, prefix);
    if (!st.ok()) return st;
    if (length > max_length) {
        return err(ErrorCode::kBounds,
                   "length-prefixed string exceeds maximum length");
    }
    if (length > static_cast<std::uint64_t>(SIZE_MAX)) {
        return err(ErrorCode::kOverflow, "string length exceeds size_t");
    }
    const std::size_t len = static_cast<std::size_t>(length);
    if (len > input.size() - prefix) {
        return err(ErrorCode::kTruncated,
                   "length-prefixed string extends past input");
    }
    out = std::string_view(
        reinterpret_cast<const char*>(input.data() + prefix), len);
    consumed = prefix + len;
    return Status::success();
}

Status decode_length_prefixed_string(ByteView input, std::string& out,
                                     std::size_t& consumed,
                                     std::uint64_t max_length) {
    std::string_view view;
    Status st = decode_length_prefixed(input, view, consumed, max_length);
    if (!st.ok()) return st;
    out.assign(view.data(), view.size());
    return Status::success();
}

}  // namespace qbin
