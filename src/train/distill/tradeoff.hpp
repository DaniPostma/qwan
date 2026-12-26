#pragma once

#include "types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::distill {

// Quality / size trade-off analysis for distillation targets.
//
// Contract: parameter counts are logical (dense-equivalent) values. Storage
// size accounts for quantization bits and sparsity; active bytes per token
// account for MoE active experts. Quality estimation is a transparent
// heuristic unless `measured_quality` (0..100) or `eval_loss` is supplied.
// The heuristic constants are research hypotheses, not measured benchmark
// results, and are documented in docs/swarm/A16-report.md.

struct TradeoffInput {
    std::string name;
    uint64_t total_params = 0;
    uint64_t active_params = 0;  // defaults to total_params when 0
    uint32_t quant_bits = 32;    // 32, 8 or 4 (other values allowed 4..32)
    double sparsity = 0.0;       // fraction of weights pruned [0, 1]
    uint32_t num_experts = 1;
    uint32_t active_experts = 1;
    double eval_loss = 0.0;         // > 0 enables loss-based estimate
    bool has_eval_loss = false;
    double measured_quality = 0.0;  // [0, 100] overrides heuristic
    bool has_measured_quality = false;
};

struct TradeoffEntry {
    std::string name;
    uint64_t total_params = 0;
    uint64_t effective_params = 0;  // total_params * (1 - sparsity)
    uint64_t active_params = 0;
    uint64_t active_effective_params = 0;
    uint32_t quant_bits = 32;
    double sparsity = 0.0;
    uint32_t num_experts = 1;
    uint32_t active_experts = 1;
    uint64_t stored_bytes = 0;
    uint64_t active_bytes_per_token = 0;
    double estimated_quality = 0.0;  // [0, 100]
    double quality_per_mb = 0.0;
    bool pareto_optimal = false;
    bool measured_quality = false;
    std::string rationale;
};

struct TradeoffReport {
    std::vector<TradeoffEntry> entries;
    std::vector<std::string> pareto_frontier;  // names ordered by stored size
    std::string best_efficiency;               // highest quality per MB
    std::string best_quality;
    std::string recommendation;
    std::string methodology;

    std::string to_json(int precision = 6) const;
    std::string to_text(int precision = 4) const;
};

// Validates one profile. Returns false with a descriptive error.
bool validate_tradeoff_input(const TradeoffInput& in, std::string* error = nullptr);

// Deterministic heuristic quality estimate (0..100). Exposed for tests and
// for callers that want to inspect the formula components.
double estimate_model_quality(const TradeoffInput& in, std::string* rationale = nullptr);

TradeoffReport analyze_quality_size_tradeoff(const std::vector<TradeoffInput>& inputs);

}  // namespace qwan::train::distill
