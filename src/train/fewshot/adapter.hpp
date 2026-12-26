#pragma once

#include "budget.hpp"
#include "episode.hpp"
#include "one_shot.hpp"
#include "prototype.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::fewshot {

// Configuration for initializing a few-shot adaptation bundle: deterministic
// LoRA adapters for base-model layers, a prototype classifier, and an optional
// one-shot fast-weight classification head built over episode embeddings.
struct AdapterConfig {
    uint32_t embedding_dim = 0;
    uint32_t num_classes = 0;  // 0 = open-set / episode-defined classes
    std::vector<LoRAConfig> lora_layers;
    PrototypeClassifierConfig classifier;
    bool use_fast_weights = false;
    FastWeightConfig fast_weights;  // dims filled per episode when used
    uint64_t seed = 0;
};

bool validate_adapter_config(const AdapterConfig& cfg, std::string* error = nullptr);

struct FewShotAdapter {
    uint32_t embedding_dim = 0;
    uint32_t num_classes = 0;
    std::vector<LoRAAdapter> lora_layers;
    PrototypeMemory prototypes;
    PrototypeClassifierConfig classifier;
    bool use_fast_weights = false;
    FastWeightConfig fast_weights_config;
    FastWeightState fast_head;
    uint64_t episodes_prepared = 0;

    bool valid() const;
    std::size_t param_count() const;
};

// Deterministic adapter initialization. Each LoRA layer's seed is derived from
// (cfg.seed, layer_index) so per-layer init is reproducible and independent.
FewShotAdapter init_fewshot_adapter(const AdapterConfig& cfg, std::string* error = nullptr);

// Prepares an adapter for one episode: rebuilds prototype memory from the
// support split, and when fast weights are enabled resets a linear head of
// shape [ways * embedding_dim] then applies one delta-rule step per support
// example towards the one-hot local class target. Charges the one-shot step
// costs (forward/backward/gradient/parameter updates per support example) to
// `budget` when provided; episode construction examples/tokens are accounted
// by EpisodicContextBuilder. Existing LoRA parameters are left untouched for
// the caller-driven one-shot path.
bool prepare_adapter_for_episode(FewShotAdapter& adapter,
                                 const Episode& episode,
                                 BudgetTracker* budget = nullptr,
                                 std::string* error = nullptr);

// Classifies one query embedding with the adapter's prototype memory. Charges
// one forward call to `budget` when provided (classification costs one
// prototype comparison pass; compute_units = classes * dim).
bool classify_with_adapter(const FewShotAdapter& adapter,
                           const std::vector<float>& query_embedding,
                           ClassificationResult& out,
                           BudgetTracker* budget = nullptr,
                           std::string* error = nullptr);

// Convenience: classifies every query in the episode and returns a parallel
// results vector along with per-query global class ids (from episode.class_ids)
// and whether each prediction matched the query's true class.
struct EpisodePredictions {
    std::vector<ClassificationResult> results;
    std::vector<uint32_t> true_class_ids;
    std::vector<bool> correct;
    double accuracy = 0.0;
    double mean_nll = 0.0;  // -log p(true class), averaged over queries
};

bool classify_episode(const FewShotAdapter& adapter,
                      const Episode& episode,
                      EpisodePredictions& out,
                      BudgetTracker* budget = nullptr,
                      std::string* error = nullptr);

}  // namespace qwan::train::fewshot
