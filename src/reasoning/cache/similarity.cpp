#include "similarity.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

#include "json.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

std::string trace_semantic_text(const Trace& trace) {
    std::string text;
    text.reserve(trace_content_bytes(trace) + trace.metadata.task.size() + 64);
    if (!trace.metadata.task.empty()) {
        text.append(trace.metadata.task);
        text.push_back('\n');
    }
    for (const auto& event : trace.events) {
        text.append(event.kind);
        text.push_back('\n');
        if (!event.name.empty()) {
            text.append(event.name);
            text.push_back('\n');
        }
        text.append(event.content);
        text.push_back('\n');
    }
    return text;
}

TraceFingerprint build_fingerprint(const Trace& trace,
                                   const SimilarityConfig& config) {
    TraceFingerprint fp;
    fp.id = trace.id;
    const std::string semantic = trace_semantic_text(trace);
    fp.content_bytes = semantic.size();
    fp.content_sha256 = sha256_hex(semantic);
    fp.token_count = tokenize(semantic).size();
    fp.has_content = fp.token_count > 0 || !semantic.empty();
    fp.minhash = minhash_signature(semantic, config.minhash_k,
                                   config.shingle_size);
    fp.simhash = simhash64(semantic);
    fp.vector = term_vector(semantic);
    if (fp.vector.size() > config.max_vector_terms && config.max_vector_terms > 0) {
        std::vector<std::pair<std::string, double>> ranked(fp.vector.begin(),
                                                           fp.vector.end());
        std::sort(ranked.begin(), ranked.end(),
                  [](const auto& a, const auto& b) {
                      if (a.second != b.second) return a.second > b.second;
                      return a.first < b.first;
                  });
        ranked.resize(config.max_vector_terms);
        fp.vector.clear();
        double norm = 0.0;
        for (const auto& entry : ranked) {
            norm += entry.second * entry.second;
            fp.vector[entry.first] = entry.second;
        }
        norm = std::sqrt(norm);
        if (norm > 0.0) {
            for (auto& entry : fp.vector) entry.second /= norm;
        }
    }
    return fp;
}

std::string similarity_match_to_json(const SimilarityMatch& match, bool pretty) {
    Json root = Json::object();
    root.set("id", Json::string(match.id));
    root.set("score", Json::number(match.score));
    root.set("minhash_jaccard", Json::number(match.minhash_jaccard));
    root.set("cosine", Json::number(match.cosine));
    root.set("simhash_similarity", Json::number(match.simhash_similarity));
    return root.dump(pretty ? 2 : -1);
}

std::string similarity_matches_to_json(const std::vector<SimilarityMatch>& matches,
                                       bool pretty) {
    Json root = Json::object();
    root.set("schema", Json::string("qwan.reasoning.similarity/1"));
    Json list = Json::array();
    for (const auto& match : matches) {
        Json item = Json::object();
        item.set("id", Json::string(match.id));
        item.set("score", Json::number(match.score));
        item.set("minhash_jaccard", Json::number(match.minhash_jaccard));
        item.set("cosine", Json::number(match.cosine));
        item.set("simhash_similarity", Json::number(match.simhash_similarity));
        list.push_back(std::move(item));
    }
    root.set("matches", std::move(list));
    return root.dump(pretty ? 2 : -1);
}

SimilarityIndex::SimilarityIndex(const SimilarityConfig& config)
    : config_(config) {}

void SimilarityIndex::index_terms(const TraceFingerprint& fingerprint) {
    for (const auto& entry : fingerprint.vector) {
        term_index_[entry.first].insert(fingerprint.id);
    }
}

void SimilarityIndex::remove_terms(const TraceFingerprint& fingerprint) {
    for (const auto& entry : fingerprint.vector) {
        auto it = term_index_.find(entry.first);
        if (it == term_index_.end()) continue;
        it->second.erase(fingerprint.id);
        if (it->second.empty()) term_index_.erase(it);
    }
}

bool SimilarityIndex::add(const TraceFingerprint& fingerprint) {
    if (fingerprint.id.empty()) return false;
    auto existing = entries_.find(fingerprint.id);
    if (existing != entries_.end()) {
        remove_terms(existing->second);
        existing->second = fingerprint;
    } else {
        entries_.emplace(fingerprint.id, fingerprint);
    }
    index_terms(fingerprint);
    ++stats_.adds;
    return true;
}

bool SimilarityIndex::add_trace(const Trace& trace, Accounting* accounting) {
    if (trace.id.empty()) return false;
    const TraceFingerprint fp = build_fingerprint(trace, config_);
    const bool ok = add(fp);
    if (ok && accounting != nullptr) ++accounting->traces_written;
    return ok;
}

