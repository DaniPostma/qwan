#include "bandwidth.hpp"

#include <algorithm>
#include <limits>

namespace qwan {
namespace runtime {
namespace earlyexit {

namespace {

uint64_t sat_add(uint64_t a, uint64_t b) {
    if (b > std::numeric_limits<uint64_t>::max() - a)
        return std::numeric_limits<uint64_t>::max();
    return a + b;
}

uint64_t sat_mul(uint64_t a, uint64_t b) {
    if (a == 0 || b == 0) return 0;
    if (a > std::numeric_limits<uint64_t>::max() / b)
        return std::numeric_limits<uint64_t>::max();
    return a * b;
}

}  // namespace

Status BandwidthModelConfig::validate() const {
    if (total_layers <= 0) return Status::InvalidArgument;
    if (!layer_bytes_override.empty() &&
        layer_bytes_override.size() != static_cast<std::size_t>(total_layers))
        return Status::InvalidArgument;
    return Status::Ok;
}

uint64_t BandwidthModelConfig::kv_bytes_per_layer_for(int num_kv_heads,
                                                      int head_dim, int b_kv,
                                                      int context_tokens) {
    if (num_kv_heads <= 0 || head_dim <= 0 || context_tokens < 0)
        return std::numeric_limits<uint64_t>::max();
    if (b_kv != 16 && b_kv != 8 && b_kv != 4)
        return std::numeric_limits<uint64_t>::max();
    uint64_t elems = sat_mul(static_cast<uint64_t>(num_kv_heads),
                             static_cast<uint64_t>(head_dim));
    // 2 for K and V.
    elems = sat_mul(elems, 2);
    elems = sat_mul(elems, static_cast<uint64_t>(context_tokens));
    uint64_t bits = sat_mul(elems, static_cast<uint64_t>(b_kv));
    return bits / 8;
}

double BandwidthReport::saved_fraction() const {
    if (baseline_bytes == 0) return 0.0;
    return static_cast<double>(saved_bytes) /
           static_cast<double>(baseline_bytes);
}

double BandwidthReport::bandwidth_saved_percent() const {
    return 100.0 * saved_fraction();
}

double BandwidthReport::average_weight_depth() const {
    if (steps == 0) return 0.0;
    return static_cast<double>(actual_weight_layer_executions) /
           static_cast<double>(steps);
}

double BandwidthReport::average_slot_depth() const {
    if (slots_total == 0) return 0.0;
    return static_cast<double>(actual_slot_layer_executions) /
           static_cast<double>(slots_total);
}

double BandwidthReport::effective_speedup() const {
    if (actual_bytes == 0) return 0.0;
    return static_cast<double>(baseline_bytes) /
           static_cast<double>(actual_bytes);
}

double BandwidthReport::baseline_per_token() const {
    if (tokens == 0) return 0.0;
    return static_cast<double>(baseline_bytes) /
           static_cast<double>(tokens);
}

double BandwidthReport::actual_per_token() const {
    if (tokens == 0) return 0.0;
    return static_cast<double>(actual_bytes) / static_cast<double>(tokens);
}

Status BandwidthAccountant::initialize(const BandwidthModelConfig& config) {
    Status st = config.validate();
    if (st != Status::Ok) return st;
    config_ = config;
    report_ = BandwidthReport{};
    report_.exit_layer_histogram.assign(
        static_cast<std::size_t>(config_.total_layers), 0);
    report_.layer_active_steps.assign(
        static_cast<std::size_t>(config_.total_layers), 0);
    initialized_ = true;
    return Status::Ok;
}

void BandwidthAccountant::reset() {
    const std::size_t layers =
        initialized_ ? static_cast<std::size_t>(config_.total_layers) : 0;
    report_ = BandwidthReport{};
    report_.exit_layer_histogram.assign(layers, 0);
    report_.layer_active_steps.assign(layers, 0);
}

Status BandwidthAccountant::compute_step(
    const std::vector<int>& exit_layers, uint64_t tokens_per_slot,
    ExitStepTraffic& out) const {
    if (!initialized_) return Status::InvalidState;
    if (exit_layers.empty()) return Status::InvalidArgument;

    out = ExitStepTraffic{};
    out.normalized_exit_layers.reserve(exit_layers.size());
    int max_exit = 0;
    uint64_t slot_layer_sum = 0;
    for (int exit_layer : exit_layers) {
        int l = exit_layer < 0 ? config_.total_layers - 1 : exit_layer;
        if (l < 0 || l >= config_.total_layers)
            return Status::OutOfRange;
        out.normalized_exit_layers.push_back(l);
        if (l > max_exit) max_exit = l;
        slot_layer_sum = sat_add(slot_layer_sum,
                                 static_cast<uint64_t>(l + 1));
    }
    out.max_exit_layer = max_exit;

    auto layer_bytes = [&](int layer) -> uint64_t {
        if (!config_.layer_bytes_override.empty()) {
            return config_.layer_bytes_override[
                static_cast<std::size_t>(layer)];
        }
        return config_.layer_bytes;
    };

    // Weights: one streaming pass, layers 0..max_exit plus lm_head/final norm.
    uint64_t weights = 0;
    if (config_.lm_head_always) weights = sat_add(weights, config_.lm_head_bytes);
    weights = sat_add(weights, config_.final_norm_bytes);
    for (int l = 0; l <= max_exit; ++l) {
        weights = sat_add(weights, layer_bytes(l));
    }
    out.weight_bytes = weights;

    if (config_.count_kv) {
        out.kv_bytes = sat_mul(config_.kv_bytes_per_layer, slot_layer_sum);
    } else {
        out.kv_bytes = 0;
    }
    out.activation_bytes = config_.activation_bytes;
    out.total_bytes = sat_add(sat_add(out.weight_bytes, out.kv_bytes),
                              out.activation_bytes);

    // Baseline: every slot executes all layers.
    uint64_t base_weights = 0;
    if (config_.lm_head_always) {
        base_weights = sat_add(base_weights, config_.lm_head_bytes);
    }
    base_weights = sat_add(base_weights, config_.final_norm_bytes);
    for (int l = 0; l < config_.total_layers; ++l) {
        base_weights = sat_add(base_weights, layer_bytes(l));
    }
    uint64_t base_kv = 0;
    if (config_.count_kv) {
        uint64_t base_slot_layers = sat_mul(
            static_cast<uint64_t>(config_.total_layers),
            static_cast<uint64_t>(exit_layers.size()));
        base_kv = sat_mul(config_.kv_bytes_per_layer, base_slot_layers);
    }
    out.baseline_total_bytes = sat_add(
        sat_add(base_weights, base_kv), config_.activation_bytes);
    out.tokens_generated =
        sat_mul(tokens_per_slot, static_cast<uint64_t>(exit_layers.size()));
    return Status::Ok;
}

Status BandwidthAccountant::compute_single(int exit_layer, uint64_t tokens,
                                           ExitStepTraffic& out) const {
    std::vector<int> layers(1, exit_layer);
    return compute_step(layers, tokens, out);
}

Status BandwidthAccountant::account_single(int exit_layer, uint64_t tokens) {
    std::vector<int> layers(1, exit_layer);
    return account_batch(layers, tokens, nullptr);
}

Status BandwidthAccountant::account_batch(
    const std::vector<int>& exit_layers, uint64_t tokens_per_slot,
    ExitStepTraffic* traffic_out) {
    if (!initialized_) return Status::InvalidState;
    ExitStepTraffic traffic;
    Status st = compute_step(exit_layers, tokens_per_slot, traffic);
    if (st != Status::Ok) return st;
    if (traffic_out != nullptr) *traffic_out = traffic;

    auto layer_bytes = [&](int layer) -> uint64_t {
        if (!config_.layer_bytes_override.empty()) {
            return config_.layer_bytes_override[
                static_cast<std::size_t>(layer)];
        }
        return config_.layer_bytes;
    };

    // Reconstruct baseline components (compute_step stores only the total).
    uint64_t base_weights = 0;
    if (config_.lm_head_always) {
        base_weights = sat_add(base_weights, config_.lm_head_bytes);
    }
    base_weights = sat_add(base_weights, config_.final_norm_bytes);
    for (int l = 0; l < config_.total_layers; ++l) {
        base_weights = sat_add(base_weights, layer_bytes(l));
    }
    uint64_t base_slot_layers = sat_mul(
        static_cast<uint64_t>(config_.total_layers),
        static_cast<uint64_t>(exit_layers.size()));
    uint64_t base_kv =
        config_.count_kv
            ? sat_mul(config_.kv_bytes_per_layer, base_slot_layers)
            : 0;

    uint64_t num_slots = static_cast<uint64_t>(exit_layers.size());
    report_.steps = sat_add(report_.steps, 1);
    report_.tokens = sat_add(report_.tokens, traffic.tokens_generated);
    report_.slots_total = sat_add(report_.slots_total, num_slots);

    report_.baseline_bytes =
        sat_add(report_.baseline_bytes, traffic.baseline_total_bytes);
    report_.actual_bytes = sat_add(report_.actual_bytes, traffic.total_bytes);
    if (traffic.baseline_total_bytes > traffic.total_bytes) {
        report_.saved_bytes = sat_add(
            report_.saved_bytes,
            traffic.baseline_total_bytes - traffic.total_bytes);
    }

    report_.baseline_weight_bytes =
        sat_add(report_.baseline_weight_bytes, base_weights);
    report_.actual_weight_bytes =
        sat_add(report_.actual_weight_bytes, traffic.weight_bytes);
    if (base_weights > traffic.weight_bytes) {
        report_.saved_weight_bytes = sat_add(
            report_.saved_weight_bytes, base_weights - traffic.weight_bytes);
    }

    report_.baseline_kv_bytes = sat_add(report_.baseline_kv_bytes, base_kv);
    report_.actual_kv_bytes =
        sat_add(report_.actual_kv_bytes, traffic.kv_bytes);
    if (base_kv > traffic.kv_bytes) {
        report_.saved_kv_bytes = sat_add(report_.saved_kv_bytes,
                                         base_kv - traffic.kv_bytes);
    }

    report_.baseline_activation_bytes =
        sat_add(report_.baseline_activation_bytes, config_.activation_bytes);
    report_.actual_activation_bytes =
        sat_add(report_.actual_activation_bytes, traffic.activation_bytes);

    const uint64_t depth_weights =
        static_cast<uint64_t>(traffic.max_exit_layer + 1);
    report_.actual_weight_layer_executions =
        sat_add(report_.actual_weight_layer_executions, depth_weights);
    report_.baseline_weight_layer_executions = sat_add(
        report_.baseline_weight_layer_executions,
        static_cast<uint64_t>(config_.total_layers));

    uint64_t slot_layers = 0;
    for (int l : traffic.normalized_exit_layers) {
        slot_layers = sat_add(slot_layers, static_cast<uint64_t>(l + 1));
        if (l >= 0 && l < static_cast<int>(report_.exit_layer_histogram.size())) {
            report_.exit_layer_histogram[static_cast<std::size_t>(l)] =
                sat_add(report_.exit_layer_histogram[
                            static_cast<std::size_t>(l)],
                        1);
        }
    }
    report_.actual_slot_layer_executions =
        sat_add(report_.actual_slot_layer_executions, slot_layers);
    report_.baseline_slot_layer_executions = sat_add(
        report_.baseline_slot_layer_executions, base_slot_layers);

    for (int l = 0; l <= traffic.max_exit_layer; ++l) {
        if (l >= 0 && l < static_cast<int>(report_.layer_active_steps.size())) {
            report_.layer_active_steps[static_cast<std::size_t>(l)] =
                sat_add(report_.layer_active_steps[static_cast<std::size_t>(l)],
                        1);
        }
    }
    return Status::Ok;
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
