// QWAN Qbin v2 index layer — core types.
//
// Self-contained definitions for the retrieval index (document ids, term ids,
// postings, skip metadata, BM25 statistics, on-disk header, error type).
// C++17 standard library only.
#pragma once

#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace qbin {
namespace index {

using DocId = uint32_t;
using TermId = uint32_t;

constexpr DocId kInvalidDocId = 0xFFFFFFFFu;
constexpr TermId kInvalidTermId = 0xFFFFFFFFu;
constexpr uint32_t kInvalidBlock = 0xFFFFFFFFu;

// ---------------------------------------------------------------------------
// Error handling
// ---------------------------------------------------------------------------

enum class IndexErrorCode : uint32_t {
    ok = 0,
    invalid_magic,
    unsupported_version,
    truncated_data,
    crc_mismatch,
    invalid_varint,
    invalid_header,
    invalid_layout,
    integer_overflow,
    term_not_found,
    doc_not_found,
    empty_index,
    io_error,
};

struct IndexError {
    IndexErrorCode code = IndexErrorCode::ok;
    std::string message;

    bool ok() const noexcept { return code == IndexErrorCode::ok; }
    explicit operator bool() const noexcept { return !ok(); }

    static IndexError success() { return IndexError{}; }
    static IndexError failure(IndexErrorCode c, std::string msg) {
        IndexError e;
        e.code = c;
        e.message = std::move(msg);
        return e;
    }
};

class IndexException : public std::runtime_error {
public:
    IndexException(IndexErrorCode code, const std::string& message)
        : std::runtime_error(message), code_(code) {}

