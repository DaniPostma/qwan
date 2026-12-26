#pragma once

#include "budget.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::fewshot {

// One labelled item available to few-shot episode construction. Either the
// embedding (for prototype methods) or the token sequence (for in-context
// prompting) may be empty, but whichever is present must be consistent across
// a pool. Both may be populated.
struct LabeledExample {
    uint32_t class_id = 0;
    std::vector<float> embedding;
    std::vector<int32_t> tokens;
};

struct EpisodeConfig {
    uint32_t ways = 5;
    uint32_t shots = 1;
    uint32_t queries_per_class = 1;
    uint64_t seed = 0;
    uint32_t max_context_tokens = 0;  // 0 = unlimited
    // In-context serialization controls. Each example span is:
    //   class_marker, example tokens..., separator
    int32_t class_token_base = 0;      // support class marker = base + local class index
    int32_t query_token_offset = 1000; // query class marker = base + offset + local class index
    int32_t separator_token_id = 1;
    int32_t bos_token_id = -1;         // negative = omit BOS
};

bool validate_episode_config(const EpisodeConfig& cfg, std::string* error = nullptr);

struct ContextSpan {
    uint32_t class_index = 0;  // local episode class index in [0, ways)
    bool is_query = false;
    uint32_t token_offset = 0;
    uint32_t token_count = 0;
};

struct Episode {
    uint32_t ways = 0;
    uint32_t shots = 0;
    uint32_t queries_per_class = 0;
    // Global class ids in episode order. Local class index i corresponds to
    // class_ids[i].
    std::vector<uint32_t> class_ids;
    std::vector<LabeledExample> support;
    std::vector<LabeledExample> query;
    // Serialized in-context sequence built from support spans followed by
    // query spans. context_token_labels holds the local class index for every
    // token, or -1 for BOS/separator tokens.
    std::vector<int32_t> context_tokens;
    std::vector<int32_t> context_token_labels;
    std::vector<ContextSpan> spans;

    std::size_t support_size() const { return support.size(); }
    std::size_t query_size() const { return query.size(); }
    std::size_t example_count() const { return support.size() + query.size(); }
    bool has_embeddings() const;
    bool has_tokens() const;
    std::size_t embedding_dim() const;
};

// Deterministic episodic context builder. Class selection and per-class
// sampling are driven exclusively by SplitMix64 seeded from (cfg.seed,
// episode_index), so repeated builds produce identical episodes and context
// token sequences.
class EpisodicContextBuilder {
public:
    explicit EpisodicContextBuilder(EpisodeConfig config = EpisodeConfig{});

    const EpisodeConfig& config() const { return config_; }
    void set_config(const EpisodeConfig& config) { config_ = config; }
    bool validate(std::string* error = nullptr) const;

    // Samples one N-way K-shot episode with queries_per_class queries. Fails
    // (returning false with *error) when the pool lacks classes/examples,
    // embeddings are inconsistent/non-finite, or max_context_tokens is
    // exceeded. When `budget` is non-null, one episode, all selected examples
    // and the serialized context token count are charged atomically.
    bool build_episode(const std::vector<LabeledExample>& pool,
                       uint64_t episode_index,
                       Episode& out,
                       BudgetTracker* budget = nullptr,
                       std::string* error = nullptr) const;

    // Serializes an already selected support/query split into context tokens.
    static bool serialize_context(const EpisodeConfig& cfg,
                                  const std::vector<uint32_t>& class_ids,
                                  const std::vector<LabeledExample>& support,
                                  const std::vector<LabeledExample>& query,
                                  std::vector<int32_t>& context_tokens,
                                  std::vector<int32_t>& context_token_labels,
                                  std::vector<ContextSpan>& spans,
                                  std::string* error = nullptr);
};

// Validates an episode pool for consistency (sorted class ids, uniform
// embedding dimension, finite embedding values, optional token presence).
bool validate_example_pool(const std::vector<LabeledExample>& pool,
                           std::string* error = nullptr);

// Returns the sorted unique class ids present in a pool and the example count
// for each class (parallel vectors).
void summarize_pool(const std::vector<LabeledExample>& pool,
                    std::vector<uint32_t>& class_ids,
                    std::vector<uint32_t>& counts_per_class);

}  // namespace qwan::train::fewshot
