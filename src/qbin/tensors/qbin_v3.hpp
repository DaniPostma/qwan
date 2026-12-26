#pragma once

// QWAN qbin v3 shared primitives for the tensor store module (A23, Run 3).
//
// Standalone C++17 + stdlib only. All multi-byte integers are little-endian
// on disk. Layout authority: docs/spec/qbin-v3.md (sections 1-11 landed for
// Run 3); layouts for sections 34-36, 40-43, 152-154 that are not yet in the
// landed spec append are documented in the headers in this directory and are
// shape/size compatible with the section table in qbin-v3.md section 6.

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <string_view>
#include <vector>

namespace qbin {
namespace tensors {
namespace v3 {

// ---------------------------------------------------------------------------
// Error reporting (stable qbin-v3.md section 1.1 codes)
// ---------------------------------------------------------------------------

struct V3Status {
    bool success = true;
    const char* code = "ok";
    std::string message;

    static V3Status ok() { return V3Status(); }
    static V3Status error(const char* c, std::string m) {
        V3Status s;
        s.success = false;
        s.code = c ? c : "bad_request";
        s.message = std::move(m);
        return s;
    }
    explicit operator bool() const noexcept { return success; }
};

// ---------------------------------------------------------------------------
// Header / section constants (qbin-v3.md sections 2-6)
// ---------------------------------------------------------------------------

constexpr uint32_t kHeaderSize = 128;
constexpr uint32_t kFooterSize = 64;
constexpr uint32_t kDirectoryEntrySize = 64;
constexpr uint32_t kDirectoryOffset = 128;
constexpr uint32_t kMaxSectionCount = 8192;
constexpr uint32_t kMinAlignment = 64;
constexpr uint32_t kMaxAlignment = 1u << 20;
constexpr uint32_t kChecksumAlgCrc32c = 1;
constexpr uint32_t kVersionMajor = 3;
constexpr uint32_t kVersionMinor = 0;

constexpr uint64_t kUint32Max = 0xFFFFFFFFull;
constexpr uint64_t kUint64Max = 0xFFFFFFFFFFFFFFFFull;
constexpr uint64_t kMaxTensorElements = 1ull << 48;

constexpr uint32_t kHeaderFlagLe = 1u << 0;
constexpr uint32_t kHeaderFlagZeroCopyClean = 1u << 1;
constexpr uint32_t kHeaderFlagStrictChecksums = 1u << 2;
constexpr uint32_t kHeaderFlagDeterministicBuild = 1u << 3;
constexpr uint32_t kHeaderFlagHasSectionGraph = 1u << 4;
constexpr uint32_t kHeaderFlagSigned = 1u << 5;
constexpr uint32_t kHeaderFlagStreamingPlan = 1u << 6;
constexpr uint32_t kHeaderFlagFusedPlans = 1u << 7;
constexpr uint32_t kHeaderFlagKnownMask = 0xFFu;
constexpr uint32_t kHeaderFlagRequiredMask =
    kHeaderFlagLe | kHeaderFlagZeroCopyClean | kHeaderFlagHasSectionGraph;

constexpr uint64_t kFeatureTensor = 1ull << 3;
constexpr uint64_t kFeatureGraph = 1ull << 4;
constexpr uint64_t kFeatureSparse = 1ull << 9;
constexpr uint64_t kFeatureMoe = 1ull << 10;
constexpr uint64_t kFeatureStreaming = 1ull << 11;
constexpr uint64_t kFeatureExecution = 1ull << 16;
constexpr uint64_t kFeatureKnownMask = 0x7FFFFull;

namespace section_id {
constexpr uint32_t kMeta = 1;
constexpr uint32_t kStrings = 2;
constexpr uint32_t kModelConfig = 3;
constexpr uint32_t kModelSpec = 4;
constexpr uint32_t kSectionGraph = 5;
constexpr uint32_t kIntegrityManifest = 6;
constexpr uint32_t kSignatures = 7;
constexpr uint32_t kBuildProvenance = 8;
constexpr uint32_t kMigrationHints = 9;
constexpr uint32_t kTensorDirectory = 32;
constexpr uint32_t kTensorData = 33;
constexpr uint32_t kSparseDirectory = 34;
constexpr uint32_t kSparseIndexData = 35;
constexpr uint32_t kSparseValueData = 36;
constexpr uint32_t kMoeConfig = 40;
constexpr uint32_t kMoeLayerTable = 41;
constexpr uint32_t kMoeExpertTable = 42;
constexpr uint32_t kMoeTensorMap = 43;
constexpr uint32_t kGraphMeta = 48;
constexpr uint32_t kGraphNodes = 49;
constexpr uint32_t kGraphEdges = 50;
constexpr uint32_t kGraphAttrs = 51;
constexpr uint32_t kGraphAttrData = 52;
constexpr uint32_t kOpRegistry = 53;
constexpr uint32_t kSubgraphs = 54;
constexpr uint32_t kStreamingPlan = 152;
constexpr uint32_t kBandwidthHints = 153;
constexpr uint32_t kTensorLayout = 154;
constexpr uint32_t kKernelHints = 155;
constexpr uint32_t kFusedKernels = 156;
constexpr uint32_t kOffloadMap = 157;
}  // namespace section_id

namespace kind_id {
constexpr uint16_t kMetadata = 1;
constexpr uint16_t kStrings = 2;
constexpr uint16_t kTokenizer = 3;
constexpr uint16_t kTensors = 4;
constexpr uint16_t kGraph = 5;
constexpr uint16_t kIndex = 6;
constexpr uint16_t kPatterns = 7;
constexpr uint16_t kReasoning = 8;
constexpr uint16_t kControlIntegrity = 9;
constexpr uint16_t kSparse = 10;
constexpr uint16_t kMoe = 11;
constexpr uint16_t kStreaming = 12;
constexpr uint16_t kAdapters = 13;
constexpr uint16_t kFastWeights = 14;
constexpr uint16_t kRuntimeCaches = 15;
constexpr uint16_t kTraining = 16;
constexpr uint16_t kExecution = 17;
constexpr uint16_t kModelConfig = 18;
}  // namespace kind_id

namespace section_flags {
constexpr uint16_t kRequired = 1u << 0;
constexpr uint16_t kBlob = 1u << 1;
constexpr uint16_t kCompressed = 1u << 2;  // reserved, MUST be 0
constexpr uint16_t kStreaming = 1u << 3;
constexpr uint16_t kKnownMask = 0x000Fu;
constexpr uint16_t kValidMask = kRequired | kBlob | kStreaming;
}  // namespace section_flags

constexpr uint32_t make_magic(char a, char b, char c, char d) noexcept {
    return static_cast<uint32_t>(static_cast<uint8_t>(a)) |
           (static_cast<uint32_t>(static_cast<uint8_t>(b)) << 8) |
           (static_cast<uint32_t>(static_cast<uint8_t>(c)) << 16) |
           (static_cast<uint32_t>(static_cast<uint8_t>(d)) << 24);
}

constexpr uint32_t kMagicHeader = make_magic('Q', 'W', 'B', 'I');  // not used directly
constexpr uint32_t kMagicFooterStart = make_magic('Q', 'W', 'F', 'T');
constexpr uint32_t kMagicEnd = make_magic('Q', 'E', 'N', 'D');
constexpr uint32_t kMagicTensorDir = make_magic('Q', 'T', 'E', 'N');
constexpr uint32_t kMagicSparseDir = make_magic('Q', 'S', 'P', 'R');
constexpr uint32_t kMagicMoeConfig = make_magic('Q', 'M', 'O', 'C');
constexpr uint32_t kMagicStreaming = make_magic('Q', 'S', 'P', 'L');
constexpr uint32_t kMagicBandwidth = make_magic('Q', 'B', 'W', 'H');
constexpr uint32_t kMagicLayout = make_magic('Q', 'T', 'L', 'H');
constexpr uint32_t kMagicStringPool = make_magic('Q', 'S', 'T', 'R');
// Backwards-compatible alias names used by earlier module drafts.
constexpr uint32_t kMagicMoEConfig = kMagicMoeConfig;
constexpr uint32_t kMagicStreamingPlan = kMagicStreaming;
constexpr uint32_t kMagicTensorLayout = kMagicLayout;

constexpr std::array<uint8_t, 8> kHeaderMagicBytes = {
    0x51, 0x57, 0x42, 0x49, 0x4E, 0x33, 0x00, 0x00};  // "QWBIN3\0\0"
constexpr std::array<uint8_t, 8> kFooterMagicBytes = {
    0x51, 0x57, 0x46, 0x54, 0x52, 0x33, 0x00, 0x00};  // "QWFTR3\0\0"
constexpr std::array<uint8_t, 8> kEndMagicBytes = {
    0x51, 0x45, 0x4E, 0x44, 0x33, 0x00, 0x00, 0x00};  // "QEND3\0\0\0"

// ---------------------------------------------------------------------------
// Endian-explicit scalar load/store helpers
// ---------------------------------------------------------------------------

inline bool host_is_little_endian() noexcept {
    const uint16_t v = 0x0001;
    uint8_t b = 0;
    std::memcpy(&b, &v, 1);
    return b == 1;
}

inline uint16_t rd16(const uint8_t* p) noexcept {
    return static_cast<uint16_t>(p[0]) |
           static_cast<uint16_t>(static_cast<uint16_t>(p[1]) << 8);
}
inline uint32_t rd32(const uint8_t* p) noexcept {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}
inline uint64_t rd64(const uint8_t* p) noexcept {
    return static_cast<uint64_t>(p[0]) |
           (static_cast<uint64_t>(p[1]) << 8) |
           (static_cast<uint64_t>(p[2]) << 16) |
           (static_cast<uint64_t>(p[3]) << 24) |
           (static_cast<uint64_t>(p[4]) << 32) |
           (static_cast<uint64_t>(p[5]) << 40) |
           (static_cast<uint64_t>(p[6]) << 48) |
           (static_cast<uint64_t>(p[7]) << 56);
}
inline int16_t rd_i16(const uint8_t* p) noexcept {
    const uint16_t u = rd16(p);
    int16_t v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}
inline int32_t rd_i32(const uint8_t* p) noexcept {
    const uint32_t u = rd32(p);
    int32_t v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}
inline int64_t rd_i64(const uint8_t* p) noexcept {
    const uint64_t u = rd64(p);
    int64_t v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}
inline float rd_f32(const uint8_t* p) noexcept {
    const uint32_t u = rd32(p);
    float v;
    std::memcpy(&v, &u, sizeof(v));
    return v;
}

inline void wr16(uint8_t* p, uint16_t v) noexcept {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}
inline void wr32(uint8_t* p, uint32_t v) noexcept {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
    p[2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
}
inline void wr64(uint8_t* p, uint64_t v) noexcept {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
    p[2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
    p[4] = static_cast<uint8_t>((v >> 32) & 0xFFu);
    p[5] = static_cast<uint8_t>((v >> 40) & 0xFFu);
    p[6] = static_cast<uint8_t>((v >> 48) & 0xFFu);
    p[7] = static_cast<uint8_t>((v >> 56) & 0xFFu);
}
inline void wr_i16(uint8_t* p, int16_t v) noexcept {
    uint16_t u;
    std::memcpy(&u, &v, sizeof(u));
    wr16(p, u);
}
inline void wr_i32(uint8_t* p, int32_t v) noexcept {
    uint32_t u;
    std::memcpy(&u, &v, sizeof(u));
    wr32(p, u);
}
inline void wr_i64(uint8_t* p, int64_t v) noexcept {
    uint64_t u;
    std::memcpy(&u, &v, sizeof(u));
    wr64(p, u);
}
inline void wr_f32(uint8_t* p, float v) noexcept {
    uint32_t u;
    std::memcpy(&u, &v, sizeof(u));
    wr32(p, u);
}

// ---------------------------------------------------------------------------
// Checked arithmetic / alignment
// ---------------------------------------------------------------------------

inline bool checked_add(uint64_t a, uint64_t b, uint64_t& out) noexcept {
    if (b > std::numeric_limits<uint64_t>::max() - a) return false;
    out = a + b;
    return true;
}
inline bool checked_mul(uint64_t a, uint64_t b, uint64_t& out) noexcept {
    if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) return false;
    out = a * b;
    return true;
}
inline bool is_power_of_two(uint64_t v) noexcept {
    return v != 0 && (v & (v - 1)) == 0;
}
inline bool checked_align_up(uint64_t v, uint64_t alignment, uint64_t& out) noexcept {
    if (!is_power_of_two(alignment)) return false;
    const uint64_t mask = alignment - 1;
    if (v > std::numeric_limits<uint64_t>::max() - mask) return false;
    out = (v + mask) & ~mask;
    return true;
}
inline uint64_t align_up_unchecked(uint64_t v, uint64_t alignment) noexcept {
    return (v + (alignment - 1)) & ~(alignment - 1);
}

// ---------------------------------------------------------------------------
// CRC32C / CRC32 (qbin-v3.md section 5.1)
// ---------------------------------------------------------------------------

uint32_t crc32c(const uint8_t* data, size_t size) noexcept;
uint32_t crc32(const uint8_t* data, size_t size) noexcept;
uint32_t crc32c_update(uint32_t crc, const uint8_t* data, size_t size) noexcept;

// ---------------------------------------------------------------------------
// UTF-8 checking (informational string validation)
// ---------------------------------------------------------------------------

bool is_valid_utf8(const uint8_t* data, size_t size) noexcept;

// ---------------------------------------------------------------------------
// Dtype codes (qbin-v3.md section 11.3)
// ---------------------------------------------------------------------------

enum class DTypeCode : uint16_t {
    kInvalid = 0,
    kF32 = 1,
    kF16 = 2,
    kI8 = 3,
    kI4 = 4,
    kI32 = 5,
    kU8 = 6,
    kBF16 = 7,
    kI16 = 8,
    kU16 = 9,
    kU32 = 10,
    kI64 = 11,
    kU64 = 12,
    kF8E4M3 = 13,
    kF8E5M2 = 14,
    kI2 = 15,
    kI3 = 16,
    kU2 = 17,
    kU3 = 18,
    kU4 = 19,
};

bool dtype_info(uint16_t code, uint32_t& bits, bool& is_float, bool& is_signed,
                const char*& name) noexcept;
bool dtype_from_name(std::string_view name, uint16_t& code) noexcept;
bool dtype_is_packed_subbyte(uint16_t code) noexcept;

// Little-endian IEEE binary16 / bfloat16 conversion helpers.
float f16_to_f32(uint16_t bits) noexcept;
uint16_t f32_to_f16(float value) noexcept;
float bf16_to_f32(uint16_t bits) noexcept;
uint16_t f32_to_bf16(float value) noexcept;
float f8_e4m3_to_f32(uint8_t bits) noexcept;
uint8_t f32_to_f8_e4m3(float value) noexcept;
float f8_e5m2_to_f32(uint8_t bits) noexcept;
uint8_t f32_to_f8_e5m2(float value) noexcept;

double round_half_even(double x) noexcept;

// Section entry metadata decoded from the directory (64-byte record).
struct SectionEntryV3 {
    uint32_t id = 0;
    uint16_t kind = 0;
    uint16_t flags = 0;
    uint64_t offset = 0;
    uint64_t size = 0;
    uint64_t count = 0;
    uint32_t crc32c = 0;
    uint32_t crc32 = 0;
    uint32_t alignment = kMinAlignment;
    uint32_t payload_version = 1;
};

bool parse_section_entry(const uint8_t* rec, SectionEntryV3& out) noexcept;
void write_section_entry(uint8_t* rec, const SectionEntryV3& entry) noexcept;

bool expected_kind_for_id(uint32_t id, uint16_t& kind) noexcept;
const char* section_id_name(uint32_t id) noexcept;
bool is_known_section_id(uint32_t id) noexcept;
bool is_supported_payload_version(uint32_t id, uint32_t pv) noexcept;

// String pool view over a mapped section 2 payload (v2 layout unchanged).
class StringPoolView {
public:
    V3Status bind(const uint8_t* payload, size_t payload_size,
                  uint64_t expected_count, bool verify_hashes = true);
    uint64_t count() const noexcept { return count_; }
    bool string(uint32_t id, const uint8_t*& data, uint32_t& len) const noexcept;
    bool string_view(uint32_t id, std::string_view& out) const noexcept;
    V3Status validate_string_id(uint32_t id) const;

private:
    const uint8_t* payload_ = nullptr;
    size_t payload_size_ = 0;
    uint64_t data_off_ = 40;
    uint64_t data_size_ = 0;
    uint64_t count_ = 0;
};

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
