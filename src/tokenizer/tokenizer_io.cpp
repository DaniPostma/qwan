#include "tokenizer_io.hpp"

#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace qwan::tokenizer::io {

namespace {

const uint8_t kMagic[8] = {'Q', 'W', 'A', 'T', 'O', 'K', '1', '\0'};

// Header offsets.
const size_t H_MAGIC = 0;
const size_t H_VERSION_MAJOR = 8;
const size_t H_VERSION_MINOR = 10;
const size_t H_HEADER_SIZE = 12;
const size_t H_TYPE = 16;
const size_t H_FLAGS = 20;
const size_t H_VOCAB_SIZE = 24;
const size_t H_MERGE_COUNT = 28;
const size_t H_SPECIAL_COUNT = 32;
const size_t H_VOCAB_OFFSET = 40;
const size_t H_VOCAB_BYTES = 44;
const size_t H_MERGES_OFFSET = 48;
const size_t H_MERGES_BYTES = 52;
const size_t H_SPECIALS_OFFSET = 56;
const size_t H_SPECIALS_BYTES = 60;
const size_t H_CFG_VOCAB_SIZE = 64;
const size_t H_CFG_MIN_FREQ = 68;
const size_t H_CFG_MAX_TOKEN_LEN = 72;
const size_t H_CFG_EM_ITERS = 76;
const size_t H_CFG_PRUNE_THRESHOLD = 80;  // 8 bytes double little-endian
const size_t H_CFG_SEED_MIN_FREQ = 88;
const size_t H_CFG_SEED = 96;  // 8 bytes
const size_t H_HEADER_CRC = 120;
const size_t H_PAYLOAD_CRC = 124;

const uint32_t FLAG_BYTE_FALLBACK = 1u << 0;
const uint32_t FLAG_ADD_PREFIX_SPACE = 1u << 1;
const uint32_t FLAG_LOWERCASE = 1u << 2;
const uint32_t FLAG_USE_SPECIAL_TOKENS = 1u << 3;
const uint32_t KNOWN_FLAGS = 0x0Fu;

uint32_t rd_u32(const uint8_t* p) {
    return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) | (static_cast<uint32_t>(p[3]) << 24);
}

uint16_t rd_u16(const uint8_t* p) {
    return static_cast<uint16_t>(p[0]) | (static_cast<uint16_t>(p[1]) << 8);
}

uint64_t rd_u64(const uint8_t* p) {
    uint64_t v = 0;
    for (int i = 7; i >= 0; --i) {
        v = (v << 8) | static_cast<uint64_t>(p[static_cast<size_t>(i)]);
    }
    return v;
}

double rd_f64(const uint8_t* p) {
    uint64_t bits = rd_u64(p);
    double v = 0.0;
    static_assert(sizeof(double) == sizeof(uint64_t), "double must be 64-bit");
    std::memcpy(&v, &bits, sizeof(v));
    return v;
}

void wr_u32(std::vector<uint8_t>& out, uint32_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 16) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 24) & 0xFFu));
}

void wr_u64(std::vector<uint8_t>& out, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        out.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
    }
}

void wr_f64(std::vector<uint8_t>& out, double v) {
    uint64_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    wr_u64(out, bits);
}

