#pragma once

// Deterministic trace similarity lookup: MinHash n-gram shingles, SimHash,
// TF cosine vectors and a token inverted index for candidate pruning.

#include <cstddef>
#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "common.hpp"
#include "hash.hpp"
#include "trace.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

struct SimilarityConfig {
    std::size_t minhash_k = 64;
    std::size_t shingle_size = 3;
    double minhash_weight = 0.5;
    double cosine_weight = 0.4;
    double simhash_weight = 0.1;
    std::size_t max_vector_terms = 4096;
};

struct TraceFingerprint {
    std::string id;
    std::string content_sha256;
    bool has_content = false;
    std::size_t token_count = 0;
    std::size_t content_bytes = 0;
    std::vector<std::uint64_t> minhash;
    std::uint64_t simhash = 0;
    TermVector vector;
};

std::string trace_semantic_text(const Trace& trace);
TraceFingerprint build_fingerprint(const Trace& trace,
                                   const SimilarityConfig& config = SimilarityConfig());

struct SimilarityMatch {
    std::string id;
    double score = 0.0;
    double minhash_jaccard = 0.0;
    double cosine = 0.0;
    double simhash_similarity = 0.0;
};

struct SimilarityQueryOptions {
    std::size_t top_k = 10;
    double min_score = 0.0;
    bool exclude_self = true;
    bool include_exact_content = true;
};

struct SimilarityIndexStats {
    std::uint64_t candidates_considered = 0;
    std::uint64_t comparisons = 0;
    std::uint64_t hits = 0;
    std::uint64_t adds = 0;
    std::uint64_t removes = 0;
};

std::string similarity_match_to_json(const SimilarityMatch& match, bool pretty = false);
std::string similarity_matches_to_json(const std::vector<SimilarityMatch>& matches,
                                       bool pretty = false);

class SimilarityIndex {
 public:
    explicit SimilarityIndex(const SimilarityConfig& config = SimilarityConfig());

    const SimilarityConfig& config() const noexcept { return config_; }
    void set_config(const SimilarityConfig& config) { config_ = config; }

    bool add(const TraceFingerprint& fingerprint);
    bool add_trace(const Trace& trace, Accounting* accounting = nullptr);
    bool remove(const std::string& id);
    void clear();
    bool contains(const std::string& id) const;
    std::size_t size() const noexcept { return entries_.size(); }
    const TraceFingerprint* find(const std::string& id) const;
    const std::map<std::string, TraceFingerprint>& entries() const noexcept { return entries_; }

    std::vector<SimilarityMatch> find_similar(
        const TraceFingerprint& query,
        const SimilarityQueryOptions& options = SimilarityQueryOptions(),
        Accounting* accounting = nullptr, BudgetTracker* budget = nullptr) const;

    std::vector<SimilarityMatch> find_similar_trace(
        const Trace& trace,
        const SimilarityQueryOptions& options = SimilarityQueryOptions(),
        Accounting* accounting = nullptr, BudgetTracker* budget = nullptr) const;

    SimilarityIndexStats stats() const noexcept { return stats_; }
    void reset_stats() noexcept { stats_ = SimilarityIndexStats(); }

 private:
    void index_terms(const TraceFingerprint& fingerprint);
    void remove_terms(const TraceFingerprint& fingerprint);

    SimilarityConfig config_;
    std::map<std::string, TraceFingerprint> entries_;
    std::map<std::string, std::set<std::string>> term_index_;
    SimilarityIndexStats stats_;
};

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
