// QWAN runtime sparsity/MoE: active-parameter and bandwidth accounting.
#pragma once

#include "moe.hpp"

namespace qwan {
namespace sparse {

struct ActiveParamReport {
    int64_t total_params = 0;
    int64_t router_params = 0;
    int64_t shared_params = 0;
    int64_t per_expert_params = 0;
    int64_t all_expert_params = 0;

    // Analytic active expert parameters for one token = top_k * per_expert.
    int64_t expected_active_expert_params_per_token = 0;
    // Router + shared + expected active experts.
    double expected_active_params_per_token = 0.0;
    // Router + shared + average actual accepted experts. Equals expected when
    // no routing output is supplied (all experts assumed equally loaded).
    double effective_active_params_per_token = 0.0;
    // effective_active_params_per_token / total_params.
    double active_fraction = 0.0;

    // Populated when a RouterOutput is supplied (token-major accepted slots).
    std::vector<int64_t> per_token_active_expert_params;
    std::vector<int64_t> expert_assignment_counts;
    std::vector<double> expert_utilization;  // accepted share per expert
    bool has_routing = false;
};

// Account all and active parameters of a MoE layer. `include_router_bias` and
// `include_expert_bias` control whether bias parameters are counted. When
// `routing` is non-null it must match cfg.router dimensions; per-token active
// counts only include accepted expert slots (residual-overflow assignments
// read no expert weights).
Status account_moe_params(const MoeConfig& cfg, bool include_router_bias,
                          bool include_expert_bias,
                          const RouterOutput* routing,
                          ActiveParamReport& out);

// Weight bytes read per token for the MoE layer at effective bits/parameter
// (includes quantization metadata if supplied by the caller's b_eff).
double moe_weight_bytes_per_token(const ActiveParamReport& report,
                                  double effective_bits_per_param);

// Weight bandwidth in GB/s (decimal 1e9) at a token throughput.
double moe_weight_bandwidth_gbs(const ActiveParamReport& report,
                                double effective_bits_per_param,
                                double tokens_per_second);

// Convenience: combine dense per-token active params (attention/norms/head,
// i.e. everything other than this MoE block) with the report and return GB/s.
double total_weight_bandwidth_gbs(const ActiveParamReport& report,
                                  int64_t dense_active_params_per_token,
                                  double effective_bits_per_param,
                                  double tokens_per_second);

}  // namespace sparse
}  // namespace qwan
