// QWAN runtime sparsity/MoE: deterministic top-k router implementation.
#include "router.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

#include "../dense/matmul.hpp"

namespace qwan {
namespace sparse {
namespace {

Status read_logits_contiguous(const ConstTensorView& logits, int64_t& tokens,
                              int64_t& experts, std::vector<float>& buf,
                              const float*& out_ptr) {
    Status s = check_f32_rank(logits, 2, "router.logits");
    if (!s.ok()) return s;
    tokens = logits.shape[0];
    experts = logits.shape[1];
    if (tokens < 0 || experts < 0) {
        return invalid_argument("router.logits: negative dimension");
    }
    const int64_t n = tokens * experts;
    if (n == 0) {
        out_ptr = nullptr;
        return Status::success();
    }
    if (dense::is_contiguous(logits)) {
        out_ptr = logits.data_as<float>();
        return Status::success();
    }
    buf.resize(static_cast<size_t>(n));
    dense::copy_strided_to_contiguous_f32(logits, buf.data());
    out_ptr = buf.data();
    return Status::success();
}

Status copy_to_contiguous(const ConstTensorView& v, const char* name,
                          std::vector<float>& buf, const float*& out_ptr) {
    Status s = dense::check_view(v, name);
    if (!s.ok()) return s;
    s = dense::require_f32(v, name);
    if (!s.ok()) return s;
    const int64_t n = dense::numel(v.shape);
    if (n == 0) {
        out_ptr = nullptr;
        return Status::success();
    }
    if (dense::is_contiguous(v)) {
        out_ptr = v.data_as<float>();
        return Status::success();
    }
    buf.resize(static_cast<size_t>(n));
    dense::copy_strided_to_contiguous_f32(v, buf.data());
    out_ptr = buf.data();
    return Status::success();
}

inline bool view_present(const TensorView& v) {
    return v.data != nullptr && !v.shape.empty();
}

}  // namespace

Status generate_router_noise(int64_t num_tokens, int64_t num_experts,
                             float scale, uint64_t seed, float* out) {
    if (num_tokens < 0 || num_experts < 0) {
        return invalid_argument("generate_router_noise: negative dimension");
    }
    if (!std::isfinite(scale)) {
        return invalid_argument("generate_router_noise: non-finite scale");
    }
    if (num_tokens == 0 || num_experts == 0) return Status::success();
    if (out == nullptr) {
        return invalid_argument("generate_router_noise: null output");
    }
    for (int64_t t = 0; t < num_tokens; ++t) {
        for (int64_t e = 0; e < num_experts; ++e) {
            float z0 = 0.0f;
            float z1 = 0.0f;
            deterministic_normal_pair(static_cast<uint64_t>(t),
                                      static_cast<uint64_t>(e), seed, z0, z1);
            (void)z1;
            out[t * num_experts + e] = z0 * scale;
        }
    }
    return Status::success();
}

Status router_forward(const ConstTensorView& logits, const RouterConfig& cfg,
                      RouterOutput& out, const float* noise,
                      TensorView* noisy_logits_out) {
    if (cfg.num_experts <= 0) {
        return invalid_argument("router_forward: num_experts must be > 0");
    }
    if (cfg.top_k <= 0 || cfg.top_k > cfg.num_experts) {
        return invalid_argument("router_forward: top_k must be in [1, num_experts]");
    }
    if (!std::isfinite(cfg.temperature) || cfg.temperature <= 0.0f) {
        return invalid_argument("router_forward: temperature must be finite and > 0");
    }
    if (!std::isfinite(cfg.noise_scale)) {
        return invalid_argument("router_forward: noise_scale must be finite");
    }
    if (cfg.apply_capacity) {
        if (!std::isfinite(cfg.capacity_factor) || cfg.capacity_factor <= 0.0f) {
            return invalid_argument("router_forward: capacity_factor must be > 0");
        }
        if (cfg.min_capacity < 0) {
            return invalid_argument("router_forward: min_capacity must be >= 0");
        }
    }
    if (cfg.scoring != RoutingScore::Softmax &&
        cfg.scoring != RoutingScore::Sigmoid) {
        return invalid_argument("router_forward: unknown scoring mode");
    }
    if (cfg.overflow_policy != OverflowPolicy::Drop &&
        cfg.overflow_policy != OverflowPolicy::Residual) {
        return invalid_argument("router_forward: unknown overflow policy");
    }

    std::vector<float> logits_buf;
    const float* z = nullptr;
    int64_t tokens = 0;
    int64_t experts = 0;
    Status s = read_logits_contiguous(logits, tokens, experts, logits_buf, z);
    if (!s.ok()) return s;
    if (experts != cfg.num_experts) {
        return shape_mismatch("router_forward: logits expert dimension mismatch");
    }

    out = RouterOutput{};
    out.num_tokens = tokens;
    out.num_experts = experts;
    out.top_k = cfg.top_k;
    const int64_t total = tokens * experts;
    const int64_t assignments = tokens * cfg.top_k;
    out.expert_indices.assign(static_cast<size_t>(assignments), -1);
    out.gate_weights.assign(static_cast<size_t>(assignments), 0.0f);
    out.assignment_mask.assign(static_cast<size_t>(assignments), 0);
    out.token_has_drop.assign(static_cast<size_t>(tokens), 0);
    out.expert_counts.assign(static_cast<size_t>(experts), 0);
    out.expert_dropped.assign(static_cast<size_t>(experts), 0);
    out.scores.assign(static_cast<size_t>(total), 0.0f);

    if (tokens == 0) {
        out.capacity = 0;
        return Status::success();
    }

    // Validate or synthesize gating noise.
    std::vector<float> noise_buf;
    const float* noise_ptr = nullptr;
    if (cfg.noisy_gating) {
        if (noise != nullptr) {
            noise_buf.assign(noise, noise + total);
            if (!all_finite(noise_buf.data(), total)) {
                return invalid_argument("router_forward: non-finite gating noise");
            }
        } else {
            noise_buf.resize(static_cast<size_t>(total));
            s = generate_router_noise(tokens, experts, 1.0f, cfg.noise_seed,
                                      noise_buf.data());
            if (!s.ok()) return s;
        }
        noise_ptr = noise_buf.data();
    }

    std::vector<float> noisy_logits(static_cast<size_t>(total), 0.0f);
    for (int64_t i = 0; i < total; ++i) {
        const float add = noise_ptr ? noise_ptr[i] * cfg.noise_scale : 0.0f;
        noisy_logits[static_cast<size_t>(i)] = z[i] + add;
    }
    if (!all_finite(noisy_logits.data(), total)) {
        return invalid_argument("router_forward: non-finite logits/noise");
    }
    if (noisy_logits_out != nullptr) {
        Status os = check_f32_rank(*noisy_logits_out, 2, "router_forward.noisy_logits_out");
        if (!os.ok()) return os;
        if (noisy_logits_out->shape[0] != tokens ||
            noisy_logits_out->shape[1] != experts) {
            return shape_mismatch("router_forward: noisy_logits_out shape mismatch");
        }
        dense::copy_contiguous_to_strided_f32(noisy_logits.data(), *noisy_logits_out);
    }

    const float inv_temp = 1.0f / cfg.temperature;
    for (int64_t t = 0; t < tokens; ++t) {
        const float* row = noisy_logits.data() + t * experts;
        float* score_row = out.scores.data() + t * experts;
        if (cfg.scoring == RoutingScore::Softmax) {
            float max_v = row[0] * inv_temp;
            for (int64_t e = 1; e < experts; ++e) {
                const float v = row[e] * inv_temp;
                if (v > max_v) max_v = v;
            }
            double sum = 0.0;
            for (int64_t e = 0; e < experts; ++e) {
                const float ex = std::exp(row[e] * inv_temp - max_v);
                score_row[e] = ex;
                sum += static_cast<double>(ex);
            }
            const double inv_sum = sum > 0.0 ? 1.0 / sum : 0.0;
            for (int64_t e = 0; e < experts; ++e) {
                score_row[e] = static_cast<float>(
                    static_cast<double>(score_row[e]) * inv_sum);
            }
        } else {
            for (int64_t e = 0; e < experts; ++e) {
                const float v = row[e] * inv_temp;
                // Numerically stable logistic.
                float sig = 0.0f;
                if (v >= 0.0f) {
                    const float ez = std::exp(-v);
                    sig = 1.0f / (1.0f + ez);
                } else {
                    const float ez = std::exp(v);
                    sig = ez / (1.0f + ez);
                }
                score_row[e] = sig;
            }
        }
    }

    // Capacity calculation.
    int64_t capacity = 0;
    if (cfg.apply_capacity) {
        const double ideal = static_cast<double>(tokens) *
                             static_cast<double>(cfg.top_k) /
                             static_cast<double>(experts) *
                             static_cast<double>(cfg.capacity_factor);
        if (ideal >= static_cast<double>(std::numeric_limits<int64_t>::max())) {
            return invalid_argument("router_forward: capacity overflow");
        }
        capacity = static_cast<int64_t>(std::ceil(ideal));
        if (capacity < cfg.min_capacity) capacity = cfg.min_capacity;
        if (capacity < 1 && assignments > 0) capacity = 1;
        if (capacity > assignments) capacity = assignments;
    }
    out.capacity = capacity;

    // Top-k selection with deterministic lower-expert-index tie-breaking.
    std::vector<int32_t> selected(static_cast<size_t>(cfg.top_k), -1);
    for (int64_t t = 0; t < tokens; ++t) {
        const float* score_row = out.scores.data() + t * experts;
        std::fill(selected.begin(), selected.end(), -1);
        for (int64_t k = 0; k < cfg.top_k; ++k) {
            int32_t best = -1;
            float best_score = 0.0f;
            for (int64_t e = 0; e < experts; ++e) {
                bool used = false;
                for (int64_t j = 0; j < k; ++j) {
                    if (selected[static_cast<size_t>(j)] == e) {
                        used = true;
                        break;
                    }
                }
                if (used) continue;
                const float sc = score_row[e];
                // Strict > keeps the lower index on exact ties.
                if (best < 0 || sc > best_score) {
                    best = static_cast<int32_t>(e);
                    best_score = sc;
                }
            }
            selected[static_cast<size_t>(k)] = best;
        }

        float raw_sum = 0.0f;
        for (int64_t k = 0; k < cfg.top_k; ++k) {
            const int32_t e = selected[static_cast<size_t>(k)];
            if (e >= 0) raw_sum += score_row[e];
        }
        const bool norm = cfg.normalize_gates && raw_sum > 0.0f &&
                          std::isfinite(raw_sum);
        const float inv_raw_sum = norm ? (1.0f / raw_sum)
                                       : (1.0f / static_cast<float>(cfg.top_k));

        for (int64_t k = 0; k < cfg.top_k; ++k) {
            const int32_t e = selected[static_cast<size_t>(k)];
            if (e < 0) return invalid_argument("router_forward: selection failed");
            const int64_t slot = t * cfg.top_k + k;
            out.expert_indices[static_cast<size_t>(slot)] = e;
            float gate = norm ? score_row[e] * inv_raw_sum
                              : (cfg.normalize_gates ? inv_raw_sum : score_row[e]);
            if (!std::isfinite(gate)) gate = 0.0f;

            bool accepted = true;
            if (cfg.apply_capacity &&
                out.expert_counts[static_cast<size_t>(e)] >= capacity) {
                accepted = false;
            }
            if (accepted) {
                out.assignment_mask[static_cast<size_t>(slot)] = 1;
                out.expert_counts[static_cast<size_t>(e)] += 1;
                out.gate_weights[static_cast<size_t>(slot)] = gate;
            } else {
                out.assignment_mask[static_cast<size_t>(slot)] = 0;
                out.token_has_drop[static_cast<size_t>(t)] = 1;
                out.expert_dropped[static_cast<size_t>(e)] += 1;
                out.gate_weights[static_cast<size_t>(slot)] =
                    cfg.overflow_policy == OverflowPolicy::Residual ? gate : 0.0f;
            }
        }
    }
    return Status::success();
}

Status router_backward(const ConstTensorView& logits,
                       const RouterOutput& routing, const RouterConfig& cfg,
                       const ConstTensorView& grad_gate_weights,
                       const TensorView& grad_logits, TensorView* grad_noise) {
    if (cfg.num_experts <= 0 || cfg.top_k <= 0 ||
        cfg.top_k > cfg.num_experts) {
        return invalid_argument("router_backward: invalid config");
    }
    if (!std::isfinite(cfg.temperature) || cfg.temperature <= 0.0f) {
        return invalid_argument("router_backward: invalid temperature");
    }
    std::vector<float> logits_buf;
    const float* z = nullptr;
    int64_t tokens = 0;
    int64_t experts = 0;
    Status s = read_logits_contiguous(logits, tokens, experts, logits_buf, z);
    if (!s.ok()) return s;
    (void)z;
    if (tokens != routing.num_tokens || experts != routing.num_experts ||
        routing.top_k != cfg.top_k) {
        return shape_mismatch("router_backward: routing output shape mismatch");
    }
    if (experts != cfg.num_experts) {
        return shape_mismatch("router_backward: expert dimension mismatch");
    }

    std::vector<float> gg_buf;
    const float* gg_ptr = nullptr;
    s = copy_to_contiguous(grad_gate_weights, "router_backward.grad_gate_weights",
                           gg_buf, gg_ptr);
    if (!s.ok()) return s;
    if (grad_gate_weights.shape.size() != 2 ||
        grad_gate_weights.shape[0] != tokens ||
        grad_gate_weights.shape[1] != cfg.top_k) {
        return shape_mismatch("router_backward: grad_gate_weights must be [T, K]");
    }

    s = check_f32_rank(grad_logits, 2, "router_backward.grad_logits");
    if (!s.ok()) return s;
    if (grad_logits.shape[0] != tokens ||
        grad_logits.shape[1] != experts) {
        return shape_mismatch("router_backward: grad_logits shape mismatch");
    }
    if (grad_noise != nullptr) {
        s = check_f32_rank(*grad_noise, 2, "router_backward.grad_noise");
        if (!s.ok()) return s;
        if (grad_noise->shape[0] != tokens ||
            grad_noise->shape[1] != experts) {
            return shape_mismatch("router_backward: grad_noise shape mismatch");
        }
    }

    const int64_t total = tokens * experts;
    std::vector<float> grad_logits_contig(static_cast<size_t>(total), 0.0f);
    if (tokens == 0) {
        dense::copy_contiguous_to_strided_f32(grad_logits_contig.data(),
                                              grad_logits);
        if (grad_noise != nullptr) {
            dense::copy_contiguous_to_strided_f32(grad_logits_contig.data(),
                                                  *grad_noise);
        }
        return Status::success();
    }

    const float inv_temp = 1.0f / cfg.temperature;
    for (int64_t t = 0; t < tokens; ++t) {
        const int64_t row_off = t * experts;
        const float* score_row = routing.scores.data() + row_off;
        const int64_t slot_off = t * cfg.top_k;

        // Reconstruct raw selected scores and normalization denominator.
        std::vector<float> raw_g(static_cast<size_t>(cfg.top_k), 0.0f);
        std::vector<float> gate(static_cast<size_t>(cfg.top_k), 0.0f);
        std::vector<float> grad_gate(static_cast<size_t>(cfg.top_k), 0.0f);
        float raw_sum = 0.0f;
        for (int64_t k = 0; k < cfg.top_k; ++k) {
            const int32_t e =
                routing.expert_indices[static_cast<size_t>(slot_off + k)];
            if (e < 0 || e >= experts) {
                return out_of_bounds("router_backward: invalid expert index");
            }
            raw_g[static_cast<size_t>(k)] = score_row[e];
            raw_sum += score_row[e];
            float gw = gg_ptr ? gg_ptr[slot_off + k] : 0.0f;
            const bool drop_mask =
                routing.assignment_mask[static_cast<size_t>(slot_off + k)] == 0;
            if (drop_mask && cfg.overflow_policy == OverflowPolicy::Drop) {
                gw = 0.0f;
            }
            grad_gate[static_cast<size_t>(k)] = gw;
        }
        const bool norm = cfg.normalize_gates && raw_sum > 0.0f &&
                          std::isfinite(raw_sum);
        const float inv_sum = norm ? (1.0f / raw_sum)
                                   : (1.0f / static_cast<float>(cfg.top_k));
        for (int64_t k = 0; k < cfg.top_k; ++k) {
            gate[static_cast<size_t>(k)] =
                norm ? raw_g[static_cast<size_t>(k)] * inv_sum
                     : (cfg.normalize_gates ? inv_sum
                                            : raw_g[static_cast<size_t>(k)]);
        }

        std::vector<float> grad_raw(static_cast<size_t>(cfg.top_k), 0.0f);
        if (norm) {
            float dot = 0.0f;
            for (int64_t k = 0; k < cfg.top_k; ++k) {
                dot += grad_gate[static_cast<size_t>(k)] *
                       gate[static_cast<size_t>(k)];
            }
            for (int64_t k = 0; k < cfg.top_k; ++k) {
                grad_raw[static_cast<size_t>(k)] =
                    (grad_gate[static_cast<size_t>(k)] - dot) * inv_sum;
            }
        } else if (cfg.normalize_gates) {
            // Degenerate fallback gates are uniform constants (1/top_k), so
            // they have zero derivative with respect to the raw scores.
            std::fill(grad_raw.begin(), grad_raw.end(), 0.0f);
        } else {
            for (int64_t k = 0; k < cfg.top_k; ++k) {
                grad_raw[static_cast<size_t>(k)] =
                    grad_gate[static_cast<size_t>(k)];
            }
        }

        // Accumulate dL/dscores for the selected experts.
        std::vector<float> grad_score(static_cast<size_t>(experts), 0.0f);
        for (int64_t k = 0; k < cfg.top_k; ++k) {
            const int32_t e =
                routing.expert_indices[static_cast<size_t>(slot_off + k)];
            grad_score[static_cast<size_t>(e)] += grad_raw[static_cast<size_t>(k)];
        }

        if (cfg.scoring == RoutingScore::Softmax) {
            float dot = 0.0f;
            for (int64_t e = 0; e < experts; ++e) {
                dot += score_row[e] * grad_score[static_cast<size_t>(e)];
            }
            for (int64_t e = 0; e < experts; ++e) {
                const float dz_eff =
                    score_row[e] * (grad_score[static_cast<size_t>(e)] - dot);
                grad_logits_contig[static_cast<size_t>(row_off + e)] =
                    dz_eff * inv_temp;
            }
        } else {
            for (int64_t e = 0; e < experts; ++e) {
                const float p = score_row[e];
                const float dz_eff =
                    grad_score[static_cast<size_t>(e)] * p * (1.0f - p);
                grad_logits_contig[static_cast<size_t>(row_off + e)] =
                    dz_eff * inv_temp;
            }
        }
    }

    dense::copy_contiguous_to_strided_f32(grad_logits_contig.data(), grad_logits);
    if (grad_noise != nullptr) {
        std::vector<float> gn(static_cast<size_t>(total), 0.0f);
        if (cfg.noisy_gating) {
            for (int64_t i = 0; i < total; ++i) {
                gn[static_cast<size_t>(i)] =
                    grad_logits_contig[static_cast<size_t>(i)] *
                    cfg.noise_scale;
            }
        }
        dense::copy_contiguous_to_strided_f32(gn.data(), *grad_noise);
    }
    return Status::success();
}

Status router_logits_forward(const ConstTensorView& input,
                             const ConstTensorView& weight,
                             const float* bias, const TensorView& logits,
                             int num_threads) {
    Status s = check_f32_rank(input, 2, "router_logits_forward.input");
    if (!s.ok()) return s;
    s = check_f32_rank(weight, 2, "router_logits_forward.weight");
    if (!s.ok()) return s;
    s = check_f32_rank(logits, 2, "router_logits_forward.logits");
    if (!s.ok()) return s;
    const int64_t tokens = input.shape[0];
    const int64_t hidden = input.shape[1];
    const int64_t experts = weight.shape[0];
    if (weight.shape[1] != hidden) {
        return shape_mismatch("router_logits_forward: hidden mismatch");
    }
    if (logits.shape[0] != tokens || logits.shape[1] != experts) {
        return shape_mismatch("router_logits_forward: logits shape mismatch");
    }
    if (tokens == 0 || experts == 0 || hidden == 0) {
        // Zero hidden still has a well-defined bias-only result.
        if (tokens == 0 || experts == 0) return Status::success();
    }
    if (hidden > 0) {
        dense::GemmOptions opts;
        opts.transpose_b = true;
        opts.num_threads = num_threads;
        s = dense::gemm(input, weight, logits, opts);
        if (!s.ok()) return s;
    } else {
        // Zero-initialize logits via strided offsets.
        const int64_t n = dense::numel(logits.shape);
        for (int64_t i = 0; i < n; ++i) {
            const int64_t off = dense::unravel_offset(i, logits.shape,
                                                      logits.strides);
            logits.data_as<float>()[off] = 0.0f;
        }
    }
    if (bias != nullptr) {
        for (int64_t t = 0; t < tokens; ++t) {
            for (int64_t e = 0; e < experts; ++e) {
                const int64_t off = t * logits.strides[0] +
                                    e * logits.strides[1];
                logits.data_as<float>()[off] += bias[e];
            }
        }
    }
    return Status::success();
}

Status router_parameter_grads(const ConstTensorView& input,
                              const ConstTensorView& weight,
                              const ConstTensorView& grad_logits,
                              const TensorView& grad_weight,
                              TensorView* grad_bias, TensorView* grad_input,
                              int num_threads) {
    (void)num_threads;
    Status s = check_f32_rank(input, 2, "router_parameter_grads.input");
    if (!s.ok()) return s;
    s = check_f32_rank(weight, 2, "router_parameter_grads.weight");
    if (!s.ok()) return s;
    s = check_f32_rank(grad_logits, 2, "router_parameter_grads.grad_logits");
    if (!s.ok()) return s;
    const int64_t tokens = input.shape[0];
    const int64_t hidden = input.shape[1];
    const int64_t experts = weight.shape[0];
    if (weight.shape[1] != hidden || grad_logits.shape[0] != tokens ||
        grad_logits.shape[1] != experts) {
        return shape_mismatch("router_parameter_grads: shape mismatch");
    }
    const float* x = input.data_as<float>();
    const float* w = weight.data_as<float>();
    const float* gl = grad_logits.data_as<float>();
    const Strides& xs = input.strides;
    const Strides& ws = weight.strides;
    const Strides& gls = grad_logits.strides;

    if (view_present(grad_weight)) {
        s = check_f32_rank(grad_weight, 2, "router_parameter_grads.grad_weight");
        if (!s.ok()) return s;
        if (grad_weight.shape[0] != experts ||
            grad_weight.shape[1] != hidden) {
            return shape_mismatch("router_parameter_grads: grad_weight shape");
        }
        float* gw = grad_weight.data_as<float>();
        const Strides& gws = grad_weight.strides;
        for (int64_t e = 0; e < experts; ++e) {
            for (int64_t h = 0; h < hidden; ++h) {
                double acc = 0.0;
                for (int64_t t = 0; t < tokens; ++t) {
                    const float glv = gl[t * gls[0] + e * gls[1]];
                    const float xv = x[t * xs[0] + h * xs[1]];
                    acc += static_cast<double>(glv) * static_cast<double>(xv);
                }
                gw[e * gws[0] + h * gws[1]] = static_cast<float>(acc);
            }
        }
    }

    if (grad_bias != nullptr && view_present(*grad_bias)) {
        if (grad_bias->shape.size() != 1 ||
            grad_bias->shape[0] != experts) {
            return shape_mismatch("router_parameter_grads: grad_bias shape");
        }
        float* gb = grad_bias->data_as<float>();
        for (int64_t e = 0; e < experts; ++e) {
            double acc = 0.0;
            for (int64_t t = 0; t < tokens; ++t) {
                acc += static_cast<double>(gl[t * gls[0] + e * gls[1]]);
            }
            gb[e * grad_bias->strides[0]] = static_cast<float>(acc);
        }
    }

    if (grad_input != nullptr && view_present(*grad_input)) {
        if (grad_input->shape.size() != 2 ||
            grad_input->shape[0] != tokens ||
            grad_input->shape[1] != hidden) {
            return shape_mismatch("router_parameter_grads: grad_input shape");
        }
        float* gx = grad_input->data_as<float>();
        const Strides& gxs = grad_input->strides;
        for (int64_t t = 0; t < tokens; ++t) {
            for (int64_t h = 0; h < hidden; ++h) {
                double acc = 0.0;
                for (int64_t e = 0; e < experts; ++e) {
                    const float glv = gl[t * gls[0] + e * gls[1]];
                    const float wv = w[e * ws[0] + h * ws[1]];
                    acc += static_cast<double>(glv) * static_cast<double>(wv);
                }
                gx[t * gxs[0] + h * gxs[1]] = static_cast<float>(acc);
            }
        }
    }
    return Status::success();
}

}  // namespace sparse
}  // namespace qwan