void patch_u32(std::vector<uint8_t>& out, size_t off, uint32_t v) {
    out[off + 0] = static_cast<uint8_t>(v & 0xFFu);
    out[off + 1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
    out[off + 2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
    out[off + 3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
}

void patch_u16(std::vector<uint8_t>& out, size_t off, uint16_t v) {
    out[off + 0] = static_cast<uint8_t>(v & 0xFFu);
    out[off + 1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

void patch_f64(std::vector<uint8_t>& out, size_t off, double v) {
    uint64_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    for (int i = 0; i < 8; ++i) {
        out[off + static_cast<size_t>(i)] =
            static_cast<uint8_t>((bits >> (8 * i)) & 0xFFu);
    }
}

bool fits_u32(size_t v) {
    return v <= static_cast<size_t>(std::numeric_limits<uint32_t>::max());
}

}  // namespace

uint32_t crc32c(const uint8_t* data, size_t size) {
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < size; ++i) {
        crc ^= static_cast<uint32_t>(data[i]);
        for (int b = 0; b < 8; ++b) {
            uint32_t mask = 0u - (crc & 1u);
            crc = (crc >> 1) ^ (0x82F63B78u & mask);
        }
    }
    return crc ^ 0xFFFFFFFFu;
}

uint32_t crc32_ieee(const uint8_t* data, size_t size) {
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < size; ++i) {
        crc ^= static_cast<uint32_t>(data[i]);
        for (int b = 0; b < 8; ++b) {
            uint32_t mask = 0u - (crc & 1u);
            crc = (crc >> 1) ^ (0xEDB88320u & mask);
        }
    }
    return crc ^ 0xFFFFFFFFu;
}

std::vector<uint8_t> encode_section(const TokenizerConfig& config,
                                    const VocabTable& vocab) {
    std::string verr;
    if (!vocab.validate(config, config.special, &verr)) {
        throw std::runtime_error("cannot serialize invalid tokenizer: " + verr);
    }
    if (static_cast<uint8_t>(config.type) > static_cast<uint8_t>(TokenizerType::Unigram)) {
        throw std::runtime_error("cannot serialize invalid tokenizer type");
    }
    if (vocab.size() > static_cast<size_t>(std::numeric_limits<int32_t>::max()) ||
        vocab.merges().size() > static_cast<size_t>(std::numeric_limits<int32_t>::max())) {
        throw std::runtime_error("tokenizer vocabulary too large to serialize");
    }

    std::vector<uint8_t> vocab_bytes;
    for (const VocabEntry& e : vocab.entries()) {
        if (!fits_u32(e.token.size())) {
            throw std::runtime_error("token string too long to serialize");
        }
        wr_u32(vocab_bytes, static_cast<uint32_t>(e.token.size()));
        vocab_bytes.insert(vocab_bytes.end(), e.token.begin(), e.token.end());
        vocab_bytes.push_back(static_cast<uint8_t>(e.type));
        wr_f64(vocab_bytes, e.score);
        if (!fits_u32(vocab_bytes.size())) {
            throw std::runtime_error("vocabulary section exceeds 4 GiB");
        }
    }

    std::vector<uint8_t> merge_bytes;
    merge_bytes.reserve(vocab.merges().size() * 16u);
    for (const MergeRule& m : vocab.merges()) {
        wr_u32(merge_bytes, static_cast<uint32_t>(m.left));
        wr_u32(merge_bytes, static_cast<uint32_t>(m.right));
        wr_u32(merge_bytes, static_cast<uint32_t>(m.result));
        wr_u32(merge_bytes, static_cast<uint32_t>(m.rank));
    }

    struct SpecialRec {
        int32_t id;
        const std::string* str;
    };
    SpecialRec specials[5] = {
        {config.special.unk_id, &config.special.unk},
        {config.special.bos_id, &config.special.bos},
        {config.special.eos_id, &config.special.eos},
        {config.special.pad_id, &config.special.pad},
        {config.special.mask_id, &config.special.mask},
    };
    std::vector<uint8_t> special_bytes;
    for (const SpecialRec& s : specials) {
        if (!fits_u32(s.str->size())) {
            throw std::runtime_error("special token string too long to serialize");
        }
        wr_u32(special_bytes, static_cast<uint32_t>(s.id));
        wr_u32(special_bytes, static_cast<uint32_t>(s.str->size()));
        special_bytes.insert(special_bytes.end(), s.str->begin(), s.str->end());
    }

    const size_t vocab_offset = kHeaderSize;
    const size_t merges_offset = vocab_offset + vocab_bytes.size();
    const size_t specials_offset = merges_offset + merge_bytes.size();
    const size_t total = specials_offset + special_bytes.size();
    if (!fits_u32(vocab_offset) || !fits_u32(merges_offset) ||
        !fits_u32(specials_offset) || !fits_u32(total)) {
        throw std::runtime_error("tokenizer section exceeds 4 GiB");
    }

    std::vector<uint8_t> out;
    out.reserve(total);
    out.resize(kHeaderSize, 0);
    for (size_t i = 0; i < 8; ++i) out[H_MAGIC + i] = kMagic[i];
    patch_u16(out, H_VERSION_MAJOR, static_cast<uint16_t>(kFormatVersionMajor));
    patch_u16(out, H_VERSION_MINOR, static_cast<uint16_t>(kFormatVersionMinor));
    patch_u32(out, H_HEADER_SIZE, kHeaderSize);
    patch_u32(out, H_TYPE, static_cast<uint32_t>(config.type));
    uint32_t flags = 0;
    if (config.byte_fallback) flags |= FLAG_BYTE_FALLBACK;
    if (config.add_prefix_space) flags |= FLAG_ADD_PREFIX_SPACE;
    if (config.lowercase) flags |= FLAG_LOWERCASE;
    if (config.use_special_tokens) flags |= FLAG_USE_SPECIAL_TOKENS;
    patch_u32(out, H_FLAGS, flags);
    patch_u32(out, H_VOCAB_SIZE, static_cast<uint32_t>(vocab.size()));
    patch_u32(out, H_MERGE_COUNT, static_cast<uint32_t>(vocab.merges().size()));
    patch_u32(out, H_SPECIAL_COUNT, kSpecialCount);
    patch_u32(out, H_VOCAB_OFFSET, static_cast<uint32_t>(vocab_offset));
    patch_u32(out, H_VOCAB_BYTES, static_cast<uint32_t>(vocab_bytes.size()));
    patch_u32(out, H_MERGES_OFFSET, static_cast<uint32_t>(merges_offset));
    patch_u32(out, H_MERGES_BYTES, static_cast<uint32_t>(merge_bytes.size()));
    patch_u32(out, H_SPECIALS_OFFSET, static_cast<uint32_t>(specials_offset));
    patch_u32(out, H_SPECIALS_BYTES, static_cast<uint32_t>(special_bytes.size()));
    patch_u32(out, H_CFG_VOCAB_SIZE, config.vocab_size);
    patch_u32(out, H_CFG_MIN_FREQ, config.min_frequency);
    patch_u32(out, H_CFG_MAX_TOKEN_LEN, config.max_token_length);
    patch_u32(out, H_CFG_EM_ITERS, config.unigram_em_iters);
    patch_f64(out, H_CFG_PRUNE_THRESHOLD, config.unigram_prune_threshold);
    patch_u32(out, H_CFG_SEED_MIN_FREQ, config.unigram_seed_min_freq);
    patch_u32(out, H_CFG_SEED, static_cast<uint32_t>(config.seed & 0xFFFFFFFFu));
    patch_u32(out, H_CFG_SEED + 4, static_cast<uint32_t>(config.seed >> 32));

    out.insert(out.end(), vocab_bytes.begin(), vocab_bytes.end());
    out.insert(out.end(), merge_bytes.begin(), merge_bytes.end());
    out.insert(out.end(), special_bytes.begin(), special_bytes.end());

    uint32_t payload_crc = crc32c(out.data() + kHeaderSize, out.size() - kHeaderSize);
    patch_u32(out, H_PAYLOAD_CRC, payload_crc);
    std::vector<uint8_t> header_copy(out.begin(), out.begin() + kHeaderSize);
    for (size_t i = 0; i < 4; ++i) header_copy[H_HEADER_CRC + i] = 0;
    uint32_t header_crc = crc32c(header_copy.data(), header_copy.size());
    patch_u32(out, H_HEADER_CRC, header_crc);
    return out;
}

bool decode_section(const uint8_t* data,
                    size_t size,
                    TokenizerConfig& config,
                    VocabTable& vocab,
                    std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (data == nullptr || size < kHeaderSize) return fail("tokenizer section shorter than header");
    for (size_t i = 0; i < 8; ++i) {
        if (data[H_MAGIC + i] != kMagic[i]) return fail("tokenizer section bad magic");
    }
    if (rd_u16(data + H_VERSION_MAJOR) != kFormatVersionMajor) {
        return fail("unsupported tokenizer section major version");
    }
    uint16_t minor = rd_u16(data + H_VERSION_MINOR);
    if (minor > kFormatVersionMinor) return fail("unsupported tokenizer section minor version");
    if (rd_u32(data + H_HEADER_SIZE) != kHeaderSize) return fail("bad tokenizer header size");

    uint32_t type_raw = rd_u32(data + H_TYPE);
    if (type_raw > static_cast<uint32_t>(TokenizerType::Unigram)) {
        return fail("tokenizer type out of range");
    }
    uint32_t flags = rd_u32(data + H_FLAGS);
    if ((flags & ~KNOWN_FLAGS) != 0) return fail("unknown tokenizer header flags");

    uint32_t vocab_size = rd_u32(data + H_VOCAB_SIZE);
    uint32_t merge_count = rd_u32(data + H_MERGE_COUNT);
    uint32_t special_count = rd_u32(data + H_SPECIAL_COUNT);
    if (special_count != kSpecialCount) return fail("unexpected special token count");
    if (vocab_size == 0) return fail("tokenizer section has empty vocabulary");

    uint32_t vocab_offset = rd_u32(data + H_VOCAB_OFFSET);
    uint32_t vocab_bytes = rd_u32(data + H_VOCAB_BYTES);
    uint32_t merges_offset = rd_u32(data + H_MERGES_OFFSET);
    uint32_t merges_bytes = rd_u32(data + H_MERGES_BYTES);
    uint32_t specials_offset = rd_u32(data + H_SPECIALS_OFFSET);
    uint32_t specials_bytes = rd_u32(data + H_SPECIALS_BYTES);

    if (vocab_offset != kHeaderSize) return fail("vocab payload does not start at header end");
    if (static_cast<uint64_t>(merges_offset) !=
        static_cast<uint64_t>(vocab_offset) + vocab_bytes) {
        return fail("merges offset mismatch");
    }
    if (static_cast<uint64_t>(merges_bytes) != static_cast<uint64_t>(merge_count) * 16u) {
        return fail("merges payload size mismatch");
    }
    uint64_t merges_end = static_cast<uint64_t>(merges_offset) + merges_bytes;
    if (specials_offset != merges_end) return fail("specials offset mismatch");
    uint64_t total = static_cast<uint64_t>(specials_offset) + specials_bytes;
    if (total != size) return fail("tokenizer section size mismatch");

    // Header CRC (computed with header_crc field zeroed).
    std::vector<uint8_t> header_copy(data, data + kHeaderSize);
    for (size_t i = 0; i < 4; ++i) header_copy[H_HEADER_CRC + i] = 0;
    uint32_t stored_header_crc = rd_u32(data + H_HEADER_CRC);
    if (crc32c(header_copy.data(), header_copy.size()) != stored_header_crc) {
        return fail("tokenizer header CRC32C mismatch");
    }
    uint32_t stored_payload_crc = rd_u32(data + H_PAYLOAD_CRC);
    if (crc32c(data + kHeaderSize, size - kHeaderSize) != stored_payload_crc) {
        return fail("tokenizer payload CRC32C mismatch");
    }

    TokenizerConfig cfg;
    cfg.type = static_cast<TokenizerType>(type_raw);
    cfg.byte_fallback = (flags & FLAG_BYTE_FALLBACK) != 0;
    cfg.add_prefix_space = (flags & FLAG_ADD_PREFIX_SPACE) != 0;
    cfg.lowercase = (flags & FLAG_LOWERCASE) != 0;
    cfg.use_special_tokens = (flags & FLAG_USE_SPECIAL_TOKENS) != 0;
    cfg.vocab_size = rd_u32(data + H_CFG_VOCAB_SIZE);
    cfg.min_frequency = rd_u32(data + H_CFG_MIN_FREQ);
    cfg.max_token_length = rd_u32(data + H_CFG_MAX_TOKEN_LEN);
    cfg.unigram_em_iters = rd_u32(data + H_CFG_EM_ITERS);
    cfg.unigram_prune_threshold = rd_f64(data + H_CFG_PRUNE_THRESHOLD);
    cfg.unigram_seed_min_freq = rd_u32(data + H_CFG_SEED_MIN_FREQ);
    cfg.seed = rd_u64(data + H_CFG_SEED);
    if (!std::isfinite(cfg.unigram_prune_threshold)) {
        return fail("non-finite unigram prune threshold");
    }
    for (size_t off = 36; off < 40; ++off) {
        if (data[off] != 0) return fail("nonzero reserved header byte");
    }

    VocabTable next_vocab;
    size_t pos = vocab_offset;
    const size_t vocab_end = static_cast<size_t>(vocab_offset) + vocab_bytes;
    for (uint32_t i = 0; i < vocab_size; ++i) {
        if (pos + 4 > vocab_end) return fail("truncated vocab token length");
        uint32_t len = rd_u32(data + pos);
        pos += 4;
        if (static_cast<uint64_t>(pos) + len + 1 + 8 > vocab_end) {
            return fail("truncated vocab token record");
        }
        std::string tok(reinterpret_cast<const char*>(data + pos), len);
        pos += len;
        uint8_t tr = data[pos++];
        if (tr > static_cast<uint8_t>(TokenType::UserDefined)) {
            return fail("vocab token type out of range");
        }
        double score = rd_f64(data + pos);
        pos += 8;
        if (!std::isfinite(score) || tok.empty()) return fail("invalid vocab token entry");
        if (next_vocab.find(tok) >= 0) return fail("duplicate token string in vocabulary");
        next_vocab.add_token(tok, static_cast<TokenType>(tr), score);
    }
    if (pos != vocab_end) return fail("trailing bytes in vocab payload");

    pos = merges_offset;
    std::vector<MergeRule> merges;
    merges.reserve(merge_count);
    for (uint32_t i = 0; i < merge_count; ++i) {
        MergeRule m;
        m.left = static_cast<int32_t>(rd_u32(data + pos));
        m.right = static_cast<int32_t>(rd_u32(data + pos + 4));
        m.result = static_cast<int32_t>(rd_u32(data + pos + 8));
        m.rank = static_cast<int32_t>(rd_u32(data + pos + 12));
        pos += 16;
        merges.push_back(m);
    }
    next_vocab.set_merges(merges);

    pos = specials_offset;
    const size_t specials_end = static_cast<size_t>(specials_offset) + specials_bytes;
    struct ParsedSpecial {
        int32_t id;
        std::string str;
    };
    ParsedSpecial ps[5];
    for (size_t i = 0; i < 5; ++i) {
        if (pos + 8 > specials_end) return fail("truncated special token record");
        ps[i].id = static_cast<int32_t>(rd_u32(data + pos));
        uint32_t len = rd_u32(data + pos + 4);
        pos += 8;
        if (static_cast<uint64_t>(pos) + len > specials_end) {
            return fail("truncated special token string");
        }
        ps[i].str.assign(reinterpret_cast<const char*>(data + pos), len);
        pos += len;
    }
    if (pos != specials_end) return fail("trailing bytes in special token payload");
    SpecialTokens st;
    st.unk_id = ps[0].id;
    st.unk = ps[0].str;
    st.bos_id = ps[1].id;
    st.bos = ps[1].str;
    st.eos_id = ps[2].id;
    st.eos = ps[2].str;
    st.pad_id = ps[3].id;
    st.pad = ps[3].str;
    st.mask_id = ps[4].id;
    st.mask = ps[4].str;
    cfg.special = st;

    std::string verr;
    if (!next_vocab.validate(cfg, cfg.special, &verr)) {
        return fail("tokenizer vocabulary validation failed: " + verr);
    }

    config = std::move(cfg);
    vocab = std::move(next_vocab);
    return true;
}

bool decode_section(ByteSpan bytes,
                    TokenizerConfig& config,
                    VocabTable& vocab,
                    std::string* error) {
    return decode_section(bytes.data, bytes.size, config, vocab, error);
}

bool validate_section(const uint8_t* data, size_t size, std::string* error) {
    TokenizerConfig cfg;
    VocabTable vocab;
    return decode_section(data, size, cfg, vocab, error);
}

}  // namespace qwan::tokenizer::io
