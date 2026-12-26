#pragma once

// QWAN Run 3 A33 — deterministic strategy selection, scoring and budget
// planning for the instant-train orchestrator.
//
// All scores and derived hyper-parameters are integer/float deterministic
// functions of the task profile, corpus statistics, requested budget and
// hardware profile. No wall-clock sampling, random number generation or
// external model is involved.

#include "budget.hpp"
#include "types.hpp"

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::pipeline {

// ---------------------------------------------------------------------------
// Strategy hyper-parameters. These mirror the knobs exposed by the Run 3
// sibling modules (adapters, fastweights, distillation, qbin index, onepass).
// The orchestrator serializes them into artifacts/checkpoints; concrete stage
// handlers translate them into sibling module configuration records.
// ---------------------------------------------------------------------------

struct AdapterHyper {
    uint32_t rank = 8;
    double alpha = 16.0;
    double learning_rate = 0.0002;
    double weight_decay = 0.01;
    uint32_t batch_size = 8;
    uint32_t seq_len = 512;
    uint32_t grad_accum_steps = 1;
    uint32_t warmup_steps = 10;
    uint32_t quant_bits = 8;
};

struct FastWeightHyper {
    uint32_t memory_slots = 256;
    uint32_t key_dim = 64;
    double learning_rate = 0.05;
    double decay = 0.99;
    double l2 = 0.0001;
    uint32_t chunk_tokens = 256;
};

struct DistillHyper {
    double temperature = 2.0;
    double kd_weight = 1.0;
    double hard_weight = 0.25;
    double hint_weight = 1.0;
    double learning_rate = 0.0001;
    uint32_t teacher_cache_items = 1024;
    uint32_t quant_bits = 8;
};

struct RetrievalHyper {
    uint32_t chunk_tokens = 256;
    uint32_t top_k = 8;
    double bm25_k1 = 1.2;
    double bm25_b = 0.75;
    uint32_t min_term_len = 2;
    uint32_t max_terms_per_chunk = 128;
    bool include_title = true;
};

struct OnePassHyper {
    uint32_t chunk_tokens = 512;
    uint32_t window = 128;
    uint32_t feature_dim = 256;
    double learning_rate = 0.01;
    double weight_decay = 0.0001;
    uint32_t objective = 0;  // 0=next_token, 1=masked_lm, 2=knowledge
    uint32_t max_terms_per_chunk = 64;
};

struct StrategyHyperparameters {
    AdapterHyper adapter;
    FastWeightHyper fast_weight;
    DistillHyper distill;
    RetrievalHyper retrieval;
    OnePassHyper one_pass;
};

// ---------------------------------------------------------------------------
// Scoring
// ---------------------------------------------------------------------------

struct ScoreComponents {
    int32_t task_fit = 0;
    int32_t corpus_fit = 0;
    int32_t supervision_fit = 0;
    int32_t budget_fit = 0;
    int32_t hardware_fit = 0;
    int32_t data_efficiency = 0;
};

struct StrategyScore {
    Strategy strategy = Strategy::Adapter;
    int32_t score = 0;
    double confidence = 0.0;
    ScoreComponents components;
    std::vector<std::string> rationale;
};

struct StrategyRequest {
    TaskProfile task;
    CorpusStats corpus;
    Budget budget;
    HardwareProfile hardware;
    bool has_forced_strategy = false;
    Strategy forced_strategy = Strategy::Retrieval;
};

struct StrategyPlan {
    TaskKind task = TaskKind::Auto;
    Strategy strategy = Strategy::Retrieval;
    bool forced = false;
    StrategyScore chosen;
    std::vector<StrategyScore> ranking;  // deterministic best -> worst
    StrategyHyperparameters hyper;
    Budget requested_budget;
    Budget effective_budget;
    BudgetPlan budget_plan;
    uint64_t estimated_steps = 0;
    double estimated_tokens_per_sec = 0.0;
    double estimated_wall_ms = 0.0;
    std::string rationale;
};

class StrategyPlanner {
public:
    // Deterministic strategy score in [0, 1000].
    static StrategyScore score(Strategy strategy, const StrategyRequest& request);

    // Ranks all five strategies, applies an optional explicit strategy override
    // and resolves the effective budget + per-stage allocation.
    static bool plan(const StrategyRequest& request, StrategyPlan* out,
                     std::string* error = nullptr);

    static TaskKind infer_task(const TaskProfile& task, const CorpusStats& corpus);
    static bool validate_request(const StrategyRequest& request,
                                 std::string* error = nullptr);
    static StrategyHyperparameters derive_hyperparameters(Strategy strategy,
                                                         TaskKind task,
                                                         const CorpusStats& corpus,
                                                         const Budget& effective);
    static std::string describe_score(const StrategyScore& score);
};

}  // namespace qwan::train::pipeline
