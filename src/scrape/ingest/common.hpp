// QWAN knowledge ingestion / hybrid retrieval index — shared primitives.
//
// Self-contained C++17 standard-library only. No third-party AI, network, or
// external inference dependency is used anywhere in this module.
#pragma once

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace qwan::ingest {

// ---------------------------------------------------------------------------
// Status / error codes
// ---------------------------------------------------------------------------

enum class ErrorCode : uint32_t {
    ok = 0,
    invalid_argument,
    not_found,
    duplicate,
    io_error,
    corrupt_data,
    unsupported_version,
    budget_exceeded,
    internal_error,
};

const char* error_code_name(ErrorCode code) noexcept;

struct Status {
    ErrorCode code = ErrorCode::ok;
    std::string message;

    Status() = default;
    Status(ErrorCode c, std::string msg) : code(c), message(std::move(msg)) {}

    bool ok() const noexcept { return code == ErrorCode::ok; }
    explicit operator bool() const noexcept { return ok(); }

    static Status success() { return Status(); }
    static Status failure(ErrorCode c, std::string msg) {
        return Status(c, std::move(msg));
    }
};

// ---------------------------------------------------------------------------
// Compatibility constants
// ---------------------------------------------------------------------------

// Logical format version of snapshots emitted by this module.
constexpr uint32_t kFormatVersion = 1;

// qbin v3 section IDs used by the hybrid index. IDs 2, 5 and 64..71 are
// normative v3/v2 sections; 256..261 are optional experimental extension
// sections (kind 19) documented in docs/swarm/A32-report.md.
constexpr uint32_t kSectionStrings = 2;
constexpr uint32_t kSectionGraph = 5;
constexpr uint32_t kSectionIndexConfig = 64;
constexpr uint32_t kSectionIndexDocs = 65;
constexpr uint32_t kSectionIndexDocContent = 66;
constexpr uint32_t kSectionIndexTerms = 67;
constexpr uint32_t kSectionIndexPostings = 68;
constexpr uint32_t kSectionIndexSkip = 69;
constexpr uint32_t kSectionIndexDocMap = 70;
constexpr uint32_t kSectionIndexBinding = 71;
constexpr uint32_t kSectionChunkTable = 256;
constexpr uint32_t kSectionEmbeddingHeader = 257;
constexpr uint32_t kSectionEmbeddingData = 258;
constexpr uint32_t kSectionHybridManifest = 259;
constexpr uint32_t kSectionDocMetaTable = 260;
constexpr uint32_t kSectionDocMetaData = 261;

constexpr uint16_t kKindStrings = 2;
constexpr uint16_t kKindIndex = 6;
constexpr uint16_t kKindSectionGraph = 9;
constexpr uint16_t kKindExtension = 19;

// qbin section directory flags.
constexpr uint16_t kSectionFlagRequired = 1u << 0;
constexpr uint16_t kSectionFlagBlob = 1u << 1;
constexpr uint16_t kSectionFlagStreaming = 1u << 3;

// qbin v3 document flags (section 65 DocRec.flags).
constexpr uint32_t kDocFlagHasAnswer = 1u << 0;
constexpr uint32_t kDocFlagIsCode = 1u << 1;
constexpr uint32_t kDocFlagIsReasoning = 1u << 2;
constexpr uint32_t kDocFlagIsCorpus = 1u << 3;
constexpr uint32_t kDocFlagHasEmbedding = 1u << 4;
constexpr uint32_t kDocFlagKnownMask = 0x1Fu;

// ---------------------------------------------------------------------------
// Deterministic hashing / checksums / varints
// ---------------------------------------------------------------------------

uint64_t fnv1a64(const void* data, size_t size, uint64_t basis = 14695981039346656037ULL) noexcept;
inline uint64_t fnv1a64(std::string_view s, uint64_t basis = 14695981039346656037ULL) noexcept {
    return fnv1a64(s.data(), s.size(), basis);
}

// CRC32C (Castagnoli, reflected 0x82F63B78) and CRC32 (IEEE, reflected
// 0xEDB88320). Both use init 0xFFFFFFFF and final XOR 0xFFFFFFFF.
uint32_t crc32c(const void* data, size_t size, uint32_t initial_crc = 0) noexcept;
inline uint32_t crc32c(std::string_view s, uint32_t initial_crc = 0) noexcept {
    return crc32c(s.data(), s.size(), initial_crc);
}
uint32_t crc32(const void* data, size_t size, uint32_t initial_crc = 0) noexcept;

// Canonical unsigned LEB128. decode rejects overlong/overflowing values and
// advances `pos` only on success.
bool encode_uvarint(uint64_t value, std::vector<uint8_t>& out);
bool decode_uvarint(const uint8_t* data, size_t size, size_t& pos, uint64_t& out) noexcept;

// Deterministic pseudo-random mixer used by the projection encoder.
uint64_t splitmix64(uint64_t x) noexcept;

// Unsigned-byte lexicographic comparator for deterministic string ordering.
struct ByteLess {
    bool operator()(const std::string& a, const std::string& b) const noexcept {
        const size_t n = a.size() < b.size() ? a.size() : b.size();
        for (size_t i = 0; i < n; ++i) {
            const unsigned char ca = static_cast<unsigned char>(a[i]);
            const unsigned char cb = static_cast<unsigned char>(b[i]);
            if (ca != cb) return ca < cb;
        }
        return a.size() < b.size();
    }
};

// ---------------------------------------------------------------------------
// Little-endian binary writer / bounded reader
// ---------------------------------------------------------------------------

struct ByteWriter {
    std::vector<uint8_t> bytes;

    void u8(uint8_t v) { bytes.push_back(v); }
    void u16(uint16_t v);
    void u32(uint32_t v);
    void u64(uint64_t v);
    void i32(int32_t v) { u32(static_cast<uint32_t>(v)); }
    void f32(float v);
    void f64(double v);
    void raw(const void* data, size_t size);
    void zeros(size_t count);
    void string_raw(std::string_view s) { raw(s.data(), s.size()); }
    void patch_u32(size_t off, uint32_t v);
    void patch_u64(size_t off, uint64_t v);

    size_t size() const noexcept { return bytes.size(); }
    void align_to(size_t alignment, uint8_t pad = 0);
};

struct ByteReader {
    const uint8_t* data = nullptr;
    size_t size = 0;
    size_t pos = 0;

    ByteReader() = default;
    ByteReader(const uint8_t* d, size_t n) : data(d), size(n), pos(0) {}
    explicit ByteReader(const std::vector<uint8_t>& v) : data(v.data()), size(v.size()), pos(0) {}

    size_t remaining() const noexcept { return pos <= size ? size - pos : 0; }
    bool has(size_t n) const noexcept { return pos <= size && n <= size - pos; }
    bool skip(size_t n) noexcept;
    bool align_to(size_t alignment) noexcept;
    bool u8(uint8_t& out) noexcept;
    bool u16(uint16_t& out) noexcept;
    bool u32(uint32_t& out) noexcept;
    bool u64(uint64_t& out) noexcept;
    bool i32(int32_t& out) noexcept;
    bool f32(float& out) noexcept;
    bool f64(double& out) noexcept;
    bool raw(void* out, size_t n) noexcept;
    bool bytes(size_t n, std::string& out);
    bool slice(size_t n, const uint8_t*& ptr) noexcept;
};

std::string hex_u64(uint64_t value);
bool checked_mul_u64(uint64_t a, uint64_t b, uint64_t& out) noexcept;
bool checked_add_u64(uint64_t a, uint64_t b, uint64_t& out) noexcept;

}  // namespace qwan::ingest
