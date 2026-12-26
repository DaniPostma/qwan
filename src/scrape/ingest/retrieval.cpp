#include "retrieval.hpp"

#include <algorithm>
#include <cmath>
#include <map>
#include <set>
#include <string_view>
#include <utility>

namespace qwan::ingest {

namespace {

std::string trim_ascii(std::string_view s) {
    size_t b = 0;
    size_t e = s.size();
    auto is_space = [](unsigned char c) {
        return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v';
    };
    while (b < e && is_space(static_cast<unsigned char>(s[b]))) ++b;
    while (e > b && is_space(static_cast<unsigned char>(s[e - 1]))) --e;
    return std::string(s.substr(b, e - b));
}

bool metadata_matches(const std::string& metadata, const std::string& key,
                      const std::string& value) {
    if (key.empty()) return true;
    size_t start = 0;
    while (start <= metadata.size()) {
        size_t end = start;
        while (end < metadata.size() && metadata[end] != '\n' && metadata[end] != ';') ++end;
        const std::string segment =
            trim_ascii(std::string_view(metadata).substr(start, end - start));
        const size_t eq = segment.find('=');
        if (eq != std::string::npos) {
            const std::string k = trim_ascii(std::string_view(segment).substr(0, eq));
            const std::string v = trim_ascii(std::string_view(segment).substr(eq + 1));
            if (k == key && (value.empty() || v == value)) return true;
        }
        if (end >= metadata.size()) break;
        start = end + 1;
    }
    return false;
}

struct RankedCandidate {
    uint32_t chunk_id = 0;
    uint32_t doc_id = 0;
    uint32_t ordinal = 0;
    double score = 0.0;
    double lexical_score = 0.0;
    double neural_score = 0.0;
};

}  // namespace

bool document_matches_filter(const DocumentRecord& doc, const MetadataFilter& filter) {
    if (!doc.alive) return false;
    if (!filter.kinds.empty()) {
        bool kind_match = false;
        for (const std::string& kind : filter.kinds) {
            if (doc.kind == kind) {
                kind_match = true;
                break;
            }
        }
        if (!kind_match) return false;
    }
    if (!filter.path_prefix.empty()) {
        if (doc.path.size() < filter.path_prefix.size()) return false;
        if (doc.path.compare(0, filter.path_prefix.size(), filter.path_prefix) != 0) return false;
    }
    if (!filter.external_id_prefix.empty()) {
        if (doc.external_id.size() < filter.external_id_prefix.size()) return false;
        if (doc.external_id.compare(0, filter.external_id_prefix.size(),
                                    filter.external_id_prefix) != 0) {
            return false;
        }
    }
    if (!filter.title_contains.empty() &&
        doc.title.find(filter.title_contains) == std::string::npos) {
        return false;
    }
    if ((doc.flags & filter.required_flags) != filter.required_flags) return false;
    if ((doc.flags & filter.forbidden_flags) != 0) return false;
    if (!filter.metadata_key.empty() &&
        !metadata_matches(doc.metadata, filter.metadata_key, filter.metadata_value)) {
        return false;
    }
    return true;
}

Status Retriever::retrieve(const RetrievalRequest& request, RetrievalResponse& out) const {
    out = RetrievalResponse{};
    out.stats.generation = index_.generation();
    out.stats.embedding_dimension = index_.config().embedding_dimension;
    out.stats.candidate_k = request.candidate_k;

    if (request.mode != RetrievalMode::lexical && request.mode != RetrievalMode::neural &&
        request.mode != RetrievalMode::hybrid) {
        return Status::failure(ErrorCode::invalid_argument, "unknown retrieval mode");
    }

    const HybridConfig& config = index_.config();
    FusionMode fusion_mode = config.fusion_mode;
    float lexical_weight = config.lexical_weight;
    float neural_weight = config.neural_weight;
    uint32_t rrf_k = config.rrf_k;
    if (request.override_fusion) {
        fusion_mode = request.fusion_mode;
        lexical_weight = request.lexical_weight;
        neural_weight = request.neural_weight;
        rrf_k = request.rrf_k;
    }
    if (fusion_mode != FusionMode::weighted && fusion_mode != FusionMode::reciprocal_rank) {
        return Status::failure(ErrorCode::invalid_argument, "unknown fusion mode");
    }
    if (!std::isfinite(static_cast<double>(lexical_weight)) ||
        !std::isfinite(static_cast<double>(neural_weight)) || lexical_weight < 0.0f ||
        neural_weight < 0.0f || (lexical_weight + neural_weight) <= 0.0f) {
        return Status::failure(ErrorCode::invalid_argument, "invalid fusion weights");
    }
    if (rrf_k == 0) return Status::failure(ErrorCode::invalid_argument, "rrf_k must be >= 1");

    if (request.top_k == 0) return Status::success();

    uint64_t candidate_k = request.candidate_k;
    if (candidate_k == 0) {
        candidate_k = static_cast<uint64_t>(request.top_k) * 8ULL;
        if (candidate_k < 64ULL) candidate_k = 64ULL;
    }
    if (candidate_k < request.top_k) candidate_k = request.top_k;
    if (candidate_k > 10000000ULL) candidate_k = 10000000ULL;
    out.stats.candidate_k = static_cast<uint32_t>(candidate_k);

    uint32_t query_token_count = 0;
    const TermFreqMap query_terms = index_.analyzer().term_freqs(request.query, &query_token_count);
    out.stats.query_tokens = query_token_count;
    if (query_terms.empty()) return Status::success();

    const bool use_lexical = request.mode == RetrievalMode::lexical ||
                             request.mode == RetrievalMode::hybrid;
    const bool use_neural = request.mode == RetrievalMode::neural ||
                            request.mode == RetrievalMode::hybrid;
    out.stats.used_lexical = use_lexical;
    out.stats.used_neural = use_neural;

    const auto& docs = index_.documents();
    const auto& chunks = index_.chunks();
    const auto& postings = index_.postings();

    auto chunk_doc = [&](uint32_t chunk_id) -> const DocumentRecord* {
        if (chunk_id >= chunks.size()) return nullptr;
        const ChunkRecord& chunk = chunks[chunk_id];
        if (!chunk.alive || chunk.doc_id >= docs.size()) return nullptr;
        const DocumentRecord& doc = docs[chunk.doc_id];
        if (!doc.alive) return nullptr;
        return &doc;
    };

    // ---- Lexical BM25 over chunks ----------------------------------------
    std::map<uint32_t, double> lex_scores;
    if (use_lexical) {
        const double n_docs = static_cast<double>(index_.live_chunk_count());
        const double avgdl = index_.live_chunk_count() == 0
                                 ? 0.0
                                 : static_cast<double>(index_.live_token_count()) /
                                       static_cast<double>(index_.live_chunk_count());
        if (n_docs > 0.0 && avgdl > 0.0) {
            for (const auto& qitem : query_terms) {
                const auto found = postings.find(qitem.first);
                if (found == postings.end()) continue;
                const double df = static_cast<double>(found->second.size());
                if (df <= 0.0) continue;
                const double idf = std::log(1.0 + (n_docs - df + 0.5) / (df + 0.5));
                const double qtf = static_cast<double>(qitem.second);
                for (const ChunkPosting& posting : found->second) {
                    ++out.stats.postings_scanned;
                    const ChunkRecord* chunk =
                        posting.chunk_id < chunks.size() ? &chunks[posting.chunk_id] : nullptr;
                    if (chunk == nullptr || !chunk->alive) continue;
                    const DocumentRecord* doc = chunk_doc(posting.chunk_id);
                    if (doc == nullptr) continue;
                    if (!document_matches_filter(*doc, request.filter)) continue;
                    const double tf = static_cast<double>(posting.tf);
                    const double dl = static_cast<double>(chunk->token_count);
                    const double norm = static_cast<double>(config.k1) *
                                        (1.0 - static_cast<double>(config.b) +
                                         static_cast<double>(config.b) * dl / avgdl);
                    const double term_score =
                        idf * (tf * (static_cast<double>(config.k1) + 1.0)) / (tf + norm);
                    lex_scores[posting.chunk_id] += qtf * term_score;
                }
            }
        }
    }

    std::vector<std::pair<uint32_t, double>> lex_rank;
    if (use_lexical) {
        for (const auto& item : lex_scores) {
            if (item.second > 0.0) lex_rank.emplace_back(item.first, item.second);
        }
        std::sort(lex_rank.begin(), lex_rank.end(),
                  [](const std::pair<uint32_t, double>& a,
                     const std::pair<uint32_t, double>& b) {
                      if (a.second != b.second) return a.second > b.second;
                      return a.first < b.first;
                  });
        out.stats.lexical_candidates = lex_rank.size();
        if (lex_rank.size() > candidate_k) lex_rank.resize(static_cast<size_t>(candidate_k));
    }

    // ---- Neural embedding retrieval --------------------------------------
    std::vector<float> query_vec;
    std::vector<std::pair<uint32_t, double>> neural_rank;
    std::map<uint32_t, double> cosine_scores;
    if (use_neural) {
        index_.encoder().encode(request.query, query_vec);
        auto filter_fn = [&](uint32_t chunk_id) {
            const DocumentRecord* doc = chunk_doc(chunk_id);
            return doc != nullptr && document_matches_filter(*doc, request.filter);
        };
        const std::vector<std::pair<uint32_t, float>> nres =
            index_.embedding_store().search(query_vec, static_cast<size_t>(candidate_k),
                                            filter_fn);
        neural_rank.reserve(nres.size());
        for (const auto& item : nres) {
            neural_rank.emplace_back(item.first, static_cast<double>(item.second));
            cosine_scores[item.first] = static_cast<double>(item.second);
        }
        out.stats.neural_candidates = neural_rank.size();
    }

    // ---- Candidate union and score fusion --------------------------------
    std::set<uint32_t> candidate_set;
    for (const auto& item : lex_rank) candidate_set.insert(item.first);
    for (const auto& item : neural_rank) candidate_set.insert(item.first);

    std::map<uint32_t, uint32_t> lex_positions;
    for (size_t i = 0; i < lex_rank.size(); ++i) {
        lex_positions[lex_rank[i].first] = static_cast<uint32_t>(i + 1);
    }
    std::map<uint32_t, uint32_t> neural_positions;
    for (size_t i = 0; i < neural_rank.size(); ++i) {
        neural_positions[neural_rank[i].first] = static_cast<uint32_t>(i + 1);
    }

    double max_lex = 0.0;
    if (!lex_rank.empty()) max_lex = lex_rank.front().second;

    std::vector<RankedCandidate> ranked;
    ranked.reserve(candidate_set.size());
    for (uint32_t chunk_id : candidate_set) {
        const ChunkRecord* chunk = chunk_id < chunks.size() ? &chunks[chunk_id] : nullptr;
        if (chunk == nullptr || !chunk->alive) continue;
        const DocumentRecord* doc = chunk_doc(chunk_id);
        if (doc == nullptr || !document_matches_filter(*doc, request.filter)) continue;

        const auto lit = lex_scores.find(chunk_id);
        const double lex = (use_lexical && lit != lex_scores.end()) ? lit->second : 0.0;
        double cos = 0.0;
        if (use_neural) {
            const auto cit = cosine_scores.find(chunk_id);
            if (cit != cosine_scores.end()) {
                cos = cit->second;
            } else {
                const std::vector<float>* vec = index_.embedding_store().get(chunk_id);
                if (vec != nullptr) cos = cosine_similarity(query_vec, *vec);
            }
            cosine_scores[chunk_id] = cos;
        }

        double score = 0.0;
        if (request.mode == RetrievalMode::lexical) {
            score = lex;
        } else if (request.mode == RetrievalMode::neural) {
            score = cos;
        } else if (fusion_mode == FusionMode::weighted) {
            const double norm_lex = max_lex > 0.0 ? std::max(0.0, lex) / max_lex : 0.0;
            const double norm_neural = std::max(0.0, std::min(1.0, cos));
            score = static_cast<double>(lexical_weight) * norm_lex +
                    static_cast<double>(neural_weight) * norm_neural;
        } else {
            const auto lp = lex_positions.find(chunk_id);
            const auto np = neural_positions.find(chunk_id);
            if (lp != lex_positions.end()) {
                score += static_cast<double>(lexical_weight) /
                         static_cast<double>(rrf_k + lp->second);
            }
            if (np != neural_positions.end()) {
                score += static_cast<double>(neural_weight) /
                         static_cast<double>(rrf_k + np->second);
            }
        }
        if (score <= 0.0) continue;

        RankedCandidate candidate;
        candidate.chunk_id = chunk_id;
        candidate.doc_id = chunk->doc_id;
        candidate.ordinal = chunk->ordinal;
        candidate.score = score;
        candidate.lexical_score = lex;
        candidate.neural_score = cos;
        ranked.push_back(candidate);
    }
    out.stats.chunks_scored = ranked.size();
    out.stats.candidates = candidate_set.size();

    const ByteLess byte_less;
    std::sort(ranked.begin(), ranked.end(),
              [&](const RankedCandidate& a, const RankedCandidate& b) {
                  if (a.score != b.score) return a.score > b.score;
                  const DocumentRecord& da = docs[a.doc_id];
                  const DocumentRecord& db = docs[b.doc_id];
                  if (byte_less(da.external_id, db.external_id)) return true;
                  if (byte_less(db.external_id, da.external_id)) return false;
                  if (a.ordinal != b.ordinal) return a.ordinal < b.ordinal;
                  return a.chunk_id < b.chunk_id;
              });

    std::map<uint32_t, uint32_t> per_doc_count;
    for (const RankedCandidate& candidate : ranked) {
        if (out.hits.size() >= request.top_k) break;
        if (request.max_chunks_per_doc > 0) {
            uint32_t& count = per_doc_count[candidate.doc_id];
            if (count >= request.max_chunks_per_doc) continue;
            ++count;
        }
        const ChunkRecord& chunk = chunks[candidate.chunk_id];
        const DocumentRecord& doc = docs[chunk.doc_id];
        RetrievalHit hit;
        hit.rank = static_cast<uint32_t>(out.hits.size() + 1);
        hit.doc_id = chunk.doc_id;
        hit.chunk_id = candidate.chunk_id;
        hit.score = candidate.score;
        hit.lexical_score = candidate.lexical_score;
        hit.neural_score = candidate.neural_score;
        hit.token_count = chunk.token_count;
        if (request.include_text) index_.chunk_text(candidate.chunk_id, hit.text);

        hit.citation.doc_id = doc.doc_id;
        hit.citation.chunk_id = chunk.chunk_id;
        hit.citation.ordinal = chunk.ordinal;
        hit.citation.char_start = chunk.char_start;
        hit.citation.char_end = chunk.char_end;
        hit.citation.doc_flags = doc.flags;
        hit.citation.chunk_crc32c = chunk.content_crc32c;
        hit.citation.external_hash = doc.external_hash;
        hit.citation.content_hash = doc.content_hash;
        hit.citation.external_id = doc.external_id;
        hit.citation.path = doc.path;
        hit.citation.kind = doc.kind;
        hit.citation.title = doc.title;
        out.hits.push_back(std::move(hit));
    }

    out.stats.hits = out.hits.size();
    return Status::success();
}

}  // namespace qwan::ingest
