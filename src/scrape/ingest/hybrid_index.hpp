// Hybrid lexical + neural retrieval index with incremental mutation,
// compaction, versioning, and budget accounting.
#pragma once

#include <cstddef>
#include <cstdint>
#include <map>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

#include "chunker.hpp"
#include "common.hpp"
#include "embedding.hpp"

namespace qwan::ingest {

enum class FusionMode : uint32_t {
    weighted = 0,
    reciprocal_rank = 1,
};

struct HybridConfig {
    uint32_t format_version = kFormatVersion;
    uint32_t embedding_dimension = 128;
    EncoderKind encoder_kind = EncoderKind::hashing;
    uint64_t encoder_seed = 0x9E3779B97F4A7C15ULL;

    float k1 = 1.2f;
    float b = 0.75f;
    float lexical_weight = 0.5f;
    float neural_weight = 0.5f;
    FusionMode fusion_mode = FusionMode::weighted;
    uint32_t rrf_k = 60;

    uint32_t chunk_max_chars = 800;
    uint32_t chunk_overlap_chars = 100;
    uint32_t posting_block_size = 64;
    AnalyzerConfig analyzer;

    uint64_t max_documents = 1000000;
    uint64_t max_chunks = 4000000;
    uint64_t max_tokens = 500000000;
    uint64_t max_index_bytes = 512ULL * 1024ULL * 1024ULL;
};

Status validate_hybrid_config(const HybridConfig& config);

struct DocumentInput {
    std::string external_id;
    std::string path;
    std::string kind;
    std::string title;
    std::string content;
    std::string metadata;  // opaque caller bytes, stored verbatim
    uint32_t flags = kDocFlagIsCorpus;
};

struct DocumentRecord {
    uint32_t doc_id = 0;
    std::string external_id;
    std::string path;
    std::string kind;
    std::string title;
    std::string content;
    std::string metadata;
    uint64_t external_hash = 0;
    uint64_t content_hash = 0;
    uint32_t flags = 0;
    uint32_t token_count = 0;  // sum of live chunk token counts
    bool alive = false;
    std::vector<uint32_t> chunk_ids;
};

struct ChunkRecord {
    uint32_t chunk_id = 0;
    uint32_t doc_id = 0;
    uint32_t ordinal = 0;
    uint32_t char_start = 0;
    uint32_t char_end = 0;
    uint32_t token_count = 0;
    uint32_t flags = 0;
    uint32_t content_crc32c = 0;
    bool alive = false;
};

struct ChunkPosting {
    uint32_t chunk_id = 0;
    uint32_t tf = 0;
};

struct BudgetUsage {
    uint64_t documents = 0;
    uint64_t chunks = 0;
    uint64_t tokens = 0;
    uint64_t terms = 0;
    uint64_t postings = 0;
    uint64_t embedding_vectors = 0;
    uint64_t embedding_floats = 0;
    uint64_t content_bytes = 0;
    uint64_t index_bytes = 0;
};

struct IndexStats {
    uint32_t format_version = kFormatVersion;
    uint64_t generation = 0;
    uint64_t state_hash = 0;

    uint64_t live_documents = 0;
    uint64_t live_chunks = 0;
    uint64_t live_tokens = 0;
    uint64_t tombstone_documents = 0;
    uint64_t tombstone_chunks = 0;

    uint64_t terms = 0;
    uint64_t postings = 0;
    double avg_chunk_tokens = 0.0;

    uint32_t embedding_dimension = 0;
    uint64_t embedding_vectors = 0;
    uint64_t embedding_bytes = 0;
    uint64_t content_bytes = 0;

    BudgetUsage budget;
    HybridConfig config;
};

struct CompactionStats {
    uint64_t docs_before = 0;
    uint64_t docs_after = 0;
    uint64_t chunks_before = 0;
    uint64_t chunks_after = 0;
    uint64_t docs_removed = 0;
    uint64_t chunks_removed = 0;
    uint64_t generation_after = 0;
    bool changed = false;
};

class QbinCodec;

class HybridIndex {
   public:
    HybridIndex();
    explicit HybridIndex(const HybridConfig& config);

