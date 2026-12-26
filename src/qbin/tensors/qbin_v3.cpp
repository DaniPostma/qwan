#include "qbin_v3.hpp"

#include <cmath>
#include <cstdio>

namespace qbin {
namespace tensors {
namespace v3 {

// ---------------------------------------------------------------------------
// CRC32C / CRC32
// ---------------------------------------------------------------------------

namespace {

const std::array<uint32_t, 256>& crc32c_table() {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int k = 0; k < 8; ++k) {
                c = (c & 1u) ? (0x82F63B78u ^ (c >> 1)) : (c >> 1);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

const std::array<uint32_t, 256>& crc32_table() {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int k = 0; k < 8; ++k) {
                c = (c & 1u) ? (0xEDB88320u ^ (c >> 1)) : (c >> 1);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

}  // namespace

uint32_t crc32c(const uint8_t* data, size_t size) noexcept {
    uint32_t c = 0xFFFFFFFFu;
    const auto& t = crc32c_table();
    for (size_t i = 0; i < size; ++i) {
        c = t[(c ^ data[i]) & 0xFFu] ^ (c >> 8);
    }
    return c ^ 0xFFFFFFFFu;
}

uint32_t crc32c_update(uint32_t crc, const uint8_t* data, size_t size) noexcept {
    uint32_t c = crc ^ 0xFFFFFFFFu;
    const auto& t = crc32c_table();
    for (size_t i = 0; i < size; ++i) {
        c = t[(c ^ data[i]) & 0xFFu] ^ (c >> 8);
    }
    return c ^ 0xFFFFFFFFu;
}

uint32_t crc32(const uint8_t* data, size_t size) noexcept {
    uint32_t c = 0xFFFFFFFFu;
    const auto& t = crc32_table();
    for (size_t i = 0; i < size; ++i) {
        c = t[(c ^ data[i]) & 0xFFu] ^ (c >> 8);
    }
    return c ^ 0xFFFFFFFFu;
}

// ---------------------------------------------------------------------------
// UTF-8 validation
// ---------------------------------------------------------------------------

bool is_valid_utf8(const uint8_t* data, size_t size) noexcept {
    size_t i = 0;
    while (i < size) {
        const uint8_t b = data[i];
        if (b < 0x80) {
            ++i;
            continue;
        }
        size_t need = 0;
        uint32_t cp = 0;
        if ((b & 0xE0) == 0xC0) {
            need = 1;
            cp = b & 0x1Fu;
        } else if ((b & 0xF0) == 0xE0) {
            need = 2;
            cp = b & 0x0Fu;
        } else if ((b & 0xF8) == 0xF0) {
            need = 3;
            cp = b & 0x07u;
        } else {
            return false;
        }
        if (i + need >= size) return false;
        for (size_t k = 1; k <= need; ++k) {
            const uint8_t c = data[i + k];
            if ((c & 0xC0) != 0x80) return false;
            cp = (cp << 6) | (c & 0x3F);
        }
        if (need == 1 && cp < 0x80) return false;
        if (need == 2 && (cp < 0x800 || (cp >= 0xD800 && cp <= 0xDFFF))) return false;
        if (need == 3 && (cp < 0x10000 || cp > 0x10FFFF)) return false;
        i += need + 1;
    }
    return true;
}

// ---------------------------------------------------------------------------
// Dtype metadata
// ---------------------------------------------------------------------------

bool dtype_info(uint16_t code, uint32_t& bits, bool& is_float, bool& is_signed,
                const char*& name) noexcept {
    is_float = false;
    is_signed = false;
    switch (code) {
        case static_cast<uint16_t>(DTypeCode::kF32): bits = 32; is_float = true; is_signed = true; name = "f32"; return true;
        case static_cast<uint16_t>(DTypeCode::kF16): bits = 16; is_float = true; is_signed = true; name = "f16"; return true;
        case static_cast<uint16_t>(DTypeCode::kI8): bits = 8; is_signed = true; name = "i8"; return true;
        case static_cast<uint16_t>(DTypeCode::kI4): bits = 4; is_signed = true; name = "i4"; return true;
        case static_cast<uint16_t>(DTypeCode::kI32): bits = 32; is_signed = true; name = "i32"; return true;
        case static_cast<uint16_t>(DTypeCode::kU8): bits = 8; name = "u8"; return true;
        case static_cast<uint16_t>(DTypeCode::kBF16): bits = 16; is_float = true; is_signed = true; name = "bf16"; return true;
        case static_cast<uint16_t>(DTypeCode::kI16): bits = 16; is_signed = true; name = "i16"; return true;
        case static_cast<uint16_t>(DTypeCode::kU16): bits = 16; name = "u16"; return true;
        case static_cast<uint16_t>(DTypeCode::kU32): bits = 32; name = "u32"; return true;
        case static_cast<uint16_t>(DTypeCode::kI64): bits = 64; is_signed = true; name = "i64"; return true;
        case static_cast<uint16_t>(DTypeCode::kU64): bits = 64; name = "u64"; return true;
        case static_cast<uint16_t>(DTypeCode::kF8E4M3): bits = 8; is_float = true; is_signed = true; name = "f8_e4m3"; return true;
        case static_cast<uint16_t>(DTypeCode::kF8E5M2): bits = 8; is_float = true; is_signed = true; name = "f8_e5m2"; return true;
        case static_cast<uint16_t>(DTypeCode::kI2): bits = 2; is_signed = true; name = "i2"; return true;
        case static_cast<uint16_t>(DTypeCode::kI3): bits = 3; is_signed = true; name = "i3"; return true;
        case static_cast<uint16_t>(DTypeCode::kU2): bits = 2; name = "u2"; return true;
        case static_cast<uint16_t>(DTypeCode::kU3): bits = 3; name = "u3"; return true;
        case static_cast<uint16_t>(DTypeCode::kU4): bits = 4; name = "u4"; return true;
        default: return false;
    }
}

bool dtype_from_name(std::string_view s, uint16_t& code) noexcept {
    static const char* names[] = {"", "f32", "f16", "i8", "i4", "i32", "u8",
                                  "bf16", "i16", "u16", "u32", "i64", "u64",
                                  "f8_e4m3", "f8_e5m2", "i2", "i3", "u2", "u3", "u4"};
    for (uint16_t i = 1; i <= 19; ++i) {
        if (s == names[i]) {
            code = i;
            return true;
        }
    }
    return false;
}

bool dtype_is_packed_subbyte(uint16_t code) noexcept {
    switch (code) {
        case static_cast<uint16_t>(DTypeCode::kI4):
        case static_cast<uint16_t>(DTypeCode::kU4):
        case static_cast<uint16_t>(DTypeCode::kI2):
        case static_cast<uint16_t>(DTypeCode::kU2):
        case static_cast<uint16_t>(DTypeCode::kI3):
        case static_cast<uint16_t>(DTypeCode::kU3):
            return true;
        default:
            return false;
    }
}

// ---------------------------------------------------------------------------
// Float format conversions
// ---------------------------------------------------------------------------

float f16_to_f32(uint16_t h) noexcept {
    const uint32_t sign = (static_cast<uint32_t>(h) & 0x8000u) << 16;
    const uint32_t exp = (static_cast<uint32_t>(h) >> 10) & 0x1Fu;
    const uint32_t mant = static_cast<uint32_t>(h) & 0x03FFu;
    uint32_t out = 0;
    if (exp == 0) {
        if (mant == 0) {
            out = sign;
        } else {
            uint32_t m = mant;
            uint32_t e = 0;
            while ((m & 0x0400u) == 0) {
                m <<= 1;
                ++e;
            }
            m &= 0x03FFu;
            const uint32_t fexp = 127 - 15 + 1 - e;
            out = sign | (fexp << 23) | (m << 13);
        }
    } else if (exp == 31) {
        out = sign | 0x7F800000u | (mant << 13);
    } else {
        out = sign | ((exp + 127 - 15) << 23) | (mant << 13);
    }
    float f;
    std::memcpy(&f, &out, sizeof(f));
    return f;
}

uint16_t f32_to_f16(float value) noexcept {
    uint32_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    const uint16_t sign = static_cast<uint16_t>((bits >> 16) & 0x8000u);
    const uint32_t exp = (bits >> 23) & 0xFFu;
    const uint32_t mant = bits & 0x7FFFFFu;
    if (exp == 0xFFu) {
        if (mant == 0) return static_cast<uint16_t>(sign | 0x7C00u);
        uint16_t payload = static_cast<uint16_t>(mant >> 13);
        if (payload == 0) payload = 1;
        return static_cast<uint16_t>(sign | 0x7C00u | payload);
    }
    const int32_t unbiased = static_cast<int32_t>(exp) - 127;
    if (unbiased > 15) return static_cast<uint16_t>(sign | 0x7C00u);
    if (unbiased < -14) {
        // Subnormal or underflow.
        if (unbiased < -24) return sign;
        const uint32_t full = mant | 0x800000u;
        const int shift = -unbiased - 1;  // 1..10
        const uint32_t shifted = full >> (shift + 13);
        const uint32_t rem = full & ((1u << (shift + 13)) - 1u);
        const uint32_t halfway = 1u << (shift + 12);
        uint32_t rounded = shifted;
        if (rem > halfway || (rem == halfway && (shifted & 1u))) ++rounded;
        return static_cast<uint16_t>(sign | rounded);
    }
    uint32_t h_exp = static_cast<uint32_t>(unbiased + 15);
    const uint32_t m = mant >> 13;
    const uint32_t rem = mant & 0x1FFFu;  // 13 low bits
    uint32_t h_mant = m;
    if (rem > 0x1000u || (rem == 0x1000u && (h_mant & 1u))) {
        ++h_mant;
        if (h_mant == 0x400u) {
            h_mant = 0;
            ++h_exp;
            if (h_exp >= 31) return static_cast<uint16_t>(sign | 0x7C00u);
        }
    }
    return static_cast<uint16_t>(sign | (h_exp << 10) | h_mant);
}

float bf16_to_f32(uint16_t bits) noexcept {
    const uint32_t u = static_cast<uint32_t>(bits) << 16;
    float f;
    std::memcpy(&f, &u, sizeof(f));
    return f;
}

uint16_t f32_to_bf16(float value) noexcept {
    uint32_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    if ((bits & 0x7F800000u) == 0x7F800000u && (bits & 0x007FFFFFu) != 0) {
        return static_cast<uint16_t>((bits >> 16) | 0x0040u);
    }
    const uint32_t lsb = (bits >> 16) & 1u;
    bits += 0x7FFFu + lsb;
    return static_cast<uint16_t>(bits >> 16);
}

float f8_e4m3_to_f32(uint8_t bits) noexcept {
    const bool sign = (bits & 0x80u) != 0;
    const uint32_t exp = (bits >> 3) & 0x0Fu;
    const uint32_t mant = bits & 0x07u;
    if (exp == 0x0Fu && mant == 0x07u) {
        uint32_t nan = 0x7FC00000u | (sign ? 0x80000000u : 0u);
        float f;
        std::memcpy(&f, &nan, sizeof(f));
        return f;
    }
    double v = 0.0;
    if (exp == 0) {
        v = std::ldexp(static_cast<double>(mant), -9);
    } else {
        v = std::ldexp(static_cast<double>(mant + 8), static_cast<int>(exp) - 10);
    }
    return static_cast<float>(sign ? -v : v);
}

uint8_t f32_to_f8_e4m3(float value) noexcept {
    uint32_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    const uint8_t sign = static_cast<uint8_t>((bits >> 24) & 0x80u);
    if (std::isnan(value)) return static_cast<uint8_t>(sign | 0x7Fu);
    const double a = std::fabs(static_cast<double>(value));
    const double maxv = 448.0;
    if (a >= maxv) return static_cast<uint8_t>(sign | 0x7Eu);
    if (a == 0.0) return sign;
    int e = 0;
    const double frac = std::frexp(a, &e);  // a = frac * 2^e, frac in [0.5,1)
    if (e - 1 >= -6) {
        // Normal: exp = e - 1 + 7
        int exp = e - 1 + 7;
        double scaled = std::ldexp(a, -((e - 1) - 3));  // mantissa with 3 bits
        int mant = static_cast<int>(round_half_even(scaled)) - 8;
        if (mant < 0) {
            mant = 0;
            --exp;
        } else if (mant > 7) {
            mant = 0;
            ++exp;
        }
        if (exp <= 0) {
            const int sub = static_cast<int>(round_half_even(std::ldexp(a, 9)));
            if (sub <= 0) return sign;
            if (sub > 7) return static_cast<uint8_t>(sign | (1u << 3) | 0u);
            return static_cast<uint8_t>(sign | static_cast<uint8_t>(sub));
        }
        if (exp >= 15) {
            if (exp > 15 || (exp == 15 && mant > 6)) return static_cast<uint8_t>(sign | 0x7Eu);
        }
        return static_cast<uint8_t>(sign | (static_cast<uint8_t>(exp) << 3) |
                                    static_cast<uint8_t>(mant & 7));
    }
    int sub = static_cast<int>(round_half_even(std::ldexp(a, 9)));
    if (sub <= 0) return sign;
    if (sub > 7) return static_cast<uint8_t>(sign | 0x08u);
    return static_cast<uint8_t>(sign | static_cast<uint8_t>(sub));
}

float f8_e5m2_to_f32(uint8_t bits) noexcept {
    const uint32_t sign = (bits & 0x80u) ? 0x80000000u : 0u;
    const uint32_t exp = (bits >> 2) & 0x1Fu;
    const uint32_t mant = bits & 0x03u;
    if (exp == 0x1F) {
        if (mant == 0) {
            uint32_t inf = sign | 0x7F800000u;
            float f;
            std::memcpy(&f, &inf, sizeof(f));
            return f;
        }
        uint32_t nan = sign | 0x7FC00000u | (mant << 21);
        float f;
        std::memcpy(&f, &nan, sizeof(f));
        return f;
    }
    double v = 0.0;
    if (exp == 0) {
        v = std::ldexp(static_cast<double>(mant), -16);
    } else {
        v = std::ldexp(static_cast<double>(mant + 4), static_cast<int>(exp) - 17);
    }
    return static_cast<float>(sign ? -v : v);
}

uint8_t f32_to_f8_e5m2(float value) noexcept {
    uint32_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    const uint8_t sign = static_cast<uint8_t>((bits >> 24) & 0x80u);
    if (std::isnan(value)) return static_cast<uint8_t>(sign | 0x7Fu);
    if (std::isinf(value)) return static_cast<uint8_t>(sign | 0x7Cu);
    const double a = std::fabs(static_cast<double>(value));
    if (a == 0.0) return sign;
    int e = 0;
    std::frexp(a, &e);
    if (e - 1 > 15) return static_cast<uint8_t>(sign | 0x7Cu);
    if (e - 1 < -14) {
        const int sub = static_cast<int>(round_half_even(std::ldexp(a, 16)));
        if (sub <= 0) return sign;
        if (sub > 3) return static_cast<uint8_t>(sign | 0x04u);
        return static_cast<uint8_t>(sign | static_cast<uint8_t>(sub));
    }
    int exp = e - 1 + 15;
    const int mant = static_cast<int>(round_half_even(std::ldexp(a, -((e - 1) - 2)))) - 4;
    int m = mant;
    if (m < 0) {
        m = 0;
        --exp;
    } else if (m > 3) {
        m = 0;
        ++exp;
        if (exp >= 31) return static_cast<uint8_t>(sign | 0x7Cu);
    }
    return static_cast<uint8_t>(sign | (static_cast<uint8_t>(exp) << 2) |
                                static_cast<uint8_t>(m & 3));
}

double round_half_even(double x) noexcept {
    if (!std::isfinite(x)) return x;
    const double f = std::floor(x);
    const double d = x - f;
    if (d > 0.5) return f + 1.0;
    if (d < 0.5) return f;
    const double half = f / 2.0;
    if (std::floor(half) * 2.0 == f) return f;
    return f + 1.0;
}

// ---------------------------------------------------------------------------
// Section directory records
// ---------------------------------------------------------------------------

bool parse_section_entry(const uint8_t* rec, SectionEntryV3& out) noexcept {
    if (!rec) return false;
    out.id = rd32(rec + 0);
    out.kind = rd16(rec + 4);
    out.flags = rd16(rec + 6);
    out.offset = rd64(rec + 8);
    out.size = rd64(rec + 16);
    out.count = rd64(rec + 24);
    out.crc32c = rd32(rec + 32);
    out.crc32 = rd32(rec + 36);
    out.alignment = rd32(rec + 40);
    out.payload_version = rd32(rec + 44);
    return rd64(rec + 48) == 0 && rd64(rec + 56) == 0;
}

void write_section_entry(uint8_t* rec, const SectionEntryV3& e) noexcept {
    std::memset(rec, 0, kDirectoryEntrySize);
    wr32(rec + 0, e.id);
    wr16(rec + 4, e.kind);
    wr16(rec + 6, e.flags);
    wr64(rec + 8, e.offset);
    wr64(rec + 16, e.size);
    wr64(rec + 24, e.count);
    wr32(rec + 32, e.crc32c);
    wr32(rec + 36, e.crc32);
    wr32(rec + 40, e.alignment);
    wr32(rec + 44, e.payload_version);
}

namespace {

struct IdKind {
    uint32_t id;
    uint16_t kind;
    const char* name;
};

const IdKind kKnownIds[] = {
    {1, 1, "Meta"}, {2, 2, "Strings"}, {3, 18, "ModelConfig"}, {4, 18, "ModelSpec"},
    {5, 9, "SectionGraph"}, {6, 9, "IntegrityManifest"}, {7, 9, "Signatures"},
    {8, 9, "BuildProvenance"}, {9, 9, "MigrationHints"},
    {16, 3, "TokenizerConfig"}, {17, 3, "TokenizerVocab"}, {18, 3, "TokenizerMerges"},
    {19, 3, "TokenizerScores"}, {20, 3, "TokenizerCompat"},
    {32, 4, "TensorDirectory"}, {33, 4, "TensorData"},
    {34, 10, "SparseDirectory"}, {35, 10, "SparseIndexData"}, {36, 10, "SparseValueData"},
    {40, 11, "MoEConfig"}, {41, 11, "MoELayerTable"}, {42, 11, "MoEExpertTable"},
    {43, 11, "MoEExpertTensorMap"},
    {48, 5, "GraphMeta"}, {49, 5, "GraphNodes"}, {50, 5, "GraphEdges"},
    {51, 5, "GraphAttrs"}, {52, 5, "GraphAttrData"}, {53, 5, "OpRegistry"},
    {54, 5, "Subgraphs"},
    {64, 6, "IndexConfig"}, {65, 6, "IndexDocs"}, {66, 6, "IndexDocContent"},
    {67, 6, "IndexTerms"}, {68, 6, "IndexPostings"}, {69, 6, "IndexSkip"},
    {70, 6, "IndexDocMap"}, {71, 6, "IndexBinding"},
    {80, 7, "PatternTable"}, {82, 7, "Aliases"}, {83, 7, "Pins"}, {84, 7, "Cues"},
    {96, 8, "Symbols"}, {97, 8, "SymbolEdgeOff"}, {98, 8, "SymbolEdges"},
    {99, 8, "Rules"}, {100, 8, "RuleConds"}, {101, 8, "EvidenceLinks"},
    {102, 8, "TypeSchema"}, {103, 8, "IntentSeeds"},
    {104, 15, "TraceConfig"}, {105, 15, "TraceEvents"}, {106, 15, "TraceData"},
    {107, 15, "ReasoningCacheConfig"}, {108, 15, "ReasoningCacheEntries"},
    {109, 15, "ReasoningCacheData"}, {110, 15, "KVCacheConfig"},
    {111, 15, "KVCacheDirectory"}, {112, 15, "KVCacheIndex"}, {113, 15, "KVCacheData"},
    {120, 16, "TrainState"}, {121, 16, "TrainCheckpointDirectory"},
    {122, 16, "TrainCheckpointData"}, {123, 16, "TrainOptimizerState"},
    {124, 16, "TrainDeltaDirectory"}, {125, 16, "TrainDeltaData"},
    {126, 16, "TrainRollback"}, {127, 16, "TrainHistory"},
    {136, 13, "AdapterConfig"}, {137, 13, "AdapterDirectory"}, {138, 13, "AdapterData"},
    {144, 14, "FastWeightConfig"}, {145, 14, "FastWeightDirectory"},
    {146, 14, "FastWeightData"},
    {152, 12, "StreamingPlan"}, {153, 12, "BandwidthHints"}, {154, 12, "TensorLayout"},
    {155, 17, "KernelSelectionHints"}, {156, 17, "FusedKernels"}, {157, 17, "OffloadMap"},
};

}  // namespace

bool expected_kind_for_id(uint32_t id, uint16_t& kind) noexcept {
    for (const auto& e : kKnownIds) {
        if (e.id == id) {
            kind = e.kind;
            return true;
        }
    }
    return false;
}

const char* section_id_name(uint32_t id) noexcept {
    for (const auto& e : kKnownIds) {
        if (e.id == id) return e.name;
    }
    return "unknown";
}

bool is_known_section_id(uint32_t id) noexcept {
    uint16_t k = 0;
    return expected_kind_for_id(id, k);
}

bool is_supported_payload_version(uint32_t id, uint32_t pv) noexcept {
    if (!is_known_section_id(id)) return true;
    if (id == section_id::kTensorDirectory || id == section_id::kTensorData ||
        id == section_id::kGraphMeta || id == section_id::kGraphNodes) {
        return pv == 1 || pv == 2;
    }
    return pv == 1;
}

// ---------------------------------------------------------------------------
// String pool view
// ---------------------------------------------------------------------------

V3Status StringPoolView::bind(const uint8_t* payload, size_t payload_size,
                              uint64_t expected_count, bool verify_hashes) {
    payload_ = payload;
    payload_size_ = payload_size;
    count_ = 0;
    if (!payload) return V3Status::error("bad_strings", "null string pool payload");
    if (payload_size < 40) return V3Status::error("bad_strings", "string pool header truncated");
    if (rd32(payload + 0) != kMagicStringPool)
        return V3Status::error("bad_strings", "string pool magic mismatch");
    if (rd16(payload + 4) != 1 || rd16(payload + 6) != 0)
        return V3Status::error("bad_strings", "unsupported string pool version/flags");
    const uint64_t count = rd32(payload + 8);
    if (rd32(payload + 12) != 0) return V3Status::error("bad_strings", "string pool reserved nonzero");
    if (count != expected_count)
        return V3Status::error("bad_strings", "string pool count mismatch");
    if (rd64(payload + 16) != 40) return V3Status::error("bad_strings", "offsets_off must be 40");
    uint64_t table_end = 0;
    if (!checked_mul(count, 16, table_end) || !checked_add(40, table_end, table_end))
        return V3Status::error("bad_strings", "string entry table overflow");
    uint64_t data_off = 0;
    if (!checked_align_up(table_end, 8, data_off) || data_off > payload_size)
        return V3Status::error("bad_strings", "string data offset out of range");
    if (rd64(payload + 24) != data_off)
        return V3Status::error("bad_strings", "string data_off mismatch");
    const uint64_t data_size = rd64(payload + 32);
    uint64_t data_end = 0;
    if (!checked_add(data_off, data_size, data_end) || data_end > payload_size)
        return V3Status::error("bad_strings", "string data blob out of bounds");
    uint64_t prev_end = 0;
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t* e = payload + 40 + i * 16;
        const uint64_t off = rd64(e + 0);
        const uint32_t len = rd32(e + 8);
        const uint32_t hash = rd32(e + 12);
        uint64_t end = 0;
        if (!checked_add(off, len, end) || end > data_size)
            return V3Status::error("bad_strings", "string slice out of bounds");
        const uint8_t* s = payload + data_off + off;
        if (i == 0) {
            if (off != 0 || len != 0 || hash != 0)
                return V3Status::error("bad_strings", "string 0 must be empty");
        } else {
            if (off < prev_end)
                return V3Status::error("bad_strings", "string slices overlap or are unsorted");
        }
        if (verify_hashes && hash != crc32c(s, len))
            return V3Status::error("bad_integrity", "string hash32 mismatch");
        if (i > 0) {
            const uint8_t* prev_e = payload + 40 + (i - 1) * 16;
            const uint64_t poff = rd64(prev_e + 0);
            const uint32_t plen = rd32(prev_e + 8);
            const uint8_t* p = payload + data_off + poff;
            const size_t minlen = plen < len ? plen : len;
            int cmp = std::memcmp(p, s, minlen);
            if (cmp > 0 || (cmp == 0 && plen >= len))
                return V3Status::error("bad_strings", "string entries not strictly ascending");
        }
        prev_end = end;
    }
    data_off_ = data_off;
    data_size_ = data_size;
    count_ = count;
    return V3Status::ok();
}

bool StringPoolView::string(uint32_t id, const uint8_t*& data, uint32_t& len) const noexcept {
    if (!payload_ || id >= count_) return false;
    const uint8_t* e = payload_ + 40 + static_cast<uint64_t>(id) * 16;
    const uint64_t off = rd64(e + 0);
    len = rd32(e + 8);
    data = payload_ + data_off_ + off;
    return true;
}

bool StringPoolView::string_view(uint32_t id, std::string_view& out) const noexcept {
    const uint8_t* d = nullptr;
    uint32_t len = 0;
    if (!string(id, d, len)) return false;
    out = std::string_view(reinterpret_cast<const char*>(d), len);
    return true;
}

V3Status StringPoolView::validate_string_id(uint32_t id) const {
    if (!payload_) return V3Status::error("bad_strings", "string pool not bound");
    if (id >= count_) return V3Status::error("bad_strings", "string ID out of range");
    return V3Status::ok();
}

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
