// Internal qbin v2 wire-format helpers used by the A14 loader and checkpoint
// writer when the A02/A03 public headers are unavailable. These helpers follow
// docs/spec/qbin-v2.md sections 2-9 exactly for the container format.
#pragma once

#include "types.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace wire {

// ---- Container constants (qbin-v2.md sections 2-7) -------------------------
static constexpr uint8_t kHeaderSize = 128;
static constexpr uint8_t kFooterSize = 64;
static constexpr uint8_t kDirectoryEntrySize = 64;
static constexpr uint32_t kFormatMajor = 2;
static constexpr uint32_t kFormatMinor = 0;
static constexpr uint32_t kMaxSections = 4096;
static constexpr uint32_t kChecksumAlgCrc32c = 1;

static constexpr uint8_t kHeaderMagic[8] = {'Q', 'W', 'B', 'I', 'N', '2', 0, 0};
static constexpr uint8_t kFooterMagic[8] = {'Q', 'W', 'F', 'T', 'R', '2', 0, 0};
static constexpr uint8_t kEndMagic[8] = {'Q', 'E', 'N', 'D', '2', 0, 0, 0};

// Header flags.
static constexpr uint32_t kFlagLE = 1u << 0;
static constexpr uint32_t kFlagZeroCopyClean = 1u << 1;
static constexpr uint32_t kFlagStrictChecksums = 1u << 2;
static constexpr uint32_t kFlagDeterministicBuild = 1u << 3;
static constexpr uint32_t kKnownHeaderFlags = 0x0Fu;

// Directory flags.
static constexpr uint16_t kSectionFlagRequired = 1u << 0;
static constexpr uint16_t kSectionFlagBlob = 1u << 1;
static constexpr uint16_t kKnownSectionFlags = kSectionFlagRequired | kSectionFlagBlob;

// Feature bits (informational only).
static constexpr uint32_t kFeatureMeta = 1u << 0;
static constexpr uint32_t kFeatureStrings = 1u << 1;
static constexpr uint32_t kFeatureTokenizer = 1u << 2;
static constexpr uint32_t kFeatureTensors = 1u << 3;
static constexpr uint32_t kFeatureGraph = 1u << 4;
static constexpr uint32_t kFeatureIndex = 1u << 5;
static constexpr uint32_t kFeaturePatterns = 1u << 6;
static constexpr uint32_t kFeatureReasoning = 1u << 7;
static constexpr uint32_t kKnownFeatureBits = 0xFFu;

// Section kinds.
enum SectionKind : uint16_t {
    kKindMeta = 1,
    kKindStrings = 2,
    kKindTokenizer = 3,
    kKindTensors = 4,
    kKindGraph = 5,
    kKindIndex = 6,
    kKindPatterns = 7,
    kKindReasoning = 8,
};

// Section IDs from qbin-v2.md section 7.
enum SectionId : uint32_t {
    kSecMeta = 1,
    kSecStrings = 2,
    kSecTokenizerConfig = 16,
    kSecTokenizerVocab = 17,
    kSecTokenizerMerges = 18,
    kSecTokenizerScores = 19,
    kSecTensorDirectory = 32,
    kSecTensorData = 33,
    kSecGraphMeta = 48,
    kSecGraphNodes = 49,
    kSecGraphEdges = 50,
    kSecGraphAttrs = 51,
    kSecGraphAttrData = 52,
    kSecIndexConfig = 64,
    kSecIndexDocs = 65,
    kSecIndexDocContent = 66,
    kSecIndexTerms = 67,
    kSecIndexPostings = 68,
    kSecIndexSkip = 69,
    kSecIndexDocMap = 70,
    kSecPatternTable = 80,
    kSecAliases = 82,
    kSecPins = 83,
    kSecCues = 84,
    kSecSymbols = 96,
    kSecSymbolEdgeOff = 97,
    kSecSymbolEdges = 98,
    kSecRules = 99,
    kSecRuleConds = 100,
    kSecEvidenceLinks = 101,
    kSecTypeSchema = 102,
    kSecIntentSeeds = 103,
};

