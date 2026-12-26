// QWAN Qbin v2 index layer — binary codec implementation.
#include "codec.hpp"

#include <cstring>

namespace qbin {
namespace index {

namespace {

const std::array<uint32_t, 256>& crc32c_table() noexcept {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int k = 0; k < 8; ++k) {
                c = (c >> 1) ^ (0x82F63B78u & (0u - (c & 1u)));
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

const std::array<uint32_t, 256>& crc32_table() noexcept {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int k = 0; k < 8; ++k) {
                c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

void set_error(IndexError* err, IndexErrorCode code, const char* message) {
    if (err != nullptr) {
        err->code = code;
        err->message = message;
    }
}

}  // namespace

uint32_t crc32c(const void* data, size_t len) noexcept {
    const auto& table = crc32c_table();
    const uint8_t* bytes = static_cast<const uint8_t*>(data);
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; ++i) {
        crc = (crc >> 8) ^ table[(crc ^ bytes[i]) & 0xFFu];
    }
    return crc ^ 0xFFFFFFFFu;
}

uint32_t crc32c(const std::vector<uint8_t>& bytes) noexcept {
    return crc32c(bytes.empty() ? nullptr : bytes.data(), bytes.size());
}

uint32_t crc32c(std::string_view bytes) noexcept {
    return crc32c(bytes.empty() ? nullptr : bytes.data(), bytes.size());
}

uint32_t crc32(const void* data, size_t len) noexcept {
    const auto& table = crc32_table();
    const uint8_t* bytes = static_cast<const uint8_t*>(data);
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; ++i) {
        crc = (crc >> 8) ^ table[(crc ^ bytes[i]) & 0xFFu];
    }
    return crc ^ 0xFFFFFFFFu;
}

size_t encode_uvarint(uint64_t value, uint8_t* out) noexcept {
    size_t n = 0;
    do {
        uint8_t byte = static_cast<uint8_t>(value & 0x7Fu);
        value >>= 7;
        if (value != 0) byte |= 0x80u;
        out[n++] = byte;
    } while (value != 0);
    return n;
}

void append_uvarint(std::vector<uint8_t>& out, uint64_t value) {
    uint8_t buf[kMaxVarintBytes];
    const size_t n = encode_uvarint(value, buf);
    out.insert(out.end(), buf, buf + n);
}

size_t uvarint_size(uint64_t value) noexcept {
    size_t n = 1;
    while (value >= 0x80u) {
        value >>= 7;
        ++n;
    }
    return n;
}

bool decode_uvarint(const uint8_t* data, size_t size, size_t& pos, uint64_t& out) noexcept {
    uint64_t result = 0;
    unsigned shift = 0;
    for (size_t i = 0; i < kMaxVarintBytes; ++i) {
        if (pos >= size) return false;
        const uint8_t byte = data[pos++];
        if (i == kMaxVarintBytes - 1) {
            // 10th byte may only carry bit 0 (no continuation, no higher bits)
            // and must be 1 (a zero last byte would be an overlong encoding).
            if (byte != 1u) return false;
            result |= static_cast<uint64_t>(1u) << 63;
            out = result;
            return true;
        }
        result |= static_cast<uint64_t>(byte & 0x7Fu) << shift;
        if ((byte & 0x80u) == 0) {
            // Canonical form: a multi-byte encoding may not end in 0x00.
            if (byte == 0 && i > 0) return false;
            out = result;
            return true;
        }
        shift += 7;
    }
    return false;
}

size_t encode_ivarint(int64_t value, uint8_t* out) noexcept {
    const uint64_t u = static_cast<uint64_t>(value);
    const uint64_t zz = (u << 1) ^ (0ULL - (u >> 63));
    return encode_uvarint(zz, out);
}

bool decode_ivarint(const uint8_t* data, size_t size, size_t& pos, int64_t& out) noexcept {
    uint64_t zz = 0;
    if (!decode_uvarint(data, size, pos, zz)) return false;
    const uint64_t u = (zz >> 1) ^ (0ULL - (zz & 1ULL));
    out = static_cast<int64_t>(u);
    return true;
}

PostingBlockHeader append_posting_block(std::vector<uint8_t>& out, const Posting* postings,
                                        size_t count) {
    if (postings == nullptr || count == 0 || count > 65535u) {
        throw_index_error(IndexErrorCode::invalid_layout, "invalid posting block count");
    }
    std::vector<uint8_t> payload;
    payload.reserve(count * 4);
    uint32_t prev_doc = 0;
    for (size_t i = 0; i < count; ++i) {
        const Posting& p = postings[i];
        if (p.term_freq == 0) {
            throw_index_error(IndexErrorCode::invalid_layout, "posting term frequency must be positive");
        }
        uint64_t delta = 0;
        if (i == 0) {
            delta = p.doc_id;
        } else {
            if (p.doc_id <= prev_doc) {
                throw_index_error(IndexErrorCode::invalid_layout,
                                  "posting doc ids must be strictly ascending");
            }
            delta = static_cast<uint64_t>(p.doc_id) - static_cast<uint64_t>(prev_doc) - 1u;
        }
        append_uvarint(payload, delta);
        append_uvarint(payload, p.term_freq);
        prev_doc = p.doc_id;
    }

    PostingBlockHeader header;
    header.last_doc_id = postings[count - 1].doc_id;
    header.count = static_cast<uint16_t>(count);
    header.reserved = 0;
    header.payload_bytes = static_cast<uint32_t>(payload.size());
    header.payload_crc32c = crc32c(payload.data(), payload.size());

    const size_t base = out.size();
    out.resize(base + PostingBlockHeader::kSize + payload.size());
    uint8_t* h = out.data() + base;
    put_u32(h + 0, header.last_doc_id);
    put_u16(h + 4, header.count);
    put_u16(h + 6, header.reserved);
    put_u32(h + 8, header.payload_bytes);
    put_u32(h + 12, header.payload_crc32c);
    if (!payload.empty()) {
        std::memcpy(out.data() + base + PostingBlockHeader::kSize, payload.data(), payload.size());
    }
    return header;
}

std::vector<uint8_t> encode_posting_block(const Posting* postings, size_t count) {
    std::vector<uint8_t> out;
    append_posting_block(out, postings, count);
    return out;
}

bool read_posting_block_header(const uint8_t* data, size_t size, size_t offset,
                               PostingBlockHeader& header, IndexError* err) {
    if (data == nullptr) {
        set_error(err, IndexErrorCode::invalid_layout, "null posting data");
        return false;
    }
    if (offset > size || size - offset < PostingBlockHeader::kSize) {
        set_error(err, IndexErrorCode::truncated_data, "truncated posting block header");
        return false;
    }
    const uint8_t* p = data + offset;
    header.last_doc_id = get_u32(p + 0);
    header.count = get_u16(p + 4);
    header.reserved = get_u16(p + 6);
    header.payload_bytes = get_u32(p + 8);
    header.payload_crc32c = get_u32(p + 12);
    if (header.reserved != 0) {
        set_error(err, IndexErrorCode::invalid_layout, "nonzero reserved posting header field");
        return false;
    }
    if (header.count == 0) {
        set_error(err, IndexErrorCode::invalid_layout, "empty posting block");
        return false;
    }
    uint64_t end = 0;
    if (!checked_add_u64(static_cast<uint64_t>(offset) + PostingBlockHeader::kSize,
                         header.payload_bytes, end) ||
        end > size) {
        set_error(err, IndexErrorCode::truncated_data, "posting block payload out of bounds");
        return false;
    }
    return true;
}

bool decode_posting_payload(const uint8_t* payload, size_t size, uint32_t expected_count,
                            std::vector<Posting>& out, IndexError* err) {
    out.clear();
    if (expected_count == 0) {
        if (size != 0) {
            set_error(err, IndexErrorCode::invalid_layout, "posting payload with zero count");
            return false;
        }
        return true;
    }
    if (payload == nullptr) {
        set_error(err, IndexErrorCode::truncated_data, "null posting payload");
        return false;
    }
    out.reserve(expected_count);
    size_t pos = 0;
    uint64_t prev_doc = 0;
    for (uint32_t i = 0; i < expected_count; ++i) {
        uint64_t delta = 0;
        uint64_t tf = 0;
        if (!decode_uvarint(payload, size, pos, delta) ||
            !decode_uvarint(payload, size, pos, tf)) {
            set_error(err, IndexErrorCode::invalid_varint, "invalid posting varint");
            return false;
        }
        uint64_t doc = 0;
        if (i == 0) {
            doc = delta;
        } else {
            if (!checked_add_u64(prev_doc + 1u, delta, doc)) {
                set_error(err, IndexErrorCode::integer_overflow, "posting doc id overflow");
                return false;
            }
        }
        if (doc > UINT32_MAX) {
            set_error(err, IndexErrorCode::integer_overflow, "posting doc id out of range");
            return false;
        }
        if (tf == 0 || tf > UINT32_MAX) {
            set_error(err, IndexErrorCode::invalid_layout, "posting term frequency out of range");
            return false;
        }
        Posting p;
        p.doc_id = static_cast<DocId>(doc);
        p.term_freq = static_cast<uint32_t>(tf);
        out.push_back(p);
        prev_doc = doc;
    }
    if (pos != size) {
        set_error(err, IndexErrorCode::invalid_layout, "trailing bytes in posting payload");
        return false;
    }
    return true;
}

bool decode_posting_block(const uint8_t* data, size_t size, size_t offset,
                          size_t& next_offset, PostingBlockHeader& header,
                          std::vector<Posting>& out, bool verify_crc, IndexError* err) {
    if (!read_posting_block_header(data, size, offset, header, err)) return false;
    const size_t payload_off = offset + PostingBlockHeader::kSize;
    const uint8_t* payload = data + payload_off;
    if (verify_crc) {
        const uint32_t actual = crc32c(payload, header.payload_bytes);
        if (actual != header.payload_crc32c) {
            set_error(err, IndexErrorCode::crc_mismatch, "posting block payload CRC mismatch");
            return false;
        }
    }
    if (!decode_posting_payload(payload, header.payload_bytes, header.count, out, err)) {
        return false;
    }
    if (out.empty() || out.back().doc_id != header.last_doc_id) {
        set_error(err, IndexErrorCode::invalid_layout, "posting block last_doc_id mismatch");
        return false;
    }
    next_offset = payload_off + header.payload_bytes;
    return true;
}

void write_skip_entry(uint8_t* p, const SkipEntry& entry) noexcept {
    put_u32(p + 0, entry.term_id);
    put_u32(p + 4, entry.block_index);
    put_u32(p + 8, entry.last_doc_id);
    put_u32(p + 12, entry.prefix_count);
    put_u64(p + 16, entry.postings_off);
}

SkipEntry read_skip_entry(const uint8_t* p) noexcept {
    SkipEntry e;
    e.term_id = get_u32(p + 0);
    e.block_index = get_u32(p + 4);
    e.last_doc_id = get_u32(p + 8);
    e.prefix_count = get_u32(p + 12);
    e.postings_off = get_u64(p + 16);
    return e;
}

}  // namespace index
}  // namespace qbin
