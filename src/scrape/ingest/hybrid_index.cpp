#include "hybrid_index.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <utility>

namespace qwan::ingest {

namespace {

uint32_t effective_dimension(const HybridConfig& config) noexcept {
    return config.embedding_dimension == 0 ? 1 : config.embedding_dimension;
}

bool finite_float(float v) noexcept {
    return std::isfinite(static_cast<double>(v));
}

bool analyzer_equal(const AnalyzerConfig& a, const AnalyzerConfig& b) noexcept {
    return a.lowercase == b.lowercase && a.ascii_fold == b.ascii_fold &&
           a.drop_stopwords == b.drop_stopwords && a.include_bigrams == b.include_bigrams &&
           a.min_token_len == b.min_token_len;
}

bool encoder_equal(const HybridConfig& a, const HybridConfig& b) noexcept {
    return a.embedding_dimension == b.embedding_dimension &&
           a.encoder_kind == b.encoder_kind && a.encoder_seed == b.encoder_seed &&
           analyzer_equal(a.analyzer, b.analyzer);
}

bool config_equal(const HybridConfig& a, const HybridConfig& b) noexcept {
    return a.format_version == b.format_version && encoder_equal(a, b) &&
           a.k1 == b.k1 && a.b == b.b && a.lexical_weight == b.lexical_weight &&
           a.neural_weight == b.neural_weight && a.fusion_mode == b.fusion_mode &&
           a.rrf_k == b.rrf_k && a.chunk_max_chars == b.chunk_max_chars &&
           a.chunk_overlap_chars == b.chunk_overlap_chars &&
           a.posting_block_size == b.posting_block_size &&
           a.max_documents == b.max_documents && a.max_chunks == b.max_chunks &&
           a.max_tokens == b.max_tokens && a.max_index_bytes == b.max_index_bytes;
}

std::string chunk_text_from_doc(const DocumentRecord& doc, const ChunkRecord& chunk) {
    if (chunk.char_start > chunk.char_end || chunk.char_end > doc.content.size()) return std::string();
    return doc.content.substr(chunk.char_start, chunk.char_end - chunk.char_start);
}

void hash_bytes(uint64_t& h, const void* data, size_t size) {
    h = fnv1a64(data, size, h);
}

void hash_u64(uint64_t& h, uint64_t v) {
    uint8_t bytes[8];
    for (int i = 0; i < 8; ++i) bytes[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    hash_bytes(h, bytes, sizeof(bytes));
}

void hash_u32(uint64_t& h, uint32_t v) { hash_u64(h, v); }

void hash_string(uint64_t& h, const std::string& s) {
    hash_u64(h, static_cast<uint64_t>(s.size()));
    hash_bytes(h, s.data(), s.size());
}

void hash_f32(uint64_t& h, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    hash_u32(h, bits);
}

}  // namespace

Status validate_hybrid_config(const HybridConfig& config) {
    if (config.format_version != kFormatVersion) {
        return Status::failure(ErrorCode::unsupported_version,
                               "unsupported hybrid index format version");
    }
    if (config.embedding_dimension == 0 || config.embedding_dimension > 4096) {
        return Status::failure(ErrorCode::invalid_argument,
                               "embedding_dimension must be in [1, 4096]");
    }
    if (config.encoder_kind != EncoderKind::hashing &&
        config.encoder_kind != EncoderKind::projection) {
        return Status::failure(ErrorCode::invalid_argument, "unknown encoder kind");
    }
    if (!finite_float(config.k1) || config.k1 <= 0.0f) {
        return Status::failure(ErrorCode::invalid_argument, "BM25 k1 must be finite and > 0");
    }
    if (!finite_float(config.b) || config.b < 0.0f || config.b > 1.0f) {
        return Status::failure(ErrorCode::invalid_argument, "BM25 b must be in [0, 1]");
    }
    if (!finite_float(config.lexical_weight) || !finite_float(config.neural_weight) ||
        config.lexical_weight < 0.0f || config.neural_weight < 0.0f ||
        (config.lexical_weight + config.neural_weight) <= 0.0f) {
        return Status::failure(ErrorCode::invalid_argument,
                               "lexical/neural weights must be finite, non-negative, not both zero");
    }
    if (config.fusion_mode != FusionMode::weighted &&
        config.fusion_mode != FusionMode::reciprocal_rank) {
        return Status::failure(ErrorCode::invalid_argument, "unknown fusion mode");
    }
    if (config.rrf_k == 0) {
        return Status::failure(ErrorCode::invalid_argument, "rrf_k must be >= 1");
    }
    if (config.chunk_max_chars == 0 || config.chunk_max_chars > 16u * 1024u * 1024u) {
        return Status::failure(ErrorCode::invalid_argument,
                               "chunk_max_chars must be in [1, 16777216]");
    }
    if (config.chunk_overlap_chars >= config.chunk_max_chars) {
        return Status::failure(ErrorCode::invalid_argument,
                               "chunk_overlap_chars must be smaller than chunk_max_chars");
    }
    if (config.posting_block_size == 0 || config.posting_block_size > 64) {
        return Status::failure(ErrorCode::invalid_argument,
                               "posting_block_size must be in [1, 64]");
    }
    if (config.analyzer.min_token_len == 0) {
        return Status::failure(ErrorCode::invalid_argument, "min_token_len must be >= 1");
    }
    if (config.max_documents == 0 || config.max_chunks == 0 || config.max_tokens == 0 ||
        config.max_index_bytes == 0) {
        return Status::failure(ErrorCode::invalid_argument, "budget limits must be > 0");
    }
    return Status::success();
}

HybridIndex::HybridIndex() : HybridIndex(HybridConfig{}) {}

HybridIndex::HybridIndex(const HybridConfig& config)
    : config_(config),
      encoder_(make_embedding_encoder(config.encoder_kind, effective_dimension(config),
                                      config.encoder_seed, config.analyzer)),
      embeddings_(effective_dimension(config)),
      analyzer_(config.analyzer) {}

Status HybridIndex::validate() const {
    return validate_hybrid_config(config_);
}

Status HybridIndex::configure(const HybridConfig& config) {
    Status status = validate_hybrid_config(config);
    if (!status.ok()) return status;
    if (config_equal(config_, config)) return Status::success();

    const bool need_encoder = !encoder_equal(config_, config);
    const bool need_analyzer = !analyzer_equal(config_.analyzer, config.analyzer);

    std::unique_ptr<EmbeddingEncoder> new_encoder;
    Analyzer new_analyzer(config.analyzer);
    EmbeddingStore new_store(config.embedding_dimension);

    if (need_encoder) {
        new_encoder = make_embedding_encoder(config.encoder_kind, config.embedding_dimension,
                                             config.encoder_seed, config.analyzer);
        for (const ChunkRecord& chunk : chunks_) {
            if (!chunk.alive) continue;
            if (chunk.doc_id >= docs_.size() || !docs_[chunk.doc_id].alive) continue;
            const std::string text = chunk_text_from_doc(docs_[chunk.doc_id], chunk);
            std::vector<float> vec;
            new_encoder->encode(text, vec);
            Status put = new_store.put(chunk.chunk_id, std::move(vec));
            if (!put.ok()) return put;
        }
    }

    if (need_analyzer) {
        // Rebuild lexical postings and token counts with the new analyzer.
        std::map<std::string, std::vector<ChunkPosting>, ByteLess> new_postings;
        uint64_t new_live_tokens = 0;
        for (DocumentRecord& doc : docs_) {
            if (!doc.alive) continue;
            uint64_t doc_tokens = 0;
            for (const uint32_t cid : doc.chunk_ids) {
                if (cid >= chunks_.size()) continue;
                ChunkRecord& chunk = chunks_[cid];
                if (!chunk.alive) continue;
                const std::string text = chunk_text_from_doc(doc, chunk);
                uint32_t tok_count = 0;
                const TermFreqMap freqs = new_analyzer.term_freqs(text, &tok_count);
                chunk.token_count = tok_count;
                doc_tokens += tok_count;
                new_live_tokens += tok_count;
                for (const auto& item : freqs) {
                    std::vector<ChunkPosting>& list = new_postings[item.first];
                    ChunkPosting posting;
                    posting.chunk_id = cid;
                    posting.tf = item.second;
                    list.push_back(posting);
                }
            }
            doc.token_count = static_cast<uint32_t>(
                std::min<uint64_t>(doc_tokens, std::numeric_limits<uint32_t>::max()));
        }
        postings_.swap(new_postings);
        live_tokens_ = new_live_tokens;
    }

    config_ = config;
    analyzer_ = new_analyzer;
    if (need_encoder) {
        encoder_ = std::move(new_encoder);
        embeddings_ = std::move(new_store);
    }
    ++generation_;
    return Status::success();
}

void HybridIndex::remove_chunk_postings(uint32_t chunk_id, const std::string& text) {
    const TermFreqMap freqs = analyzer_.term_freqs(text, nullptr);
    for (const auto& item : freqs) {
        const auto it = postings_.find(item.first);
        if (it == postings_.end()) continue;
        std::vector<ChunkPosting>& list = it->second;
        list.erase(std::remove_if(list.begin(), list.end(),
                                  [chunk_id](const ChunkPosting& p) {
                                      return p.chunk_id == chunk_id;
                                  }),
                   list.end());
        if (list.empty()) postings_.erase(it);
    }
}

void HybridIndex::remove_document_chunks(uint32_t doc_id) {
    if (doc_id >= docs_.size()) return;
    DocumentRecord& doc = docs_[doc_id];
    for (const uint32_t cid : doc.chunk_ids) {
        if (cid >= chunks_.size()) continue;
        ChunkRecord& chunk = chunks_[cid];
        if (!chunk.alive) continue;
        const std::string text = chunk_text_from_doc(doc, chunk);
        remove_chunk_postings(cid, text);
        embeddings_.erase(cid);
        chunk.alive = false;
        if (live_chunks_ > 0) --live_chunks_;
        if (live_tokens_ >= chunk.token_count) live_tokens_ -= chunk.token_count;
        else live_tokens_ = 0;
    }
    doc.chunk_ids.clear();
    doc.token_count = 0;
}

Status HybridIndex::prepare_chunks(const DocumentInput& input, uint32_t doc_id,
                                   std::vector<ChunkRecord>& out_chunks,
                                   std::vector<std::vector<float>>& out_embeddings,
                                   std::vector<TermFreqMap>& out_freqs,
                                   uint32_t& out_doc_tokens) const {
    out_chunks.clear();
    out_embeddings.clear();
    out_freqs.clear();
    out_doc_tokens = 0;

    if (input.content.size() > static_cast<size_t>(std::numeric_limits<uint32_t>::max())) {
        return Status::failure(ErrorCode::invalid_argument,
                               "document content exceeds 4 GiB chunk offset limit");
    }

    const std::vector<ChunkSpan> spans =
        chunk_text(input.content, config_.chunk_max_chars, config_.chunk_overlap_chars);
    const uint32_t base_slot = static_cast<uint32_t>(chunks_.size());

    uint64_t total_tokens = 0;
    for (size_t i = 0; i < spans.size(); ++i) {
        const ChunkSpan& span = spans[i];
        const std::string text = input.content.substr(span.start, span.end - span.start);
        uint32_t token_count = 0;
        TermFreqMap freqs = analyzer_.term_freqs(text, &token_count);
        std::vector<float> vec;
        encoder_->encode(text, vec);
        if (vec.size() != encoder_->dimension()) {
            return Status::failure(ErrorCode::internal_error,
                                   "embedding encoder returned wrong dimension");
        }

        ChunkRecord chunk;
        chunk.chunk_id = base_slot + static_cast<uint32_t>(i);
        chunk.doc_id = doc_id;
        chunk.ordinal = static_cast<uint32_t>(i);
        chunk.char_start = span.start;
        chunk.char_end = span.end;
        chunk.token_count = token_count;
        chunk.flags = 0;
        chunk.content_crc32c = crc32c(text.data(), text.size());
        chunk.alive = true;

        out_chunks.push_back(chunk);
        out_embeddings.push_back(std::move(vec));
        out_freqs.push_back(std::move(freqs));
        total_tokens += token_count;
    }

    if (total_tokens > std::numeric_limits<uint32_t>::max()) {
        return Status::failure(ErrorCode::invalid_argument,
                               "document token count exceeds u32 limit");
    }
    out_doc_tokens = static_cast<uint32_t>(total_tokens);
    return Status::success();
}

uint64_t HybridIndex::estimate_index_bytes(uint64_t live_docs, uint64_t live_chunks,
                                           uint64_t live_tokens, uint64_t term_count,
                                           uint64_t posting_count, uint64_t content_bytes,
                                           uint64_t embedding_bytes) const {
    // Deterministic accounting estimate; mirrors what a serialized snapshot
    // holds plus small fixed per-record metadata overhead.
    uint64_t total = 0;
    auto add = [&total](uint64_t value) {
        if (value > std::numeric_limits<uint64_t>::max() - total) {
            total = std::numeric_limits<uint64_t>::max();
        } else {
            total += value;
        }
    };
    add(content_bytes);
    add(embedding_bytes);
    if (live_docs > std::numeric_limits<uint64_t>::max() / 192ULL) return std::numeric_limits<uint64_t>::max();
    add(live_docs * 192ULL);
    if (live_chunks > std::numeric_limits<uint64_t>::max() / 112ULL) return std::numeric_limits<uint64_t>::max();
    add(live_chunks * 112ULL);
    if (posting_count > std::numeric_limits<uint64_t>::max() / 24ULL) return std::numeric_limits<uint64_t>::max();
    add(posting_count * 24ULL);
    if (term_count > std::numeric_limits<uint64_t>::max() / 64ULL) return std::numeric_limits<uint64_t>::max();
    add(term_count * 64ULL);
    if (live_tokens > std::numeric_limits<uint64_t>::max() / 4ULL) return std::numeric_limits<uint64_t>::max();
    add(live_tokens * 4ULL);
    return total;
}

uint64_t HybridIndex::compute_index_bytes_from_state() const {
    uint64_t postings_count = 0;
    for (const auto& item : postings_) postings_count += static_cast<uint64_t>(item.second.size());
    uint64_t content_bytes = 0;
    for (const DocumentRecord& doc : docs_) {
        if (!doc.alive) continue;
        content_bytes += static_cast<uint64_t>(doc.content.size() + doc.metadata.size());
    }
    const uint64_t embedding_bytes =
        static_cast<uint64_t>(embeddings_.size()) * embeddings_.dimension() * sizeof(float);
    return estimate_index_bytes(live_documents_, live_chunks_, live_tokens_,
                                static_cast<uint64_t>(postings_.size()), postings_count,
                                content_bytes, embedding_bytes);
}

BudgetUsage HybridIndex::budget_usage() const {
    BudgetUsage usage;
    usage.documents = live_documents_;
    usage.chunks = live_chunks_;
    usage.tokens = live_tokens_;
    usage.terms = static_cast<uint64_t>(postings_.size());
    uint64_t postings_count = 0;
    for (const auto& item : postings_) postings_count += static_cast<uint64_t>(item.second.size());
    usage.postings = postings_count;
    usage.embedding_vectors = static_cast<uint64_t>(embeddings_.size());
    usage.embedding_floats =
        usage.embedding_vectors * static_cast<uint64_t>(embeddings_.dimension());
    for (const DocumentRecord& doc : docs_) {
        if (!doc.alive) continue;
        usage.content_bytes += static_cast<uint64_t>(doc.content.size() + doc.metadata.size());
    }
    usage.index_bytes = compute_index_bytes_from_state();
    return usage;
}

uint64_t HybridIndex::state_hash() const {
    uint64_t h = 14695981039346656037ULL;
    hash_bytes(h, "qwan.hybrid.v1", 14);
    hash_u32(h, config_.format_version);
    hash_u32(h, config_.embedding_dimension);
    hash_u32(h, static_cast<uint32_t>(config_.encoder_kind));
    hash_u64(h, config_.encoder_seed);
    hash_f32(h, config_.k1);
    hash_f32(h, config_.b);
    hash_f32(h, config_.lexical_weight);
    hash_f32(h, config_.neural_weight);
    hash_u32(h, static_cast<uint32_t>(config_.fusion_mode));
    hash_u32(h, config_.rrf_k);
    hash_u32(h, config_.chunk_max_chars);
    hash_u32(h, config_.chunk_overlap_chars);
    hash_u32(h, config_.posting_block_size);
    hash_u32(h, (config_.analyzer.lowercase ? 1u : 0u) |
                    (config_.analyzer.ascii_fold ? 2u : 0u) |
                    (config_.analyzer.drop_stopwords ? 4u : 0u) |
                    (config_.analyzer.include_bigrams ? 8u : 0u));
    hash_u32(h, config_.analyzer.min_token_len);
    hash_u64(h, config_.max_documents);
    hash_u64(h, config_.max_chunks);
    hash_u64(h, config_.max_tokens);
    hash_u64(h, config_.max_index_bytes);

    std::vector<uint32_t> doc_ids;
    for (uint32_t i = 0; i < docs_.size(); ++i) {
        if (docs_[i].alive) doc_ids.push_back(i);
    }
    std::sort(doc_ids.begin(), doc_ids.end(), [this](uint32_t a, uint32_t b) {
        const ByteLess less;
        if (less(docs_[a].external_id, docs_[b].external_id)) return true;
        if (less(docs_[b].external_id, docs_[a].external_id)) return false;
        return a < b;
    });

    for (uint32_t doc_id : doc_ids) {
        const DocumentRecord& doc = docs_[doc_id];
        hash_string(h, doc.external_id);
        hash_string(h, doc.path);
        hash_string(h, doc.kind);
        hash_string(h, doc.title);
        hash_string(h, doc.content);
        hash_string(h, doc.metadata);
        hash_u32(h, doc.flags);
        hash_u64(h, doc.content_hash);
        std::vector<uint32_t> cids;
        for (uint32_t cid : doc.chunk_ids) {
            if (cid < chunks_.size() && chunks_[cid].alive) cids.push_back(cid);
        }
        std::sort(cids.begin(), cids.end(), [this](uint32_t a, uint32_t b) {
            if (chunks_[a].ordinal != chunks_[b].ordinal) return chunks_[a].ordinal < chunks_[b].ordinal;
            return a < b;
        });
        hash_u32(h, static_cast<uint32_t>(cids.size()));
        for (uint32_t cid : cids) {
            const ChunkRecord& chunk = chunks_[cid];
            hash_u32(h, chunk.ordinal);
            hash_u32(h, chunk.char_start);
            hash_u32(h, chunk.char_end);
            hash_u32(h, chunk.token_count);
            hash_u32(h, chunk.flags);
            const std::vector<float>* vec = embeddings_.get(cid);
            if (vec == nullptr) {
                hash_u32(h, 0);
            } else {
                hash_u32(h, static_cast<uint32_t>(vec->size()));
                for (float v : *vec) hash_f32(h, v);
            }
        }
    }
    return h;
}

Status HybridIndex::add_document(const DocumentInput& input, uint32_t* out_doc_id) {
    Status valid = validate();
    if (!valid.ok()) return valid;
    if (input.external_id.empty()) {
        return Status::failure(ErrorCode::invalid_argument, "document external_id must be non-empty");
    }
    if ((input.flags & ~kDocFlagKnownMask) != 0) {
        return Status::failure(ErrorCode::invalid_argument, "document flags contain unknown bits");
    }
    if (id_to_doc_.find(input.external_id) != id_to_doc_.end()) {
        return Status::failure(ErrorCode::duplicate, "document external_id already exists");
    }

    const uint32_t doc_id = static_cast<uint32_t>(docs_.size());
    std::vector<ChunkRecord> new_chunks;
    std::vector<std::vector<float>> new_embeddings;
    std::vector<TermFreqMap> new_freqs;
    uint32_t doc_tokens = 0;
    Status prep = prepare_chunks(input, doc_id, new_chunks, new_embeddings, new_freqs, doc_tokens);
    if (!prep.ok()) return prep;

    const BudgetUsage cur = budget_usage();
    uint64_t new_postings = cur.postings;
    for (const TermFreqMap& freqs : new_freqs) new_postings += static_cast<uint64_t>(freqs.size());
    uint64_t new_terms = static_cast<uint64_t>(postings_.size());
    std::map<std::string, bool, ByteLess> seen_new;
    for (const TermFreqMap& freqs : new_freqs) {
        for (const auto& item : freqs) {
            if (postings_.find(item.first) == postings_.end()) seen_new[item.first] = true;
        }
    }
    new_terms += static_cast<uint64_t>(seen_new.size());

    const uint64_t new_docs = cur.documents + 1;
    const uint64_t new_chunks_total = cur.chunks + new_chunks.size();
    const uint64_t new_tokens_total = cur.tokens + doc_tokens;
    const uint64_t new_content_bytes =
        cur.content_bytes + input.content.size() + input.metadata.size();
    const uint64_t new_embedding_bytes =
        (cur.embedding_vectors + new_chunks.size()) *
        static_cast<uint64_t>(config_.embedding_dimension) * sizeof(float);
    const uint64_t new_index_bytes =
        estimate_index_bytes(new_docs, new_chunks_total, new_tokens_total, new_terms,
                             new_postings, new_content_bytes, new_embedding_bytes);

    if (new_docs > config_.max_documents || new_chunks_total > config_.max_chunks ||
        new_tokens_total > config_.max_tokens || new_index_bytes > config_.max_index_bytes) {
        return Status::failure(ErrorCode::budget_exceeded,
                               "adding document exceeds configured index budget");
    }

    // Reserve global chunk ids sequentially (chunks_ may retain dead slots).
    const uint32_t base_slot = static_cast<uint32_t>(chunks_.size());
    for (size_t i = 0; i < new_chunks.size(); ++i) {
        new_chunks[i].chunk_id = base_slot + static_cast<uint32_t>(i);
    }
    for (size_t i = 0; i < new_chunks.size(); ++i) {
        Status put = embeddings_.put(new_chunks[i].chunk_id, std::move(new_embeddings[i]));
        if (!put.ok()) {
            for (size_t j = 0; j < i; ++j) embeddings_.erase(new_chunks[j].chunk_id);
            return put;
        }
    }

    DocumentRecord doc;
    doc.doc_id = doc_id;
    doc.external_id = input.external_id;
    doc.path = input.path;
    doc.kind = input.kind;
    doc.title = input.title;
    doc.content = input.content;
    doc.metadata = input.metadata;
    doc.external_hash = fnv1a64(doc.external_id.data(), doc.external_id.size());
    doc.content_hash = fnv1a64(doc.content.data(), doc.content.size());
    doc.flags = input.flags | (new_chunks.empty() ? 0u : kDocFlagHasEmbedding);
    doc.token_count = doc_tokens;
    doc.alive = true;
    for (const ChunkRecord& chunk : new_chunks) doc.chunk_ids.push_back(chunk.chunk_id);

    for (size_t ci = 0; ci < new_chunks.size(); ++ci) {
        for (const auto& item : new_freqs[ci]) {
            ChunkPosting posting;
            posting.chunk_id = new_chunks[ci].chunk_id;
            posting.tf = item.second;
            postings_[item.first].push_back(posting);
        }
    }
    docs_.push_back(std::move(doc));
    docs_.back().doc_id = doc_id;
    for (ChunkRecord& chunk : new_chunks) chunks_.push_back(chunk);
    id_to_doc_[input.external_id] = doc_id;
    ++live_documents_;
    live_chunks_ += new_chunks.size();
    live_tokens_ += doc_tokens;
    ++generation_;

    if (out_doc_id != nullptr) *out_doc_id = doc_id;
    return Status::success();
}

Status HybridIndex::update_document(const std::string& external_id, const DocumentInput& input) {
    Status valid = validate();
    if (!valid.ok()) return valid;
    const auto found = id_to_doc_.find(external_id);
    if (found == id_to_doc_.end()) {
        return Status::failure(ErrorCode::not_found, "document external_id not found");
    }
    if ((input.flags & ~kDocFlagKnownMask) != 0) {
        return Status::failure(ErrorCode::invalid_argument, "document flags contain unknown bits");
    }
    const uint32_t doc_id = found->second;
    const std::string new_external =
        input.external_id.empty() ? external_id : input.external_id;
    if (new_external != external_id && id_to_doc_.find(new_external) != id_to_doc_.end()) {
        return Status::failure(ErrorCode::duplicate,
                               "target external_id already belongs to another document");
    }

    std::vector<ChunkRecord> new_chunks;
    std::vector<std::vector<float>> new_embeddings;
    std::vector<TermFreqMap> new_freqs;
    uint32_t doc_tokens = 0;
    Status prep = prepare_chunks(input, doc_id, new_chunks, new_embeddings, new_freqs, doc_tokens);
    if (!prep.ok()) return prep;

    const DocumentRecord& old_doc = docs_[doc_id];
    uint64_t old_postings = 0;
    std::map<std::string, uint64_t, ByteLess> old_term_postings;
    for (const uint32_t cid : old_doc.chunk_ids) {
        if (cid >= chunks_.size() || !chunks_[cid].alive) continue;
        const std::string text = chunk_text_from_doc(old_doc, chunks_[cid]);
        const TermFreqMap old_freqs = analyzer_.term_freqs(text, nullptr);
        old_postings += static_cast<uint64_t>(old_freqs.size());
        for (const auto& item : old_freqs) ++old_term_postings[item.first];
    }
    const uint64_t old_chunks = old_doc.chunk_ids.size();
    const uint64_t old_tokens = old_doc.token_count;
    const uint64_t old_content =
        static_cast<uint64_t>(old_doc.content.size() + old_doc.metadata.size());

    const BudgetUsage cur = budget_usage();
    uint64_t new_postings = cur.postings;
    uint64_t new_chunk_postings = 0;
    std::map<std::string, bool, ByteLess> new_term_set;
    for (const TermFreqMap& freqs : new_freqs) {
        new_chunk_postings += static_cast<uint64_t>(freqs.size());
        for (const auto& item : freqs) new_term_set[item.first] = true;
    }
    new_postings = cur.postings - old_postings + new_chunk_postings;
    uint64_t new_terms = cur.terms;
    for (const auto& item : old_term_postings) {
        const auto pit = postings_.find(item.first);
        if (pit != postings_.end() &&
            static_cast<uint64_t>(pit->second.size()) == item.second) {
            --new_terms;
        }
    }
    for (const auto& item : new_term_set) {
        const auto pit = postings_.find(item.first);
        bool absent_after_removal = (pit == postings_.end());
        if (!absent_after_removal) {
            const auto oit = old_term_postings.find(item.first);
            if (oit != old_term_postings.end() &&
                static_cast<uint64_t>(pit->second.size()) == oit->second) {
                absent_after_removal = true;
            }
        }
        if (absent_after_removal) ++new_terms;
    }

    const uint64_t new_chunks_total = cur.chunks - old_chunks + new_chunks.size();
    const uint64_t new_tokens_total = cur.tokens - old_tokens + doc_tokens;
    const uint64_t new_content_bytes =
        cur.content_bytes - old_content + input.content.size() + input.metadata.size();
    const uint64_t new_embedding_bytes =
        (cur.embedding_vectors - old_chunks + new_chunks.size()) *
        static_cast<uint64_t>(config_.embedding_dimension) * sizeof(float);
    const uint64_t new_index_bytes =
        estimate_index_bytes(cur.documents, new_chunks_total, new_tokens_total, new_terms,
                             new_postings, new_content_bytes, new_embedding_bytes);

    if (new_chunks_total > config_.max_chunks || new_tokens_total > config_.max_tokens ||
        new_index_bytes > config_.max_index_bytes) {
        return Status::failure(ErrorCode::budget_exceeded,
                               "updating document exceeds configured index budget");
    }

    const uint32_t base_slot = static_cast<uint32_t>(chunks_.size());
    for (size_t i = 0; i < new_chunks.size(); ++i) {
        new_chunks[i].chunk_id = base_slot + static_cast<uint32_t>(i);
    }

    for (size_t i = 0; i < new_chunks.size(); ++i) {
        Status put = embeddings_.put(new_chunks[i].chunk_id, std::move(new_embeddings[i]));
        if (!put.ok()) {
            for (size_t j = 0; j < i; ++j) embeddings_.erase(new_chunks[j].chunk_id);
            return put;
        }
    }

    remove_document_chunks(doc_id);
    if (new_external != external_id) id_to_doc_.erase(external_id);

    DocumentRecord& doc = docs_[doc_id];
    doc.external_id = new_external;
    doc.path = input.path;
    doc.kind = input.kind;
    doc.title = input.title;
    doc.content = input.content;
    doc.metadata = input.metadata;
    doc.external_hash = fnv1a64(doc.external_id.data(), doc.external_id.size());
    doc.content_hash = fnv1a64(doc.content.data(), doc.content.size());
    doc.flags = input.flags | (new_chunks.empty() ? 0u : kDocFlagHasEmbedding);
    doc.token_count = doc_tokens;
    doc.alive = true;
    doc.chunk_ids.clear();
    for (const ChunkRecord& chunk : new_chunks) doc.chunk_ids.push_back(chunk.chunk_id);

    for (size_t ci = 0; ci < new_chunks.size(); ++ci) {
        for (const auto& item : new_freqs[ci]) {
            ChunkPosting posting;
            posting.chunk_id = new_chunks[ci].chunk_id;
            posting.tf = item.second;
            postings_[item.first].push_back(posting);
        }
    }
    for (ChunkRecord& chunk : new_chunks) chunks_.push_back(chunk);
    id_to_doc_[new_external] = doc_id;
    live_chunks_ += new_chunks.size();
    live_tokens_ += doc_tokens;
    ++generation_;
    return Status::success();
}

Status HybridIndex::upsert_document(const DocumentInput& input, bool* inserted,
                                    uint32_t* out_doc_id) {
    if (input.external_id.empty()) {
        return Status::failure(ErrorCode::invalid_argument, "document external_id must be non-empty");
    }
    const auto found = id_to_doc_.find(input.external_id);
    if (found == id_to_doc_.end()) {
        Status status = add_document(input, out_doc_id);
        if (status.ok() && inserted != nullptr) *inserted = true;
        return status;
    }
    Status status = update_document(input.external_id, input);
    if (status.ok() && inserted != nullptr) *inserted = false;
    if (status.ok() && out_doc_id != nullptr) *out_doc_id = found->second;
    return status;
}

Status HybridIndex::remove_document(const std::string& external_id, bool* removed) {
    const auto found = id_to_doc_.find(external_id);
    if (found == id_to_doc_.end()) {
        if (removed != nullptr) *removed = false;
        return Status::success();
    }
    const uint32_t doc_id = found->second;
    remove_document_chunks(doc_id);
    DocumentRecord& doc = docs_[doc_id];
    doc.alive = false;
    doc.token_count = 0;
    doc.chunk_ids.clear();
    doc.content.clear();
    doc.metadata.clear();
    doc.flags = 0;
    id_to_doc_.erase(found);
    if (live_documents_ > 0) --live_documents_;
    ++generation_;
    if (removed != nullptr) *removed = true;
    return Status::success();
}

Status HybridIndex::compact(CompactionStats* out_stats) {
    CompactionStats cs;
    cs.docs_before = docs_.size();
    cs.chunks_before = chunks_.size();

    std::vector<DocumentRecord> new_docs;
    std::vector<int64_t> old_to_new_doc(docs_.size(), -1);
    for (size_t i = 0; i < docs_.size(); ++i) {
        if (!docs_[i].alive) continue;
        old_to_new_doc[i] = static_cast<int64_t>(new_docs.size());
        DocumentRecord copy = docs_[i];
        copy.doc_id = static_cast<uint32_t>(new_docs.size());
        copy.chunk_ids.clear();
        copy.token_count = 0;
        copy.alive = true;
        new_docs.push_back(std::move(copy));
    }

    std::vector<uint32_t> live_old_chunks;
    for (uint32_t cid = 0; cid < chunks_.size(); ++cid) {
        if (chunks_[cid].alive && chunks_[cid].doc_id < old_to_new_doc.size() &&
            old_to_new_doc[chunks_[cid].doc_id] >= 0) {
            live_old_chunks.push_back(cid);
        }
    }
    std::sort(live_old_chunks.begin(), live_old_chunks.end(),
              [this, &old_to_new_doc](uint32_t a, uint32_t b) {
                  const uint32_t da = static_cast<uint32_t>(old_to_new_doc[chunks_[a].doc_id]);
                  const uint32_t db = static_cast<uint32_t>(old_to_new_doc[chunks_[b].doc_id]);
                  if (da != db) return da < db;
                  if (chunks_[a].ordinal != chunks_[b].ordinal)
                      return chunks_[a].ordinal < chunks_[b].ordinal;
                  return a < b;
              });

    std::vector<ChunkRecord> new_chunks;
    std::map<std::string, std::vector<ChunkPosting>, ByteLess> new_postings;
    EmbeddingStore new_store(config_.embedding_dimension);
    uint64_t new_live_tokens = 0;
    for (uint32_t old_cid : live_old_chunks) {
        ChunkRecord chunk = chunks_[old_cid];
        const uint32_t new_doc_id = static_cast<uint32_t>(old_to_new_doc[chunk.doc_id]);
        DocumentRecord& doc = new_docs[new_doc_id];
        const std::string text = chunk_text_from_doc(doc, chunk);
        uint32_t tok_count = 0;
        const TermFreqMap freqs = analyzer_.term_freqs(text, &tok_count);
        chunk.chunk_id = static_cast<uint32_t>(new_chunks.size());
        chunk.doc_id = new_doc_id;
        chunk.token_count = tok_count;
        chunk.alive = true;
        const uint32_t new_cid = chunk.chunk_id;

        std::vector<float> vec;
        const std::vector<float>* existing = embeddings_.get(old_cid);
        if (existing != nullptr && existing->size() == config_.embedding_dimension) {
            vec = *existing;
        } else {
            encoder_->encode(text, vec);
        }
        if (vec.size() != config_.embedding_dimension) {
            return Status::failure(ErrorCode::internal_error,
                                   "embedding dimension mismatch during compaction");
        }
        Status put = new_store.put(new_cid, std::move(vec));
        if (!put.ok()) return put;

        doc.chunk_ids.push_back(new_cid);
        doc.token_count = static_cast<uint32_t>(
            std::min<uint64_t>(static_cast<uint64_t>(doc.token_count) + tok_count,
                               std::numeric_limits<uint32_t>::max()));
        new_live_tokens += tok_count;
        for (const auto& item : freqs) {
            ChunkPosting posting;
            posting.chunk_id = new_cid;
            posting.tf = item.second;
            new_postings[item.first].push_back(posting);
        }
        new_chunks.push_back(chunk);
    }

    docs_ = std::move(new_docs);
    chunks_ = std::move(new_chunks);
    embeddings_ = std::move(new_store);
    postings_ = std::move(new_postings);
    id_to_doc_.clear();
    for (const DocumentRecord& doc : docs_) id_to_doc_[doc.external_id] = doc.doc_id;
    live_documents_ = docs_.size();
    live_chunks_ = chunks_.size();
    live_tokens_ = new_live_tokens;

    cs.docs_after = docs_.size();
    cs.chunks_after = chunks_.size();
    cs.docs_removed = cs.docs_before >= cs.docs_after ? cs.docs_before - cs.docs_after : 0;
    cs.chunks_removed = cs.chunks_before >= cs.chunks_after ? cs.chunks_before - cs.chunks_after : 0;
    cs.changed = (cs.docs_removed != 0 || cs.chunks_removed != 0);
    if (cs.changed) ++generation_;
    cs.generation_after = generation_;
    if (out_stats != nullptr) *out_stats = cs;
    return Status::success();
}

bool HybridIndex::has_document(const std::string& external_id) const {
    return id_to_doc_.find(external_id) != id_to_doc_.end();
}

const DocumentRecord* HybridIndex::find_document(const std::string& external_id) const {
    const auto found = id_to_doc_.find(external_id);
    if (found == id_to_doc_.end()) return nullptr;
    if (found->second >= docs_.size()) return nullptr;
    return &docs_[found->second];
}

const DocumentRecord* HybridIndex::find_document_by_id(uint32_t doc_id) const {
    if (doc_id >= docs_.size() || !docs_[doc_id].alive) return nullptr;
    return &docs_[doc_id];
}

const ChunkRecord* HybridIndex::find_chunk(uint32_t chunk_id) const {
    if (chunk_id >= chunks_.size() || !chunks_[chunk_id].alive) return nullptr;
    return &chunks_[chunk_id];
}

bool HybridIndex::chunk_text(uint32_t chunk_id, std::string& out) const {
    if (chunk_id >= chunks_.size()) return false;
    const ChunkRecord& chunk = chunks_[chunk_id];
    if (!chunk.alive || chunk.doc_id >= docs_.size() || !docs_[chunk.doc_id].alive) return false;
    if (chunk.char_start > chunk.char_end ||
        chunk.char_end > docs_[chunk.doc_id].content.size()) {
        return false;
    }
    out = docs_[chunk.doc_id].content.substr(chunk.char_start,
                                            chunk.char_end - chunk.char_start);
    return true;
}

IndexStats HybridIndex::stats() const {
    IndexStats stats;
    stats.format_version = config_.format_version;
    stats.generation = generation_;
    stats.state_hash = state_hash();
    stats.live_documents = live_documents_;
    stats.live_chunks = live_chunks_;
    stats.live_tokens = live_tokens_;
    stats.tombstone_documents = docs_.size() >= live_documents_ ? docs_.size() - live_documents_ : 0;
    stats.tombstone_chunks = chunks_.size() >= live_chunks_ ? chunks_.size() - live_chunks_ : 0;
    stats.terms = postings_.size();
    for (const auto& item : postings_) stats.postings += item.second.size();
    stats.avg_chunk_tokens = live_chunks_ == 0
                                 ? 0.0
                                 : static_cast<double>(live_tokens_) / static_cast<double>(live_chunks_);
    stats.embedding_dimension = config_.embedding_dimension;
    stats.embedding_vectors = embeddings_.size();
    stats.embedding_bytes = embeddings_.bytes();
    for (const DocumentRecord& doc : docs_) {
        if (!doc.alive) continue;
        stats.content_bytes += static_cast<uint64_t>(doc.content.size() + doc.metadata.size());
    }
    stats.budget = budget_usage();
    stats.config = config_;
    return stats;
}

Status HybridIndex::restore_state(const HybridConfig& config,
                                  std::vector<DocumentRecord> docs,
                                  std::vector<ChunkRecord> chunks,
                                  std::map<uint32_t, std::vector<float>> embeddings,
                                  uint64_t generation) {
    Status status = validate_hybrid_config(config);
    if (!status.ok()) return status;

    HybridIndex restored(config);
    restored.embeddings_.reset(config.embedding_dimension);
    for (auto& item : embeddings) {
        Status put = restored.embeddings_.put(item.first, std::move(item.second));
        if (!put.ok()) return put;
    }
    restored.docs_ = std::move(docs);
    restored.chunks_ = std::move(chunks);
    restored.id_to_doc_.clear();
    restored.postings_.clear();
    restored.live_documents_ = 0;
    restored.live_chunks_ = 0;
    restored.live_tokens_ = 0;

    for (size_t i = 0; i < restored.docs_.size(); ++i) {
        DocumentRecord& doc = restored.docs_[i];
        if (!doc.alive) continue;
        if (doc.doc_id != i) doc.doc_id = static_cast<uint32_t>(i);
        if (doc.external_id.empty()) {
            return Status::failure(ErrorCode::corrupt_data, "live document has empty external_id");
        }
        if (restored.id_to_doc_.find(doc.external_id) != restored.id_to_doc_.end()) {
            return Status::failure(ErrorCode::corrupt_data, "duplicate external_id in snapshot");
        }
        doc.doc_id = static_cast<uint32_t>(i);
        doc.chunk_ids.clear();
        restored.id_to_doc_[doc.external_id] = static_cast<uint32_t>(i);
        ++restored.live_documents_;
    }

    for (size_t i = 0; i < restored.chunks_.size(); ++i) {
        ChunkRecord& chunk = restored.chunks_[i];
        if (!chunk.alive) continue;
        if (chunk.doc_id >= restored.docs_.size() || !restored.docs_[chunk.doc_id].alive) {
            return Status::failure(ErrorCode::corrupt_data, "chunk references missing document");
        }
        chunk.chunk_id = static_cast<uint32_t>(i);
        DocumentRecord& doc = restored.docs_[chunk.doc_id];
        if (chunk.char_start > chunk.char_end || chunk.char_end > doc.content.size()) {
            return Status::failure(ErrorCode::corrupt_data, "chunk offsets out of document bounds");
        }
        const std::vector<float>* vec = restored.embeddings_.get(chunk.chunk_id);
        if (vec == nullptr) {
            return Status::failure(ErrorCode::corrupt_data, "chunk is missing embedding");
        }
        const std::string text = chunk_text_from_doc(doc, chunk);
        uint32_t tok_count = 0;
        const TermFreqMap freqs = restored.analyzer_.term_freqs(text, &tok_count);
        chunk.token_count = tok_count;
        for (const auto& item : freqs) {
            ChunkPosting posting;
            posting.chunk_id = chunk.chunk_id;
            posting.tf = item.second;
            restored.postings_[item.first].push_back(posting);
        }
        if (std::find(doc.chunk_ids.begin(), doc.chunk_ids.end(), chunk.chunk_id) ==
            doc.chunk_ids.end()) {
            // Chunk table is authoritative; only append if not already linked.
            doc.chunk_ids.push_back(chunk.chunk_id);
        }
        restored.live_chunks_++;
        restored.live_tokens_ += tok_count;
    }

    for (DocumentRecord& doc : restored.docs_) {
        if (!doc.alive) continue;
        uint64_t tokens = 0;
        for (uint32_t cid : doc.chunk_ids) {
            if (cid < restored.chunks_.size() && restored.chunks_[cid].alive) {
                tokens += restored.chunks_[cid].token_count;
            }
        }
        doc.token_count = static_cast<uint32_t>(
            std::min<uint64_t>(tokens, static_cast<uint64_t>(std::numeric_limits<uint32_t>::max())));
    }

    for (const auto& item : restored.embeddings_.entries()) {
        if (item.first >= restored.chunks_.size() || !restored.chunks_[item.first].alive) {
            return Status::failure(ErrorCode::corrupt_data,
                                   "embedding references missing chunk");
        }
    }

    restored.generation_ = generation;
    *this = std::move(restored);
    return Status::success();
}

}  // namespace qwan::ingest
