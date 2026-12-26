// Lexical + neural hybrid retrieval API with deterministic scoring, filtering,
// top-k selection, citation metadata, and retrieval statistics.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "common.hpp"
#include "hybrid_index.hpp"

namespace qwan::ingest {

enum class RetrievalMode : uint32_t {
    lexical = 0,
    neural = 1,
    hybrid = 2,
};

struct MetadataFilter {
    std::vector<std::string> kinds;       // empty => any kind
    std::string path_prefix;
    std::string external_id_prefix;
    std::string title_contains;
    uint32_t required_flags = 0;
    uint32_t forbidden_flags = 0;
    std::string metadata_key;             // if non-empty, require key=value
    std::string metadata_value;
};

struct RetrievalRequest {
    std::string query;
    uint32_t top_k = 10;
    RetrievalMode mode = RetrievalMode::hybrid;

    // 0 selects a deterministic default of max(top_k * 8, 64).
    uint32_t candidate_k = 0;

    MetadataFilter filter;
    bool include_text = true;
    uint32_t max_chunks_per_doc = 0;  // 0 => unlimited

    // Optional per-query fusion override. When false, index config is used.
    bool override_fusion = false;
    FusionMode fusion_mode = FusionMode::weighted;
    float lexical_weight = 0.5f;
    float neural_weight = 0.5f;
    uint32_t rrf_k = 60;
};

struct CitationMetadata {
    uint32_t doc_id = 0;
    uint32_t chunk_id = 0;
    uint32_t ordinal = 0;
    uint32_t char_start = 0;
    uint32_t char_end = 0;
    uint32_t doc_flags = 0;
    uint32_t chunk_crc32c = 0;
    uint64_t external_hash = 0;
    uint64_t content_hash = 0;
    std::string external_id;
    std::string path;
    std::string kind;
    std::string title;
};

struct RetrievalHit {
    uint32_t rank = 0;
    uint32_t doc_id = 0;
    uint32_t chunk_id = 0;
    double score = 0.0;
    double lexical_score = 0.0;
    double neural_score = 0.0;
    uint32_t token_count = 0;
    std::string text;
    CitationMetadata citation;
};

struct RetrievalStats {
    uint64_t generation = 0;
    uint32_t query_tokens = 0;
    uint64_t postings_scanned = 0;
    uint64_t chunks_scored = 0;
    uint64_t candidates = 0;
    uint64_t lexical_candidates = 0;
    uint64_t neural_candidates = 0;
    uint64_t hits = 0;
    uint32_t embedding_dimension = 0;
    bool used_lexical = false;
    bool used_neural = false;
    uint32_t candidate_k = 0;
};

struct RetrievalResponse {
    std::vector<RetrievalHit> hits;
    RetrievalStats stats;
};

bool document_matches_filter(const DocumentRecord& doc, const MetadataFilter& filter);

class Retriever {
   public:
    explicit Retriever(const HybridIndex& index) : index_(index) {}

    Status retrieve(const RetrievalRequest& request, RetrievalResponse& out) const;

   private:
    const HybridIndex& index_;
};

}  // namespace qwan::ingest