bool SimilarityIndex::remove(const std::string& id) {
    auto it = entries_.find(id);
    if (it == entries_.end()) return false;
    remove_terms(it->second);
    entries_.erase(it);
    ++stats_.removes;
    return true;
}

void SimilarityIndex::clear() {
    entries_.clear();
    term_index_.clear();
}

bool SimilarityIndex::contains(const std::string& id) const {
    return entries_.find(id) != entries_.end();
}

const TraceFingerprint* SimilarityIndex::find(const std::string& id) const {
    auto it = entries_.find(id);
    return it == entries_.end() ? nullptr : &it->second;
}

std::vector<SimilarityMatch> SimilarityIndex::find_similar(
    const TraceFingerprint& query, const SimilarityQueryOptions& options,
    Accounting* accounting, BudgetTracker* budget) const {
    std::vector<SimilarityMatch> matches;
    if (entries_.empty()) return matches;
    if (!query.has_content && query.vector.empty()) return matches;

    // Candidate selection: inverted-index postings for query terms, with an
    // exact-content fast path; fall back to all entries for empty vectors.
    std::set<std::string> candidates;
    if (options.include_exact_content && !query.content_sha256.empty()) {
        for (const auto& entry : entries_) {
            if (entry.second.content_sha256 == query.content_sha256) {
                candidates.insert(entry.first);
            }
        }
    }
    if (!query.vector.empty()) {
        for (const auto& term : query.vector) {
            auto it = term_index_.find(term.first);
            if (it == term_index_.end()) continue;
            for (const auto& id : it->second) {
                if (options.exclude_self && id == query.id) continue;
                candidates.insert(id);
            }
        }
    } else {
        for (const auto& entry : entries_) {
            if (options.exclude_self && entry.first == query.id) continue;
            candidates.insert(entry.first);
        }
    }
    if (options.exclude_self && !query.id.empty()) candidates.erase(query.id);
    if (candidates.empty()) return matches;

    if (accounting != nullptr) {
        accounting->similarity_candidates += candidates.size();
    }

    const double weight_sum =
        config_.minhash_weight + config_.cosine_weight + config_.simhash_weight;
    const double inv_weight =
        weight_sum > 0.0 ? 1.0 / weight_sum : 1.0;

    for (const auto& id : candidates) {
        if (budget != nullptr) {
            if (!budget->consume_comparisons(1)) {
                if (accounting != nullptr) ++accounting->budget_rejections;
                break;
            }
        }
        const TraceFingerprint& candidate = entries_.at(id);
        if (!candidate.has_content && !query.has_content) continue;
        const double jaccard =
            minhash_jaccard(query.minhash, candidate.minhash);
        const double cosine = cosine_similarity(query.vector, candidate.vector);
        const double sim =
            simhash_similarity(query.simhash, candidate.simhash);
        double score =
            (config_.minhash_weight * jaccard + config_.cosine_weight * cosine +
             config_.simhash_weight * sim) *
            inv_weight;
        if (!std::isfinite(score)) score = 0.0;
        if (score < 0.0) score = 0.0;
        if (score > 1.0) score = 1.0;
        if (accounting != nullptr) ++accounting->similarity_comparisons;
        if (accounting != nullptr && score >= options.min_score) {
            ++accounting->similarity_hits;
        }
        if (score < options.min_score) continue;
        SimilarityMatch match;
        match.id = id;
        match.score = score;
        match.minhash_jaccard = jaccard;
        match.cosine = cosine;
        match.simhash_similarity = sim;
        matches.push_back(std::move(match));
    }

    std::sort(matches.begin(), matches.end(),
              [](const SimilarityMatch& a, const SimilarityMatch& b) {
                  if (a.score != b.score) return a.score > b.score;
                  return a.id < b.id;
              });
    if (options.top_k > 0 && matches.size() > options.top_k) {
        matches.resize(options.top_k);
    }
    // Stats are mutable in const method? find_similar is const; stats_ update
    // would require mutable. We count in accounting instead; leave index stats
    // for mutating operations.
    return matches;
}

std::vector<SimilarityMatch> SimilarityIndex::find_similar_trace(
    const Trace& trace, const SimilarityQueryOptions& options,
    Accounting* accounting, BudgetTracker* budget) const {
    const TraceFingerprint fp = build_fingerprint(trace, config_);
    return find_similar(fp, options, accounting, budget);
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
