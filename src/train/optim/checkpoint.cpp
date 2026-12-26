#include "checkpoint.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan::train::optim {

namespace {

uint64_t bytes_per_activation(std::size_t width) {
    return static_cast<uint64_t>(width) * static_cast<uint64_t>(sizeof(float));
}

}  // namespace

CheckpointPlan build_checkpoint_plan(std::size_t num_layers,
                                     uint64_t activation_bytes_hint,
                                     const CheckpointConfig& cfg) {
    CheckpointPlan plan;
    if (num_layers == 0) {
        plan.valid = true;
        plan.within_memory_budget = true;
        return plan;
    }
    if (activation_bytes_hint == 0) {
        activation_bytes_hint = 1;
    }
    const std::size_t max_seg = std::min<std::size_t>(num_layers, std::max<uint32_t>(1, 1000000));
    const uint32_t cap_segments = cfg.max_segments == 0 ? static_cast<uint32_t>(num_layers)
                                                        : cfg.max_segments;

    auto evaluate = [&](std::size_t seg) -> uint64_t {
        if (seg == 0) {
            seg = 1;
        }
        const uint64_t nseg =
            (static_cast<uint64_t>(num_layers) + static_cast<uint64_t>(seg) - 1) /
            static_cast<uint64_t>(seg);
        // Saved boundary activations: one per segment (input to each segment),
        // plus working buffers for two activation vectors per layer while
        // recomputing one segment.
        const uint64_t saved = nseg * activation_bytes_hint;
        const uint64_t working = 2ULL * static_cast<uint64_t>(seg) * activation_bytes_hint;
        return saved + working;
    };

    std::size_t chosen = 0;
    if (cfg.segment_size > 0) {
        chosen = cfg.segment_size;
    } else if (cfg.memory_budget_bytes > 0) {
        // Pick segment size minimizing peak memory subject to segment cap.
        uint64_t best_peak = std::numeric_limits<uint64_t>::max();
        for (std::size_t seg = 1; seg <= max_seg; ++seg) {
            const uint64_t nseg =
                (static_cast<uint64_t>(num_layers) + static_cast<uint64_t>(seg) - 1) /
                static_cast<uint64_t>(seg);
            if (nseg > cap_segments) {
                continue;
            }
            const uint64_t peak = evaluate(seg);
            if (peak < best_peak) {
                best_peak = peak;
                chosen = seg;
            }
        }
        if (chosen == 0) {
            chosen = 1;
        }
    } else {
        // Classic sqrt heuristic: sqrt(n) layers per segment.
        chosen = static_cast<std::size_t>(std::sqrt(static_cast<double>(num_layers)));
        if (chosen < 1) {
            chosen = 1;
        }
        if (chosen > num_layers) {
            chosen = num_layers;
        }
    }
    if (chosen < 1) {
        chosen = 1;
    }
    if (chosen > num_layers) {
        chosen = num_layers;
    }
    const uint64_t nseg =
        (static_cast<uint64_t>(num_layers) + static_cast<uint64_t>(chosen) - 1) /
        static_cast<uint64_t>(chosen);
    if (nseg > cap_segments && cap_segments > 0) {
        // Increase segment size just enough to honor segment cap.
        const uint64_t needed =
            (static_cast<uint64_t>(num_layers) + static_cast<uint64_t>(cap_segments) - 1) /
            static_cast<uint64_t>(cap_segments);
        chosen = static_cast<std::size_t>(std::max<uint64_t>(chosen, needed));
        if (chosen > num_layers) {
            chosen = num_layers;
        }
    }

    for (std::size_t begin = 0; begin < num_layers; begin += chosen) {
        const std::size_t end = std::min(num_layers, begin + chosen);
        plan.segments.emplace_back(static_cast<uint32_t>(begin), static_cast<uint32_t>(end));
    }
    plan.segment_size = static_cast<uint32_t>(chosen);
    plan.num_segments = static_cast<uint32_t>(plan.segments.size());
    plan.estimated_saved_bytes =
        static_cast<uint64_t>(plan.num_segments) * activation_bytes_hint;
    const uint64_t working =
        2ULL * static_cast<uint64_t>(chosen) * activation_bytes_hint;
    plan.estimated_peak_bytes = plan.estimated_saved_bytes + working;
    plan.recompute_layer_forwards = static_cast<uint64_t>(num_layers);
    plan.within_memory_budget = (cfg.memory_budget_bytes == 0) ||
                                (plan.estimated_peak_bytes <= cfg.memory_budget_bytes);
    plan.valid = true;
    return plan;
}

