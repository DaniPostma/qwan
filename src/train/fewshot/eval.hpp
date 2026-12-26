#pragma once

#include "adapter.hpp"
#include "budget.hpp"
#include "episode.hpp"
#include "one_shot.hpp"
#include "prototype.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::fewshot {

// Declarative specification for a few-shot evaluation run. The harness never
// communicates with external services; it only references local example pools.
struct EvalHarnessSpec {
    std::string name = "fewshot-eval";
    EpisodeConfig episode;
    PrototypeClassifierConfig classifier;
    uint32_t num_episodes = 1;
    uint64_t seed = 0;             // combined with episode.seed for episode RNG
    uint32_t embedding_dim = 0;    // 0 = infer from the example pool
    bool use_fast_weights = false;
    FastWeightConfig fast_weights;  // dims filled from embedding_dim/episode ways
    std::vector<LoRAConfig> lora_layers;
    bool record_per_episode = true;
    BudgetLimits budget;
};

bool validate_eval_spec(const EvalHarnessSpec& spec, std::string* error = nullptr);

// Deterministic, non-executing cost model for an evaluation run. `usage`
// matches the counters that run_evaluation() charges to its BudgetTracker.
struct EvalPlan {
    std::string name;
    uint32_t episodes = 0;
    uint64_t support_examples = 0;
    uint64_t query_examples = 0;
    uint64_t context_tokens = 0;
    BudgetUsage usage;
    bool fits_budget = false;
};

// Enumerates the deterministic episode schedule and computes total resource
// requirements without running any model or classification code. Fails when
// the spec/pool is invalid, an episode cannot be sampled, or the plan exceeds
// spec.budget (the plan is still filled in for inspection).
bool build_eval_plan(const EvalHarnessSpec& spec,
                     const std::vector<LabeledExample>& pool,
                     EvalPlan& plan,
                     std::string* error = nullptr);

struct EpisodeMetrics {
    uint32_t episode_index = 0;
    uint64_t queries = 0;
    double accuracy = 0.0;
    double mean_nll = 0.0;
};

struct EvalReport {
    std::string name;
    uint32_t episodes = 0;
    uint64_t queries = 0;
    double accuracy = 0.0;
    double mean_nll = 0.0;
    std::vector<EpisodeMetrics> per_episode;
    BudgetUsage usage;
};

// Query-weighted aggregation of episode metrics.
EvalReport aggregate_episode_metrics(const std::string& name,
                                     const std::vector<EpisodeMetrics>& metrics);

// Runs the evaluation described by `spec` over `pool` using the prototype
// adapter machinery, charging every episode/example/query/adaptation operation
// to a fresh BudgetTracker(spec.budget). Fails atomically on invalid input,
// convergence errors, or budget exhaustion; `report` is cleared on failure.
bool run_evaluation(const EvalHarnessSpec& spec,
                    const std::vector<LabeledExample>& pool,
                    EvalReport& report,
                    std::string* error = nullptr);

}  // namespace qwan::train::fewshot
