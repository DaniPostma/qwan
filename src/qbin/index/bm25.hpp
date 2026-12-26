// QWAN Qbin v2 index layer — BM25 scoring.
//
// Okapi BM25 over the inverted index posting lists. Query terms are analyzed
// with the index's analyzer configuration; duplicate query tokens contribute a
// query-term-frequency weight (when enabled). Search uses a bounded top-k heap
// with deterministic tie-breaking (score descending, then internal doc id
// ascending). Explain APIs return per-term score breakdowns and use posting
// cursor seeks (skip metadata) to locate each term's entry for a document.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

#include "inverted_index.hpp"

namespace qbin {
namespace index {

struct BM25Config {
    double k1 = 1.2;             // term-frequency saturation (>= 0)
    double b = 0.75;             // length normalization in [0, 1]
    bool use_query_tf = true;    // weight by query term frequency
};

struct QueryTerm {
    std::string term;
    uint32_t qtf = 0;
};

struct SearchHit {
    DocId doc_id = kInvalidDocId;
    double score = 0.0;
};

struct TermContribution {
    std::string term;
    TermId term_id = kInvalidTermId;
    uint32_t tf = 0;
    uint32_t doc_freq = 0;
    uint32_t doc_len = 0;
    double idf = 0.0;
    double bm25_score = 0.0;    // idf * tf_saturation (without query weight)
    double query_weight = 1.0;
    double contribution = 0.0;  // query_weight * bm25_score
};

struct ScoreBreakdown {
    DocId doc_id = kInvalidDocId;
    std::string external_id;
    double total = 0.0;
    std::vector<TermContribution> terms;
};

class BM25 {
public:
    // Throws IndexException(invalid_layout) for non-finite or out-of-range
    // parameters (k1 < 0, b outside [0, 1]).
    explicit BM25(const InvertedIndex& index, BM25Config config = {});

    const InvertedIndex& index() const noexcept { return *index_; }
    const BM25Config& config() const noexcept { return config_; }

    // Robertson-Sparck Jones IDF: log(1 + (N - df + 0.5) / (df + 0.5)).
    double idf(uint32_t doc_freq) const noexcept;

    // Full BM25 score contribution for one term/document: idf(df) *
    // (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / avgdl)).
    double term_score(uint32_t tf, uint32_t doc_len, uint32_t doc_freq) const noexcept;

    // Tokenizes and counts query terms using the supplied analyzer config.
    // Returns terms sorted byte-lexicographically, each with its query count.
    static std::vector<QueryTerm> parse_query(std::string_view query, AnalyzerConfig cfg);
    std::vector<QueryTerm> parse_query(std::string_view query) const;

    std::vector<SearchHit> search(std::string_view query, size_t top_k = 10) const;

    // Terms are treated as already-analyzed literal terms; duplicates increase
    // the query term frequency.
    std::vector<SearchHit> search_terms(const std::vector<std::string>& terms,
                                        size_t top_k = 10) const;

    std::vector<SearchHit> search_query(const std::vector<QueryTerm>& query_terms,
                                        size_t top_k = 10) const;

    // Top-k breakdowns, ordered identically to search().
    std::vector<ScoreBreakdown> explain(std::string_view query, size_t top_k = 10) const;

    // Breakdown for a single document. Terms absent from the document are
    // omitted from the breakdown term list. Throws IndexException(doc_not_found)
    // for an invalid doc id.
    ScoreBreakdown explain_document(DocId doc_id, std::string_view query) const;

private:
    ScoreBreakdown explain_doc_with_terms(DocId doc_id,
                                          const std::vector<QueryTerm>& terms) const;

    const InvertedIndex* index_ = nullptr;
    BM25Config config_{};
};

}  // namespace index
}  // namespace qbin