inline bool is_known_section_id(uint32_t id) {
    switch (id) {
        case kSecMeta:
        case kSecStrings:
        case kSecTokenizerConfig:
        case kSecTokenizerVocab:
        case kSecTokenizerMerges:
        case kSecTokenizerScores:
        case kSecTensorDirectory:
        case kSecTensorData:
        case kSecGraphMeta:
        case kSecGraphNodes:
        case kSecGraphEdges:
        case kSecGraphAttrs:
        case kSecGraphAttrData:
        case kSecIndexConfig:
        case kSecIndexDocs:
        case kSecIndexDocContent:
        case kSecIndexTerms:
        case kSecIndexPostings:
        case kSecIndexSkip:
        case kSecIndexDocMap:
        case kSecPatternTable:
        case kSecAliases:
        case kSecPins:
        case kSecCues:
        case kSecSymbols:
        case kSecSymbolEdgeOff:
        case kSecSymbolEdges:
        case kSecRules:
        case kSecRuleConds:
        case kSecEvidenceLinks:
        case kSecTypeSchema:
        case kSecIntentSeeds:
            return true;
        default:
            return false;
    }
}

inline bool is_known_kind(uint16_t kind) {
    return kind >= kKindMeta && kind <= kKindReasoning;
}

inline uint16_t expected_kind_for_section(uint32_t id) {
    if (id == kSecMeta) return kKindMeta;
    if (id == kSecStrings) return kKindStrings;
    if (id >= 16 && id <= 19) return kKindTokenizer;
    if (id == kSecTensorDirectory || id == kSecTensorData) return kKindTensors;
    if (id >= 48 && id <= 52) return kKindGraph;
    if (id >= 64 && id <= 70) return kKindIndex;
    if (id >= 80 && id <= 84) return kKindPatterns;
    if (id >= 96 && id <= 103) return kKindReasoning;
    return 0;
}

// ---- Semantic fallback layouts (documented in docs/swarm/A14-report.md) ----
// These layouts are only used for sections whose detailed record layouts were
// not present in docs/spec/qbin-v2.md when A14 landed.
static constexpr uint32_t kStringPoolHeaderSize = 32;
static constexpr uint32_t kStringEntrySize = 16;
static constexpr uint32_t kMetaRecSize = 32;
static constexpr uint32_t kTensorDirHeaderSize = 32;
static constexpr uint32_t kTensorDescSize = 128;
static constexpr uint32_t kGraphMetaSize = 32;
static constexpr uint32_t kGraphNodeRecSize = 64;
static constexpr uint32_t kGraphEdgeRecSize = 16;
static constexpr uint32_t kGraphAttrRecSize = 24;
static constexpr uint32_t kMaxTensorRank = 8;

// ---- Little-endian readers/writers ----------------------------------------
inline uint16_t read_u16(const uint8_t* p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}
inline uint32_t read_u32(const uint8_t* p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}
inline uint64_t read_u64(const uint8_t* p) {
    return (uint64_t)read_u32(p) | ((uint64_t)read_u32(p + 4) << 32);
}
inline float read_f32(const uint8_t* p) {
    uint32_t u = read_u32(p);
    float f;
    std::memcpy(&f, &u, sizeof(f));
    return f;
}
inline void write_u16(uint8_t* p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
}
inline void write_u32(uint8_t* p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}
inline void write_u64(uint8_t* p, uint64_t v) {
    write_u32(p, (uint32_t)(v & 0xFFFFFFFFu));
    write_u32(p + 4, (uint32_t)(v >> 32));
}
inline void write_f32(uint8_t* p, float f) {
    uint32_t u;
    std::memcpy(&u, &f, sizeof(u));
    write_u32(p, u);
}