bool run_checkpointed_forward_backward(std::size_t num_layers, const CheckpointConfig& cfg,
                                       const LayerForwardFn& forward,
                                       const LayerBackwardFn& backward,
                                       const std::vector<float>& input,
                                       const std::vector<float>& grad_output,
                                       std::vector<float>& grad_input,
                                       std::vector<float>* final_output,
                                       CheckpointStats* stats) {
    CheckpointStats out;
    out.num_layers = static_cast<uint32_t>(num_layers);
    if (num_layers == 0) {
        grad_input = grad_output;
        if (final_output) {
            *final_output = input;
        }
        out.ok = true;
        if (stats) {
            *stats = out;
        }
        return true;
    }
    if (!forward || !backward) {
        out.ok = false;
        if (stats) {
            *stats = out;
        }
        return false;
    }

    const uint64_t hint = bytes_per_activation(input.size());
    const CheckpointPlan plan = build_checkpoint_plan(num_layers, hint, cfg);
    if (!plan.valid || plan.segments.empty()) {
        out.ok = false;
        if (stats) {
            *stats = out;
        }
        return false;
    }
    out.num_segments = plan.num_segments;
    out.saved_bytes = plan.estimated_saved_bytes;
    out.peak_bytes_estimate = plan.estimated_peak_bytes;

    // Forward: save only segment boundary inputs.
    std::vector<std::vector<float>> boundaries(plan.num_segments);
    std::vector<float> x = input;
    for (std::size_t s = 0; s < plan.segments.size(); ++s) {
        boundaries[s] = x;
        const uint32_t begin = plan.segments[s].first;
        const uint32_t end = plan.segments[s].second;
        for (uint32_t layer = begin; layer < end; ++layer) {
            std::vector<float> y;
            if (!forward(static_cast<std::size_t>(layer), x, y)) {
                out.ok = false;
                if (stats) {
                    *stats = out;
                }
                return false;
            }
            ++out.layer_forwards;
            x.swap(y);
        }
    }
    std::vector<float> output = x;
    if (final_output) {
        *final_output = output;
    }
    if (grad_output.size() != output.size() && !grad_output.empty()) {
        // Allow logits-sized grad_output mismatch only when output is empty.
        if (!output.empty()) {
            out.ok = false;
            if (stats) {
                *stats = out;
            }
            return false;
        }
    }

    // Backward: walk segments in reverse, recomputing intra-segment activations.
    std::vector<float> gy = grad_output;
    if (gy.empty() && !output.empty()) {
        gy.assign(output.size(), 0.0f);
    }
    for (std::size_t s = plan.segments.size(); s > 0; --s) {
        const std::size_t si = s - 1;
        const uint32_t begin = plan.segments[si].first;
        const uint32_t end = plan.segments[si].second;
        const std::size_t len = static_cast<std::size_t>(end - begin);
        std::vector<std::vector<float>> xs(len);
        std::vector<std::vector<float>> ys(len);
        xs[0] = boundaries[si];
        for (std::size_t k = 0; k < len; ++k) {
            const std::size_t layer = static_cast<std::size_t>(begin) + k;
            if (!forward(layer, xs[k], ys[k])) {
                out.ok = false;
                if (stats) {
                    *stats = out;
                }
                return false;
            }
            ++out.layer_forwards;
            ++out.recomputed_forwards;
            if (k + 1 < len) {
                xs[k + 1] = ys[k];
            }
        }
        if (!ys.empty() && gy.size() != ys.back().size()) {
            if (ys.back().empty()) {
                gy.assign(0, 0.0f);
            } else {
                out.ok = false;
                if (stats) {
                    *stats = out;
                }
                return false;
            }
        }
        for (std::size_t k = len; k > 0; --k) {
            const std::size_t kk = k - 1;
            const std::size_t layer = static_cast<std::size_t>(begin) + kk;
            std::vector<float> gx;
            if (!backward(layer, xs[kk], ys[kk], gy, gx)) {
                out.ok = false;
                if (stats) {
                    *stats = out;
                }
                return false;
            }
            ++out.layer_backwards;
            gy.swap(gx);
        }
    }
    grad_input = gy;
    out.ok = true;
    if (stats) {
        *stats = out;
    }
    return true;
}

CheckpointDecision choose_checkpoint_config(std::size_t num_layers,
                                           uint64_t activation_bytes_hint,
                                           const CheckpointConfig& cfg) {
    CheckpointDecision d;
    d.plan = build_checkpoint_plan(num_layers, activation_bytes_hint, cfg);
    const uint64_t full_bytes =
        static_cast<uint64_t>(num_layers) * std::max<uint64_t>(1, activation_bytes_hint) *
        (num_layers > 0 ? 2ULL : 1ULL);
    if (d.plan.estimated_peak_bytes > 0 && full_bytes > 0) {
        d.memory_reduction_vs_full =
            static_cast<double>(full_bytes) / static_cast<double>(d.plan.estimated_peak_bytes);
    }
    return d;
}

}  // namespace qwan::train::optim