    HybridIndex(const HybridIndex&) = delete;
    HybridIndex& operator=(const HybridIndex&) = delete;
    HybridIndex(HybridIndex&&) noexcept = default;
    HybridIndex& operator=(HybridIndex&&) noexcept = default;

    // Validates and applies configuration. Changing the embedding encoder
    // re-encodes all live chunks deterministically.
    Status configure(const HybridConfig& config);
    Status validate() const;

    const HybridConfig& config() const noexcept { return config_; }
    const EmbeddingEncoder& encoder() const noexcept { return *encoder_; }
    const EmbeddingStore& embedding_store() const noexcept { return embeddings_; }
    const Analyzer& analyzer() const noexcept { return analyzer_; }

    uint64_t generation() const noexcept { return generation_; }
    uint64_t state_hash() const;

    // Mutations. All return Status; failed calls leave the index unchanged.
    Status add_document(const DocumentInput& input, uint32_t* out_doc_id = nullptr);
    Status update_document(const std::string& external_id, const DocumentInput& input);
    Status upsert_document(const DocumentInput& input, bool* inserted = nullptr,
                           uint32_t* out_doc_id = nullptr);
    Status remove_document(const std::string& external_id, bool* removed = nullptr);
    Status compact(CompactionStats* out_stats = nullptr);

    // Lookups.
    bool has_document(const std::string& external_id) const;
    const DocumentRecord* find_document(const std::string& external_id) const;
    const DocumentRecord* find_document_by_id(uint32_t doc_id) const;
    const ChunkRecord* find_chunk(uint32_t chunk_id) const;
    bool chunk_text(uint32_t chunk_id, std::string& out) const;

    // Read-only state accessors for retrieval / codec / introspection.
    const std::vector<DocumentRecord>& documents() const noexcept { return docs_; }
    const std::vector<ChunkRecord>& chunks() const noexcept { return chunks_; }
    const std::map<std::string, std::vector<ChunkPosting>, ByteLess>& postings() const noexcept {
        return postings_;
    }
    uint64_t live_document_count() const noexcept { return live_documents_; }
    uint64_t live_chunk_count() const noexcept { return live_chunks_; }
    uint64_t live_token_count() const noexcept { return live_tokens_; }
    size_t chunk_slot_count() const noexcept { return chunks_.size(); }
    size_t document_slot_count() const noexcept { return docs_.size(); }

    BudgetUsage budget_usage() const;
    IndexStats stats() const;

    // Restores canonical state (used by QbinCodec snapshot load).
    Status restore_state(const HybridConfig& config,
                         std::vector<DocumentRecord> docs,
                         std::vector<ChunkRecord> chunks,
                         std::map<uint32_t, std::vector<float>> embeddings,
                         uint64_t generation);

   private:
    friend class QbinCodec;

    Status prepare_chunks(const DocumentInput& input, uint32_t doc_id,
                          std::vector<ChunkRecord>& out_chunks,
                          std::vector<std::vector<float>>& out_embeddings,
                          std::vector<TermFreqMap>& out_freqs,
                          uint32_t& out_doc_tokens) const;
    void remove_chunk_postings(uint32_t chunk_id, const std::string& text);
    void remove_document_chunks(uint32_t doc_id);
    uint64_t estimate_index_bytes(uint64_t live_docs, uint64_t live_chunks,
                                  uint64_t live_tokens, uint64_t term_count,
                                  uint64_t posting_count, uint64_t content_bytes,
                                  uint64_t embedding_bytes) const;
    uint64_t compute_index_bytes_from_state() const;
    void rebuild_encoder();

    HybridConfig config_;
    std::unique_ptr<EmbeddingEncoder> encoder_;
    EmbeddingStore embeddings_;
    Analyzer analyzer_;

    std::vector<DocumentRecord> docs_;
    std::vector<ChunkRecord> chunks_;
    std::map<std::string, std::vector<ChunkPosting>, ByteLess> postings_;
    std::unordered_map<std::string, uint32_t> id_to_doc_;

    uint64_t generation_ = 0;
    uint64_t live_documents_ = 0;
    uint64_t live_chunks_ = 0;
    uint64_t live_tokens_ = 0;
};

}  // namespace qwan::ingest