inline void append_u16(std::vector<uint8_t>& out, uint16_t v) {
    uint8_t b[2];
    write_u16(b, v);
    out.insert(out.end(), b, b + 2);
}
inline void append_u32(std::vector<uint8_t>& out, uint32_t v) {
    uint8_t b[4];
    write_u32(b, v);
    out.insert(out.end(), b, b + 4);
}
inline void append_u64(std::vector<uint8_t>& out, uint64_t v) {
    uint8_t b[8];
    write_u64(b, v);
    out.insert(out.end(), b, b + 8);
}
inline void append_f32(std::vector<uint8_t>& out, float f) {
    uint8_t b[4];
    write_f32(b, f);
    out.insert(out.end(), b, b + 4);
}
inline void append_bytes(std::vector<uint8_t>& out, const void* data, size_t n) {
    const uint8_t* p = static_cast<const uint8_t*>(data);
    out.insert(out.end(), p, p + n);
}
inline void append_zeros(std::vector<uint8_t>& out, size_t n) {
    out.insert(out.end(), n, 0);
}
inline void patch_u32(std::vector<uint8_t>& out, size_t off, uint32_t v) {
    if (off + 4 <= out.size()) write_u32(out.data() + off, v);
}
inline void patch_u64(std::vector<uint8_t>& out, size_t off, uint64_t v) {
    if (off + 8 <= out.size()) write_u64(out.data() + off, v);
}

inline bool is_le_host() {
    uint16_t x = 0x0102;
    uint8_t b[2];
    std::memcpy(b, &x, 2);
    return b[0] == 0x02;
}

// Overflow-checked arithmetic.
inline bool checked_add(uint64_t a, uint64_t b, uint64_t& out) {
    if (a > UINT64_MAX - b) return false;
    out = a + b;
    return true;
}
inline bool checked_mul(uint64_t a, uint64_t b, uint64_t& out) {
    if (a != 0 && b > UINT64_MAX / a) return false;
    out = a * b;
    return true;
}
inline bool align_up(uint64_t value, uint64_t alignment, uint64_t& out) {
    if (alignment == 0 || (alignment & (alignment - 1)) != 0) return false;
    if (value > UINT64_MAX - (alignment - 1)) return false;
    out = (value + alignment - 1) & ~(alignment - 1);
    return true;
}
inline bool is_power_of_two(uint64_t v) { return v != 0 && (v & (v - 1)) == 0; }

// ---- CRC32C (Castagnoli) and CRC32 (IEEE 802.3) ---------------------------
inline const std::array<uint32_t, 256>& crc32c_table() {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int k = 0; k < 8; ++k) c = (c >> 1) ^ (0x82F63B78u & (0u - (c & 1u)));
            t[i] = c;
        }
        return t;
    }();
    return table;
}

inline const std::array<uint32_t, 256>& crc32_table() {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int k = 0; k < 8; ++k) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
            t[i] = c;
        }
        return t;
    }();
    return table;
}

inline uint32_t crc32c(const uint8_t* data, size_t len) {
    const auto& t = crc32c_table();
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; ++i) c = t[(c ^ data[i]) & 0xFFu] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}

inline uint32_t crc32_ieee(const uint8_t* data, size_t len) {
    const auto& t = crc32_table();
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; ++i) c = t[(c ^ data[i]) & 0xFFu] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}

// Unsigned LEB128 (qbin-v2.md section 8) helpers used for completeness in
// validation/index consumers.
inline bool read_uvarint(const uint8_t* data, size_t size, size_t& pos, uint64_t& out) {
    uint64_t result = 0;
    uint32_t shift = 0;
    for (uint32_t i = 0; i < 10; ++i) {
        if (pos >= size) return false;
        uint8_t b = data[pos++];
        if (i == 9 && (b & 0xFEu) != 0) return false;  // only bit0 allowed in 10th
        uint64_t payload = (uint64_t)(b & 0x7Fu);
        if (shift >= 64 && payload != 0) return false;
        result |= payload << shift;
        if ((b & 0x80u) == 0) {
            // canonical: final byte nonzero unless single-byte zero
            if (i > 0 && b == 0) return false;
            out = result;
            return true;
        }
        shift += 7;
    }
    return false;
}

} // namespace wire
} // namespace runtime
} // namespace qwan
