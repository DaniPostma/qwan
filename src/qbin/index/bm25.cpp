// QWAN Qbin v2 index layer — BM25 scoring implementation.
#include "bm25.hpp"

#include <algorithm>
#include <cmath>
#include <map>
#include <queue>
#include <unordered_map>
#include <utility>

namespace qbin {
namespace index {

namespace {

// Returns true when `a` ranks before `b`: higher score first, then lower
// internal doc id for deterministic tie-breaking.
struct HitBetter {
    bool operator()(const SearchHit& a, const SearchHit& b) const noexcept {
        if (a.score != b.score) return a.score > b.score;
        return a.doc_id < b.doc_id;
    }
};

double tf_saturation(uint32_t tf, uint32_t doc_len, double avgdl, double k1, double b) noexcept {
    if (tf == 0) return 0.0;
    const double dl = static_cast<double>(doc_len);
    const double avg = avgdl > 0.0 ? avgdl : 1.0;
    const double norm = (1.0 - b) + b * (dl / avg);
    const double denom = static_cast<double>(tf) + k1 * norm;
    if (!(denom > 0.0)) return 0.0;
    return (static_cast<double>(tf) * (k1 + 1.0)) / denom;
}

double query_weight_for(const QueryTerm& qt, const BM25Config& cfg) noexcept {
    if (!cfg.use_query_tf) return 1.0;
    return static_cast<double>(qt.qtf);
}

void validate_config(const BM25Config& cfg) {
    if (!std::isfinite(cfg.k1) || cfg.k1 < 0.0) {
        throw_index_error(IndexErrorCode::invalid_layout, "BM25 k1 must be finite and >= 0");
    }
    if (!std::isfinite(cfg.b) || cfg.b < 0.0 || cfg.b > 1.0) {
        throw_index_error(IndexErrorCode::invalid_layout, "BM25 b must be finite and in [0,1]");
    }
}

}  // namespace

BM25::BM25(const InvertedIndex& index, BM25Config config) : index_(&index), config_(config) {
    validate_config(config_);
}

double BM25::idf(uint32_t doc_freq) const noexcept {
    const double n = static_cast<double>(index_->doc_count());
    if (doc_freq == 0 || n <= 0.0) return 0.0;
    double d = static_cast<double>(doc_freq);
    if (d > n) d = n;
    return std::log(1.0 + (n - d + 0.5) / (d + 0.5));
}

double BM25::term_score(uint32_t tf, uint32_t doc_len, uint32_t doc_freq) const noexcept {
    if (tf == 0 || doc_freq == 0) return 0.0;
    return idf(doc_freq) * tf_saturation(tf, doc_len, index_->avgdl(), config_.k1, config_.b);
}

std::vector<QueryTerm> BM25::parse_query(std::string_view query, AnalyzerConfig cfg) {
    std::map<std::string, uint32_t> counts;
    const Analyzer analyzer = make_analyzer(cfg);
    analyzer(query, [&counts](std::string_view tok) {
        if (tok.empty()) return;
        std::string key(tok);
        auto it = counts.find(key);
        if (it == counts.end()) {
            counts.emplace(std::move(key), 1u);
        } else {
            ++it->second;
        }
    });
    std::vector<QueryTerm> out;
    out.reserve(counts.size());
    for (const auto& kv : counts) {
        QueryTerm qt;
        qt.term = kv.first;
        qt.qtf = kv.second;
        out.push_back(std::move(qt));
    }
    return out;
}

std::vector<QueryTerm> BM25::parse_query(std::string_view query) const {
    return parse_query(query, index_->analyzer_config());
}

std::vector<SearchHit> BM25::search_query(const std::vector<QueryTerm>& query_terms,
                                          size_t top_k) const {
    std::vector<SearchHit> results;
    if (top_k == 0 || query_terms.empty() || index_->doc_count() == 0) return results;

    std::unordered_map<DocId, double> scores;
    scores.reserve(index_->doc_count());

    for (const QueryTerm& qt : query_terms) {
        if (qt.term.empty() || qt.qtf == 0) continue;
        const TermInfo* info = index_->lookup(qt.term);
        if (info == nullptr) continue;
        const double qweight = query_weight_for(qt, config_);
        if (qweight == 0.0) continue;
        const double idfv = idf(info->doc_freq);
        if (idfv == 0.0) continue;
        const double avgdl = index_->avgdl();
        const double k1 = config_.k1;
        const double b = config_.b;

        PostingCursor cursor = index_->posting_cursor(info->term_id);
        while (cursor.next()) {
            const Posting& p = cursor.posting();
            const uint32_t dl = index_->doc_length(p.doc_id);
            const double contrib =
                qweight * idfv * tf_saturation(p.term_freq, dl, avgdl, k1, b);
            auto it = scores.find(p.doc_id);
            if (it == scores.end()) {
                scores.emplace(p.doc_id, contrib);
            } else {
                it->second += contrib;
            }
        }
    }

    if (scores.empty()) return results;

    // Bounded min-heap of the best `top_k` hits: heap top is the worst hit under
    // HitBetter. HitBetter ranks better hits as "less", so priority_queue's
    // default max-top exposes the worst.
    std::priority_queue<SearchHit, std::vector<SearchHit>, HitBetter> heap;
    const size_t limit = top_k;
    for (const auto& kv : scores) {
        SearchHit hit;
        hit.doc_id = kv.first;
        hit.score = kv.second;
        if (heap.size() < limit) {
            heap.push(hit);
        } else if (HitBetter{}(hit, heap.top())) {
            heap.pop();
            heap.push(hit);
        }
    }

    results.reserve(heap.size());
    while (!heap.empty()) {
        results.push_back(heap.top());
        heap.pop();
    }
    std::sort(results.begin(), results.end(), HitBetter{});
    return results;
}

std::vector<SearchHit> BM25::search(std::string_view query, size_t top_k) const {
    const std::vector<QueryTerm> terms = parse_query(query);
    return search_query(terms, top_k);
}

std::vector<SearchHit> BM25::search_terms(const std::vector<std::string>& terms,
                                          size_t top_k) const {
    std::map<std::string, uint32_t> counts;
    for (const std::string& term : terms) {
        if (term.empty()) continue;
        auto it = counts.find(term);
        if (it == counts.end()) {
            counts.emplace(term, 1u);
        } else {
            ++it->second;
        }
    }
    std::vector<QueryTerm> parsed;
    parsed.reserve(counts.size());
    for (const auto& kv : counts) {
        QueryTerm qt;
        qt.term = kv.first;
        qt.qtf = kv.second;
        parsed.push_back(std::move(qt));
    }
    return search_query(parsed, top_k);
}

ScoreBreakdown BM25::explain_doc_with_terms(DocId doc_id,
                                            const std::vector<QueryTerm>& terms) const {
    ScoreBreakdown breakdown;
    breakdown.doc_id = doc_id;
    const std::string_view ext = index_->external_id(doc_id);
    if (!ext.empty()) breakdown.external_id.assign(ext.data(), ext.size());

    const uint32_t dl = index_->doc_length(doc_id);
    const double avgdl = index_->avgdl();

    for (const QueryTerm& qt : terms) {
        if (qt.term.empty() || qt.qtf == 0) continue;
        const TermInfo* info = index_->lookup(qt.term);
        if (info == nullptr) continue;
        PostingCursor cursor = index_->posting_cursor(info->term_id);
        if (!cursor.seek(doc_id)) continue;
        if (!cursor.valid() || cursor.doc_id() != doc_id) continue;

        const Posting& p = cursor.posting();
        const double qweight = query_weight_for(qt, config_);
        const double idfv = idf(info->doc_freq);
        const double bm25_score =
            idfv * tf_saturation(p.term_freq, dl, avgdl, config_.k1, config_.b);
        const double contribution = qweight * bm25_score;

        TermContribution tc;
        tc.term = qt.term;
        tc.term_id = info->term_id;
        tc.tf = p.term_freq;
        tc.doc_freq = info->doc_freq;
        tc.doc_len = dl;
        tc.idf = idfv;
        tc.bm25_score = bm25_score;
        tc.query_weight = qweight;
        tc.contribution = contribution;
        breakdown.total += contribution;
        breakdown.terms.push_back(std::move(tc));
    }
    return breakdown;
}

ScoreBreakdown BM25::explain_document(DocId doc_id, std::string_view query) const {
    if (doc_id >= index_->doc_count()) {
        throw_index_error(IndexErrorCode::doc_not_found, "unknown document id");
    }
    const std::vector<QueryTerm> terms = parse_query(query);
    return explain_doc_with_terms(doc_id, terms);
}

std::vector<ScoreBreakdown> BM25::explain(std::string_view query, size_t top_k) const {
    std::vector<ScoreBreakdown> out;
    if (top_k == 0) return out;
    const std::vector<QueryTerm> terms = parse_query(query);
    const std::vector<SearchHit> hits = search_query(terms, top_k);
    out.reserve(hits.size());
    for (const SearchHit& hit : hits) {
        out.push_back(explain_doc_with_terms(hit.doc_id, terms));
    }
    return out;
}

}  // namespace index
}  // namespace qbin
