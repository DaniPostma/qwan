// Throughput, latency, and 30k aggregate budget math for the continuous
// batching scheduler.
//
// All equations follow docs/spec/perf-budget.md §4.2:
//   B_weights_step = P_active * b_w / 8
//   B_kv_step      = N_batch * C * L * 2 * H_kv * D_head * (b_kv / 8)
//   B_step         = B_weights_step + B_kv_step + B_act_step
//   tokens_step    = N_batch * spec_tokens_pass * accepted_fraction
//   tok_per_s      = (B_wall * eta / B_step) * tokens_step
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace scheduling {

struct AggregateBudgetInputs {
    double active_params = 3280000.0;  // P_active_token
    double weight_bits = 5.0;          // b_w
    double kv_bits = 16.0;             // b_kv
    uint32_t layers = 4;
    uint32_t kv_heads = 1;
    uint32_t head_dim = 64;
    uint32_t query_heads = 4;

    double context_tokens = 256.0;
    uint32_t batch_size = 8;
    uint32_t num_requests = 32;

    double wall_gbs = 40.0;
    double efficiency = 0.70;
    double spec_tokens_pass = 1.0;
    double accepted_fraction = 1.0;

    // When `activation_bytes_per_step > 0` it is used directly; otherwise the
    // activation term is `activation_bytes_per_token * tokens_step`.
    double activation_bytes_per_step = 0.0;
    double activation_bytes_per_token = 20000.0;

    double compute_gflops_available = 300.0;  // iGPU-assisted planning value
    double memory_limit_gb = 4.0;
    double memory_safety_factor = 0.85;
    double model_resident_bytes = 2100000.0;
    double workspace_bytes = 200000.0;
    double target_tok_s = 30000.0;
};

struct AggregateBudgetResult {
    bool passes_bandwidth = false;
    bool passes_kv_share = false;
    bool passes_compute = false;
    bool passes_memory = false;
    bool passes_30k = false;

    double kv_model_token = 0.0;      // bytes/token across all layers
    double p_active_token = 0.0;
    double b_weights_step = 0.0;
    double b_kv_step = 0.0;
    double b_act_step = 0.0;
    double b_step = 0.0;
    double tokens_step = 0.0;
    double effective_gbs = 0.0;
    double modeled_tok_per_s = 0.0;
    double kv_fraction = 0.0;

    double flops_per_token = 0.0;
    double required_gflops = 0.0;
    double compute_headroom = 0.0;

    double working_set_bytes = 0.0;
    double memory_limit_bytes = 0.0;

    std::string summary() const;
};

AggregateBudgetInputs model_c_30k_inputs();

AggregateBudgetResult evaluate_aggregate_budget(
    const AggregateBudgetInputs& inputs);

// Deterministic latency summary over raw millisecond samples.
struct LatencySummary {
    uint64_t count = 0;
    uint64_t min_ms = 0;
    uint64_t max_ms = 0;
    double mean_ms = 0.0;
    uint64_t p50_ms = 0;
    uint64_t p95_ms = 0;
    uint64_t p99_ms = 0;
};

LatencySummary summarize_latencies(std::vector<uint64_t> samples_ms);

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
