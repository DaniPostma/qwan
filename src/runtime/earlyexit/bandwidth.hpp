#pragma once

// Bandwidth-saved accounting for early exit.
//
// Model per decode/verify step (section 4.2 of docs/spec/perf-budget.md):
//   weights: read once for every executed layer up to the maximum exit depth
//            among active batch slots, plus lm_head/final norm if configured.
//   KV:      read once per executed layer per active slot, up to that slot's
//            own exit depth (mixed exit depths are accounted per slot).
//   fixed:   activation/workspace traffic per step (unchanged by early exit).
//
// The baseline comparison runs the same batch all the way to the final layer
// (total_layers - 1) for every slot. Savings are reported as a fraction and
// percentage of baseline bytes, with weight/KV breakdown and exit histograms.

#include <cstddef>
#include <cstdint>
#include <vector>

#include "types.hpp"

namespace qwan {
namespace runtime {
namespace earlyexit {

struct BandwidthModelConfig {
    int total_layers = 0;
    uint64_t layer_bytes = 0;  // uniform per-layer weight traffic (bytes)
    std::vector<uint64_t> layer_bytes_override;  // optional [total_layers]
    uint64_t lm_head_bytes = 0;
    uint64_t final_norm_bytes = 0;
    // KV bytes read per decoded token per executed layer. Already includes
    // context and per-token KV width; use kv_bytes_per_layer_for() to derive.
    uint64_t kv_bytes_per_layer = 0;
    uint64_t activation_bytes = 0;  // fixed per-step workspace traffic
    bool count_kv = true;
    bool lm_head_always = true;

    Status validate() const;

    // Helper: context * 2 * num_kv_heads * head_dim * (b_kv / 8). b_kv must
    // be one of 16, 8, or 4. Saturates on overflow (returns UINT64_MAX).
    static uint64_t kv_bytes_per_layer_for(int num_kv_heads, int head_dim,
                                           int b_kv, int context_tokens);
};

struct ExitStepTraffic {
    std::vector<int> normalized_exit_layers;
    int max_exit_layer = -1;
    uint64_t weight_bytes = 0;
    uint64_t kv_bytes = 0;
    uint64_t activation_bytes = 0;
    uint64_t total_bytes = 0;
    uint64_t baseline_total_bytes = 0;
    uint64_t tokens_generated = 0;
};

struct BandwidthReport {
    uint64_t steps = 0;
    uint64_t tokens = 0;
    uint64_t slots_total = 0;

    uint64_t baseline_bytes = 0;
    uint64_t actual_bytes = 0;
    uint64_t saved_bytes = 0;

    uint64_t baseline_weight_bytes = 0;
    uint64_t actual_weight_bytes = 0;
    uint64_t saved_weight_bytes = 0;

    uint64_t baseline_kv_bytes = 0;
    uint64_t actual_kv_bytes = 0;
    uint64_t saved_kv_bytes = 0;

    uint64_t baseline_activation_bytes = 0;
    uint64_t actual_activation_bytes = 0;

    uint64_t baseline_weight_layer_executions = 0;
    uint64_t actual_weight_layer_executions = 0;
    uint64_t baseline_slot_layer_executions = 0;
    uint64_t actual_slot_layer_executions = 0;

    std::vector<uint64_t> exit_layer_histogram;   // [total_layers]
    std::vector<uint64_t> layer_active_steps;     // [total_layers]

    double saved_fraction() const;
    double bandwidth_saved_percent() const;
    double average_weight_depth() const;  // layers executed per step
    double average_slot_depth() const;    // layers per slot
    double effective_speedup() const;     // baseline / actual (bytes)
    double baseline_per_token() const;
    double actual_per_token() const;
};

class BandwidthAccountant {
public:
    BandwidthAccountant() = default;
    explicit BandwidthAccountant(const BandwidthModelConfig& config) {
        initialize(config);
    }

    Status initialize(const BandwidthModelConfig& config);
    void reset();
    bool initialized() const { return initialized_; }
    const BandwidthModelConfig& config() const { return config_; }

    // Computes traffic for one batch step without mutating the accumulator.
    // exit_layers has one entry per slot; -1 means full depth. The returned
    // status is InvalidArgument if the model is uninitialized or exit_layers is
    // empty/out of range beyond a negative sentinel.
    Status compute_step(const std::vector<int>& exit_layers,
                        uint64_t tokens_per_slot,
                        ExitStepTraffic& out) const;

    // Single-slot convenience: exit_layer in [0, total_layers-1] (or -1).
    Status compute_single(int exit_layer, uint64_t tokens,
                          ExitStepTraffic& out) const;
    Status account_single(int exit_layer, uint64_t tokens = 1);

    // Accounts one scheduler step for a batch with possibly mixed exit depths.
    // Weight reads are shared across the batch up to max exit depth; KV reads
    // are summed per slot up to that slot's own exit depth.
    Status account_batch(const std::vector<int>& exit_layers,
                         uint64_t tokens_per_slot = 1,
                         ExitStepTraffic* traffic_out = nullptr);

    const BandwidthReport& report() const { return report_; }
    BandwidthReport& mutable_report() { return report_; }

private:
    bool initialized_ = false;
    BandwidthModelConfig config_;
    BandwidthReport report_;
};

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
