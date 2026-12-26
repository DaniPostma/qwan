// QWAN Qbin v2 index layer — in-memory inverted index.
//
// Stores a sorted term dictionary, delta-varint encoded posting blocks with
// block-level skip metadata, document lengths, external-id-to-internal-id map
// and the raw document blob (external id, text, metadata). Posting blocks are
// laid out exactly as they are serialized into the qbin IndexPostings section,
// so in-memory and on-disk representations share the same codec.
#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <string_view>
#include <vector>

#include "analyzer.hpp"
#include "types.hpp"

namespace qbin {
namespace index {

class InvertedIndex;

// Forward-only cursor over one term's posting list. `seek(target)` uses the
// block skip metadata to jump directly to the first block whose last_doc_id is
// >= target, then scans within that block. A cursor never moves backwards.
class PostingCursor {
public:
    PostingCursor() = default;
    PostingCursor(const InvertedIndex* index, TermId term_id);

    bool valid() const noexcept;
    DocId doc_id() const noexcept;
    const Posting& posting() const noexcept;

    // Advances to the next posting. Returns false when the list is exhausted.
    bool next();

    // Advances to the first posting with doc_id >= target. Returns false when
    // no such posting exists (cursor becomes invalid/exhausted).
    bool seek(DocId target);

    // Rewinds to before the first posting.
    void reset();

    TermId term_id() const noexcept { return term_id_; }

private:
    friend class InvertedIndex;
    bool load_block(uint32_t ordinal);

    const InvertedIndex* index_ = nullptr;
    TermId term_id_ = kInvalidTermId;
    const TermInfo* term_ = nullptr;
    const SkipEntry* skips_ = nullptr;
    uint32_t block_cursor_ = kInvalidBlock;
    size_t pos_ = 0;
    bool ended_ = false;
    std::vector<Posting> block_;
};

class InvertedIndex {
public:
    static constexpr uint32_t kPostingBlockSize = 128;

    InvertedIndex() = default;

    // Builds the index from documents. Internal doc ids are assigned in input
    // order (0..n-1); duplicate/empty external ids are rejected. Terms are
    // assigned ids in ascending byte-lexicographic order. Throws IndexException
    // on invalid input or analysis failure.
    void build_from_documents(const std::vector<Document>& documents, AnalyzerConfig cfg = {});

    // Alias for build_from_documents for raw corpora (id, text, metadata).
    void build_from_raw(const std::vector<Document>& documents, AnalyzerConfig cfg = {});

    void clear();

    bool empty() const noexcept { return doc_recs_.empty(); }
    uint32_t doc_count() const noexcept { return static_cast<uint32_t>(doc_recs_.size()); }
    uint32_t term_count() const noexcept { return static_cast<uint32_t>(terms_.size()); }
    uint32_t block_count() const noexcept { return static_cast<uint32_t>(skips_.size()); }
    uint64_t total_terms() const noexcept { return total_terms_; }
    double avgdl() const noexcept { return avgdl_; }
    const AnalyzerConfig& analyzer_config() const noexcept { return analyzer_config_; }
    BM25Stats bm25_stats() const noexcept;

    // Term lookup (binary search over sorted terms). Returns nullptr if absent.
    const TermInfo* lookup(std::string_view term) const;
    const TermInfo* term_info(TermId id) const noexcept;
    std::string_view term_string(TermId id) const;
    uint32_t doc_freq(TermId id) const noexcept;

    // Decodes a term's full posting list (ascending doc ids).
    std::vector<Posting> decode_postings(TermId id) const;
    std::vector<Posting> decode_postings(std::string_view term) const;

    // Iterates a term's postings. Returns false when the term is not present;
    // otherwise returns true after calling fn for every posting in doc order.
    bool for_each_posting(std::string_view term, const std::function<void(const Posting&)>& fn) const;

    // Direct access to the skip records for a term (block_start..+block_count).
    // Sets count to the number of entries; returns nullptr when the id is bad.
    const SkipEntry* skip_entries(TermId id, size_t& count) const noexcept;

    // Lexicographic prefix enumeration over the sorted term dictionary.
    std::vector<std::string> terms_with_prefix(std::string_view prefix,
                                               size_t max_results = 64) const;

    PostingCursor posting_cursor(TermId id) const;
    PostingCursor posting_cursor(std::string_view term) const;

    // Intersects two or more terms using PostingCursor::seek (skip jumps).
    // Returns ascending doc ids present in every term. Empty term list yields
    // an empty result. Throws IndexException if any term id is invalid.
    std::vector<DocId> intersect(const std::vector<TermId>& term_ids) const;

    // Document accessors.
    uint32_t doc_length(DocId id) const noexcept;
    std::string_view external_id(DocId id) const noexcept;
    std::string_view document_content(DocId id) const noexcept;
    std::string_view document_metadata(DocId id) const noexcept;
    Document fetch_document(DocId id) const;
    DocId internal_id_for(std::string_view external_id) const noexcept;

    // Raw structure accessors used by serialization and tests.
    const std::vector<DocRec>& doc_records() const noexcept { return doc_recs_; }
    const std::vector<uint8_t>& content_blob() const noexcept { return content_blob_; }
    const std::string& term_string_blob() const noexcept { return term_str_blob_; }
    const std::vector<TermInfo>& terms() const noexcept { return terms_; }
    const std::vector<SkipEntry>& skips() const noexcept { return skips_; }
    const std::vector<DocIdEntry>& doc_map() const noexcept { return doc_map_; }
    const std::vector<uint8_t>& postings_bytes() const noexcept { return postings_; }

private:
    friend struct IndexIoAccess;
    friend class PostingCursor;

    bool load_block_for(const SkipEntry& skip, std::vector<Posting>& out) const;
    std::string_view content_view(uint64_t off, uint64_t len) const noexcept;
    std::string_view entry_id_view(const DocIdEntry& entry) const noexcept;

    AnalyzerConfig analyzer_config_{};
    std::vector<DocRec> doc_recs_;
    std::vector<uint8_t> content_blob_;
    std::string term_str_blob_;
    std::vector<TermInfo> terms_;
    std::vector<std::string> term_strings_;
    std::vector<uint8_t> postings_;
    std::vector<SkipEntry> skips_;
    std::vector<DocIdEntry> doc_map_;
    uint64_t total_terms_ = 0;
    double avgdl_ = 0.0;
};

// Helper used by serialization: flags derived from analyzer config.
inline uint32_t analyzer_flags(AnalyzerConfig cfg) noexcept {
    uint32_t flags = 0;
    if (cfg.lowercase) flags |= kAnalyzerFlagLowercase;
    if (cfg.ascii_fold) flags |= kAnalyzerFlagAsciiFold;
    return flags;
}

inline AnalyzerConfig analyzer_config_from_flags(uint32_t flags) noexcept {
    AnalyzerConfig cfg;
    cfg.lowercase = (flags & kAnalyzerFlagLowercase) != 0;
    cfg.ascii_fold = (flags & kAnalyzerFlagAsciiFold) != 0;
    return cfg;
}

}  // namespace index
}  // namespace qbin