    IndexErrorCode code() const noexcept { return code_; }

private:
    IndexErrorCode code_;
};

[[noreturn]] inline void throw_index_error(IndexErrorCode code, const std::string& message) {
    throw IndexException(code, message);
}

inline const char* error_code_name(IndexErrorCode code) noexcept {
    switch (code) {
        case IndexErrorCode::ok: return "ok";
        case IndexErrorCode::invalid_magic: return "invalid_magic";
        case IndexErrorCode::unsupported_version: return "unsupported_version";
        case IndexErrorCode::truncated_data: return "truncated_data";
        case IndexErrorCode::crc_mismatch: return "crc_mismatch";
        case IndexErrorCode::invalid_varint: return "invalid_varint";
        case IndexErrorCode::invalid_header: return "invalid_header";
        case IndexErrorCode::invalid_layout: return "invalid_layout";
        case IndexErrorCode::integer_overflow: return "integer_overflow";
        case IndexErrorCode::term_not_found: return "term_not_found";
        case IndexErrorCode::doc_not_found: return "doc_not_found";
        case IndexErrorCode::empty_index: return "empty_index";
        case IndexErrorCode::io_error: return "io_error";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
// Public data records
// ---------------------------------------------------------------------------

// Input document for build_from_documents / build_from_raw.
// `id` is the external document identifier (caller owned, must be unique).
// `text` is the raw document text fed to the analyzer.
// `metadata` is opaque caller bytes (for example a path or JSON blob) stored
// verbatim alongside the document.
struct Document {
    std::string id;
    std::string text;
    std::string metadata;
};

// One posting: a document that contains a term and its raw term frequency.
struct Posting {
    DocId doc_id = 0;
    uint32_t term_freq = 0;
};

// BM25 corpus statistics.
struct BM25Stats {
    uint64_t doc_count = 0;
    uint64_t total_terms = 0;  // sum of document lengths in tokens
    double avgdl = 0.0;        // total_terms / doc_count (0 when empty)
    double k1 = 1.2;
    double b = 0.75;
};

// Fixed posting block header stored at the start of every encoded block in the
// postings byte stream (16 bytes, little-endian).
struct PostingBlockHeader {
    uint32_t last_doc_id = 0;       // largest doc id in the block
    uint16_t count = 0;             // number of postings in the block
    uint16_t reserved = 0;
    uint32_t payload_bytes = 0;     // length of the encoded payload
    uint32_t payload_crc32c = 0;    // CRC32C over exactly payload_bytes

    static constexpr uint32_t kSize = 16;
};

// Skip metadata for one posting block (24 bytes, little-endian).
// Entries for a term are consecutive; TermInfo::block_start points at the
// first entry and TermInfo::block_count gives their number.
struct SkipEntry {
    TermId term_id = 0;
    uint32_t block_index = 0;       // block ordinal within the term's list
    uint32_t last_doc_id = 0;       // duplicate of PostingBlockHeader::last_doc_id
    uint32_t prefix_count = 0;      // postings in this and all earlier blocks
    uint64_t postings_off = 0;      // byte offset of block header in IndexPostings
};

// Term dictionary record (32 bytes, little-endian).
struct TermInfo {
    TermId term_id = 0;
    uint32_t doc_freq = 0;
    uint64_t postings_off = 0;      // offset of first block in IndexPostings
    uint32_t block_start = 0;       // first SkipRec index for this term
    uint32_t block_count = 0;       // number of posting blocks
    uint32_t term_off = 0;          // byte offset into term string blob
    uint32_t term_len = 0;          // byte length of term string
};

// Document table record (64 bytes, little-endian). Offsets are relative to the
// start of the document content blob held by the index.
struct DocRec {
    uint32_t internal_id = 0;
    uint32_t flags = 0;
    uint64_t id_off = 0;            // external id bytes in content blob
    uint64_t id_len = 0;
    uint64_t content_off = 0;       // document text bytes in content blob
    uint64_t content_len = 0;
    uint64_t meta_off = 0;          // metadata bytes in content blob
    uint64_t meta_len = 0;
    uint32_t content_crc32c = 0;    // CRC32C over content_len bytes
    uint32_t doc_len = 0;           // token count used for BM25 length norm

    static constexpr uint32_t kSize = 64;
};

// External id -> internal id map entry (32 bytes, little-endian). Entries are
// sorted by external id bytes and unique. Offsets are relative to the document
// content blob.
struct DocIdEntry {
    uint32_t internal_id = 0;
    uint32_t id_len = 0;
    uint64_t id_off = 0;
    uint64_t content_off = 0;
    uint64_t content_len = 0;

    static constexpr uint32_t kSize = 32;
};

// Self-contained index payload header (128 bytes, little-endian). Used for the
// qbin Index section payload (IndexConfig..IndexDocMap, section IDs 64..70).
// The normative spec for those sections is still pending; field assignments
// follow the assumed layout documented in docs/swarm/A04-report.md.
struct IndexHeader {
    uint16_t version_major = 2;
    uint16_t version_minor = 0;
    uint32_t header_size = 128;
    uint32_t flags = 0;             // bit0 lowercase, bit1 ascii_fold
    uint32_t doc_count = 0;
    uint32_t term_count = 0;
    uint32_t block_count = 0;
    uint32_t skip_count = 0;
    uint32_t docmap_count = 0;
    uint32_t reserved0 = 0;
    uint32_t reserved1 = 0;
    uint64_t total_terms = 0;
    uint64_t content_bytes = 0;
    uint64_t docs_bytes = 0;
    uint64_t termstr_bytes = 0;
    uint64_t terms_bytes = 0;
    uint64_t postings_bytes = 0;
    uint64_t skips_bytes = 0;
    uint64_t docmap_bytes = 0;
    uint32_t payload_crc32c = 0;
    uint32_t header_crc32c = 0;
    uint64_t reserved2 = 0;

    static constexpr uint32_t kSize = 128;
    static constexpr uint8_t kMagic[8] = {'Q', 'B', 'I', 'D', 'X', '2', '\0', '\0'};
};

// Header of the IndexDocMap sub-table (32 bytes, little-endian).
struct DocIdMapHeader {
    uint32_t entry_count = 0;
    uint32_t reserved = 0;
    uint64_t entries_bytes = 0;
    uint32_t entries_crc32c = 0;
    uint32_t reserved2 = 0;

    static constexpr uint32_t kSize = 32;
    static constexpr uint8_t kMagic[8] = {'Q', 'B', 'D', 'M', '2', '\0', '\0', '\0'};
};

// Analyzer feature bits stored in IndexHeader::flags.
constexpr uint32_t kAnalyzerFlagLowercase = 1u << 0;
constexpr uint32_t kAnalyzerFlagAsciiFold = 1u << 1;
constexpr uint32_t kAnalyzerKnownFlags = kAnalyzerFlagLowercase | kAnalyzerFlagAsciiFold;

}  // namespace index
}  // namespace qbin
