#include "accounting.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <sstream>

namespace qwan {
namespace runtime {
namespace scheduling {

AggregateBudgetInputs model_c_30k_inputs() {
    AggregateBudgetInputs in;
    in.active_params = 3280000.0;
    in.weight_bits = 5.0;
    in.kv_bits = 16.0;
    in.layers = 4;
    in.kv_heads = 1;
    in.head_dim = 64;
    in.query_heads = 4;
    in.context_tokens = 256.0;
    in.batch_size = 8;
    in.num_requests = 32;
    in.wall_gbs = 40.0;
    in.efficiency = 0.70;
    in.spec_tokens_pass = 1.0;
    in.accepted_fraction = 1.0;
    in.activation_bytes_per_step = 0.0;
    in.activation_bytes_per_token = 20000.0;
    // iGPU-assisted effective planning value within the 0.15-0.6 TFLOPS band.
    in.compute_gflops_available = 300.0;
    in.memory_limit_gb = 4.0;
    in.memory_safety_factor = 0.85;
    in.model_resident_bytes = 2100000.0;
    in.workspace_bytes = 200000.0;
    in.target_tok_s = 30000.0;
    return in;
}

AggregateBudgetResult evaluate_aggregate_budget(
    const AggregateBudgetInputs& in) {
    AggregateBudgetResult out;
    out.p_active_token = in.active_params;

    out.kv_model_token =
        static_cast<double>(in.layers) * 2.0 *
        static_cast<double>(in.kv_heads) *
        static_cast<double>(in.head_dim) * (in.kv_bits / 8.0);

    out.b_weights_step = in.active_params * (in.weight_bits / 8.0);
    out.b_kv_step = static_cast<double>(in.batch_size) * in.context_tokens *
                    out.kv_model_token;

    out.tokens_step = static_cast<double>(in.batch_size) *
                      in.spec_tokens_pass * in.accepted_fraction;
    if (out.tokens_step < 0.0) out.tokens_step = 0.0;
    out.b_act_step = in.activation_bytes_per_step > 0.0
                         ? in.activation_bytes_per_step
                         : in.activation_bytes_per_token * out.tokens_step;
    if (out.b_act_step < 0.0) out.b_act_step = 0.0;
    out.b_step = out.b_weights_step + out.b_kv_step + out.b_act_step;

    out.effective_gbs = in.wall_gbs * in.efficiency;
    if (out.b_step > 0.0 && out.effective_gbs > 0.0) {
        out.modeled_tok_per_s =
            (out.effective_gbs * 1.0e9 / out.b_step) * out.tokens_step;
    }
    out.kv_fraction = out.b_step > 0.0 ? out.b_kv_step / out.b_step : 0.0;

    out.flops_per_token =
        2.0 * in.active_params +
        4.0 * static_cast<double>(in.layers) *
            static_cast<double>(in.query_heads) *
            static_cast<double>(in.head_dim) * in.context_tokens;
    out.required_gflops = in.target_tok_s * out.flops_per_token / 1.0e9;
    if (out.required_gflops > 0.0) {
        out.compute_headroom =
            in.compute_gflops_available / out.required_gflops - 1.0;
    } else {
        out.compute_headroom =
            std::numeric_limits<double>::infinity();
    }

    const double safe_sf = std::min(std::max(in.memory_safety_factor, 0.0), 0.85);
    out.memory_limit_bytes = in.memory_limit_gb * 1024.0 * 1024.0 * 1024.0;
    out.working_set_bytes =
        in.model_resident_bytes +
        static_cast<double>(in.num_requests) * in.context_tokens *
            out.kv_model_token +
        in.workspace_bytes;

    out.passes_bandwidth = out.modeled_tok_per_s >= in.target_tok_s;
    out.passes_kv_share = out.kv_fraction <= 0.5;
    out.passes_compute = out.required_gflops > 0.0 &&
                         out.compute_headroom >= 0.10;
    out.passes_memory =
        out.memory_limit_bytes > 0.0 &&
        out.working_set_bytes <= out.memory_limit_bytes * safe_sf;
    out.passes_30k = out.passes_bandwidth && out.passes_kv_share &&
                     out.passes_compute && out.passes_memory;
    return out;
}

std::string AggregateBudgetResult::summary() const {
    std::ostringstream os;
    os.setf(std::ios::fixed);
    os << std::setprecision(2);
    os << "aggregate30k: ";
    os << (passes_30k ? "PASS" : "FAIL");
    os << " modeled_tok_s=" << modeled_tok_per_s;
    os << " bandwidth=" << (passes_bandwidth ? "pass" : "fail");
    os << " kv_fraction=" << (kv_fraction * 100.0) << "%("
       << (passes_kv_share ? "pass" : "fail") << ")";
    os << " required_gflops=" << required_gflops
       << " headroom=" << (compute_headroom * 100.0) << "%("
       << (passes_compute ? "pass" : "fail") << ")";
    os << " working_set_MB=" << (working_set_bytes / (1024.0 * 1024.0))
       << " memory=" << (passes_memory ? "pass" : "fail");
    os << " bytes_step=weights:" << b_weights_step
       << ",kv:" << b_kv_step << ",act:" << b_act_step;
    return os.str();
}

LatencySummary summarize_latencies(std::vector<uint64_t> samples_ms) {
    LatencySummary s;
    if (samples_ms.empty()) return s;
    std::sort(samples_ms.begin(), samples_ms.end());
    s.count = samples_ms.size();
    s.min_ms = samples_ms.front();
    s.max_ms = samples_ms.back();

    double sum = 0.0;
    for (uint64_t v : samples_ms) sum += static_cast<double>(v);
    s.mean_ms = sum / static_cast<double>(samples_ms.size());

    auto percentile = [&](double p) -> uint64_t {
        if (samples_ms.empty()) return 0;
        if (p <= 0.0) return samples_ms.front();
        if (p >= 100.0) return samples_ms.back();
        const double rank = (p / 100.0) * static_cast<double>(samples_ms.size());
        std::size_t idx = 0;
        if (rank <= 1.0) {
            idx = 0;
        } else {
            idx = static_cast<std::size_t>(std::ceil(rank)) - 1;
        }
        if (idx >= samples_ms.size()) idx = samples_ms.size() - 1;
        return samples_ms[idx];
    };
    s.p50_ms = percentile(50.0);
    s.p95_ms = percentile(95.0);
    s.p99_ms = percentile(99.0);
    return s;
}

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
