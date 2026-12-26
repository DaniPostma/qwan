// QWAN runtime sparsity/MoE: active-parameter and bandwidth accounting.
#include "accounting.hpp"

#include <cmath>

namespace qwan {
namespace sparse {

Status account_moe_params(const MoeConfig& cfg, bool include_router_bias,
                          bool include_expert_bias,
                          const RouterOutput* routing,
                          ActiveParamReport& out) {
    out = ActiveParamReport{};
    if (cfg.hidden_size <= 0 || cfg.intermediate_size <= 0) {
        return invalid_argument("account_moe_params: non-positive model size");
    }
    const int64_t h = cfg.hidden_size;
    const int64_t e = cfg.router.num_experts;
    const int64_t k = cfg.router.top_k;
    if (e <= 0 || k <= 0 || k > e) {
        return invalid_argument("account_moe_params: invalid experts/top_k");
    }
    if (cfg.num_shared_experts < 0) {
        return invalid_argument("account_moe_params: negative shared experts");
    }

    const int64_t per_expert = expert_parameter_count(cfg, include_expert_bias);
    const int64_t router_params = e * h + (include_router_bias ? e : 0);
    const int64_t shared_params =
        cfg.num_shared_experts * per_expert;
    if (per_expert < 0 || router_params < 0 || shared_params < 0) {
        return invalid_argument("account_moe_params: parameter overflow");
    }
    out.per_expert_params = per_expert;
    out.router_params = router_params;
    out.shared_params = shared_params;
    out.all_expert_params = e * per_expert;
    out.total_params = router_params + shared_params + out.all_expert_params;
    out.expected_active_expert_params_per_token = k * per_expert;
    out.expected_active_params_per_token =
        static_cast<double>(router_params) +
        static_cast<double>(shared_params) +
        static_cast<double>(out.expected_active_expert_params_per_token);

    if (routing == nullptr) {
        out.effective_active_params_per_token =
            out.expected_active_params_per_token;
        out.active_fraction =
            out.total_params > 0
                ? out.effective_active_params_per_token /
                      static_cast<double>(out.total_params)
                : 0.0;
        return Status::success();
    }

    if (routing->num_experts != e || routing->top_k != k ||
        routing->num_tokens < 0) {
        return shape_mismatch("account_moe_params: routing mismatch");
    }
    const int64_t tokens = routing->num_tokens;
    if (routing->expert_indices.size() !=
            static_cast<size_t>(tokens * k) ||
        routing->assignment_mask.size() !=
            static_cast<size_t>(tokens * k)) {
        return invalid_argument("account_moe_params: routing size mismatch");
    }
    out.has_routing = true;
    out.per_token_active_expert_params.assign(static_cast<size_t>(tokens), 0);
    out.expert_assignment_counts.assign(static_cast<size_t>(e), 0);
    out.expert_utilization.assign(static_cast<size_t>(e), 0.0);

    int64_t accepted_total = 0;
    for (int64_t t = 0; t < tokens; ++t) {
        int64_t count = 0;
        for (int64_t rank = 0; rank < k; ++rank) {
            const int64_t slot = t * k + rank;
            if (routing->assignment_mask[static_cast<size_t>(slot)] == 0) {
                continue;
            }
            const int32_t ex =
                routing->expert_indices[static_cast<size_t>(slot)];
            if (ex < 0 || ex >= e) {
                return out_of_bounds(
                    "account_moe_params: invalid routed expert index");
            }
            count += 1;
            out.expert_assignment_counts[static_cast<size_t>(ex)] += 1;
            accepted_total += 1;
        }
        out.per_token_active_expert_params[static_cast<size_t>(t)] =
            count * per_expert;
    }
    for (int64_t ex = 0; ex < e; ++ex) {
        out.expert_utilization[static_cast<size_t>(ex)] =
            accepted_total > 0
                ? static_cast<double>(
                      out.expert_assignment_counts[static_cast<size_t>(ex)]) /
                      static_cast<double>(accepted_total)
                : 0.0;
    }
    double avg_active_experts = 0.0;
    if (tokens > 0) {
        double sum = 0.0;
        for (int64_t t = 0; t < tokens; ++t) {
            sum += static_cast<double>(
                out.per_token_active_expert_params[static_cast<size_t>(t)]);
        }
        avg_active_experts = sum / static_cast<double>(tokens);
    } else {
        avg_active_experts =
            static_cast<double>(out.expected_active_expert_params_per_token);
    }
    out.effective_active_params_per_token =
        static_cast<double>(router_params) +
        static_cast<double>(shared_params) + avg_active_experts;
    out.active_fraction =
        out.total_params > 0
            ? out.effective_active_params_per_token /
                  static_cast<double>(out.total_params)
            : 0.0;
    return Status::success();
}

double moe_weight_bytes_per_token(const ActiveParamReport& report,
                                  double effective_bits_per_param) {
    if (!std::isfinite(effective_bits_per_param) ||
        effective_bits_per_param < 0.0) {
        return 0.0;
    }
    return report.effective_active_params_per_token *
           effective_bits_per_param / 8.0;
}

double moe_weight_bandwidth_gbs(const ActiveParamReport& report,
                                double effective_bits_per_param,
                                double tokens_per_second) {
    if (!std::isfinite(tokens_per_second) || tokens_per_second < 0.0) {
        return 0.0;
    }
    return moe_weight_bytes_per_token(report, effective_bits_per_param) *
           tokens_per_second / 1e9;
}

double total_weight_bandwidth_gbs(const ActiveParamReport& report,
                                  int64_t dense_active_params_per_token,
                                  double effective_bits_per_param,
                                  double tokens_per_second) {
    if (!std::isfinite(effective_bits_per_param) ||
        effective_bits_per_param < 0.0 ||
        !std::isfinite(tokens_per_second) || tokens_per_second < 0.0 ||
        dense_active_params_per_token < 0) {
        return 0.0;
    }
    const double active =
        report.effective_active_params_per_token +
        static_cast<double>(dense_active_params_per_token);
    return active * effective_bits_per_param / 8.0 *
           tokens_per_second / 1e9;
}

}  // namespace sparse
}  // namespace qwan
