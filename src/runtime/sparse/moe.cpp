// QWAN runtime sparsity/MoE: complete mixture-of-experts layer.
#include "moe.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <string>

#include "../dense/matmul.hpp"

namespace qwan {
namespace sparse {
namespace {

float sigmoid_stable(float x) {
    if (x >= 0.0f) {
        const float e = std::exp(-x);
        return 1.0f / (1.0f + e);
    }
    const float e = std::exp(x);
    return e / (1.0f + e);
}

Status run_gemm_nt(const float* a, int64_t m, const float* b, int64_t n,
                   int64_t k, float* c, int num_threads) {
    if (m < 0 || n < 0 || k < 0) {
        return invalid_argument("moe: negative GEMM dimension");
    }
    if (m == 0 || n == 0) return Status::success();
    if (c == nullptr) return invalid_argument("moe: null GEMM output");
    if (k == 0) {
        const int64_t count = m * n;
        for (int64_t i = 0; i < count; ++i) c[i] = 0.0f;
        return Status::success();
    }
    if (a == nullptr || b == nullptr) {
        return invalid_argument("moe: null GEMM input");
    }
    dense::GemmOptions opts;
    opts.alpha = 1.0f;
    opts.beta = 0.0f;
    opts.transpose_a = false;
    opts.transpose_b = true;
    opts.num_threads = num_threads;
    opts.allow_fast_path = true;
    const ConstTensorView av = dense::make_f32_view(a, Shape{m, k});
    const ConstTensorView bv = dense::make_f32_view(b, Shape{n, k});
    const TensorView cv = dense::make_f32_view(c, Shape{m, n});
    return dense::gemm(av, bv, cv, opts);
}

void add_bias_rows(float* mat, int64_t m, int64_t n, const float* bias) {
    if (bias == nullptr) return;
    for (int64_t r = 0; r < m; ++r) {
        float* row = mat + r * n;
        for (int64_t j = 0; j < n; ++j) row[j] += bias[j];
    }
}

Status check_linear(const LinearParams& lp, int64_t out, int64_t in,
                    const char* name) {
    if (lp.out_features != out || lp.in_features != in) {
        return shape_mismatch(std::string(name) + ": matrix shape mismatch");
    }
    if (out > 0 && in > 0 && lp.weight == nullptr) {
        return invalid_argument(std::string(name) + ": null weight");
    }
    return Status::success();
}

Status validate_expert(const ExpertParams& ep, const MoeConfig& cfg,
                       const char* name) {
    const int64_t h = cfg.hidden_size;
    const int64_t i = cfg.intermediate_size;
    Status s = check_linear(ep.gate, i, h, (std::string(name) + ".gate").c_str());
    if (!s.ok()) return s;
    if (cfg.gated_mlp) {
        s = check_linear(ep.up, i, h, (std::string(name) + ".up").c_str());
        if (!s.ok()) return s;
    }
    s = check_linear(ep.down, h, i, (std::string(name) + ".down").c_str());
    return s;
}

Status apply_expert(const float* x, int64_t tokens, const ExpertParams& ep,
                    const MoeConfig& cfg, int num_threads,
                    std::vector<float>& out) {
    const int64_t h = cfg.hidden_size;
    const int64_t inter = cfg.intermediate_size;
    out.assign(static_cast<size_t>(tokens * h), 0.0f);
    if (tokens == 0) return Status::success();

    std::vector<float> gate_pre(static_cast<size_t>(tokens * inter), 0.0f);
    Status s = run_gemm_nt(x, tokens, ep.gate.weight, inter, h,
                           gate_pre.data(), num_threads);
    if (!s.ok()) return s;
    add_bias_rows(gate_pre.data(), tokens, inter, ep.gate.bias);

    std::vector<float> hidden(static_cast<size_t>(tokens * inter), 0.0f);
    if (cfg.gated_mlp) {
        std::vector<float> up_pre(static_cast<size_t>(tokens * inter), 0.0f);
        s = run_gemm_nt(x, tokens, ep.up.weight, inter, h, up_pre.data(),
                        num_threads);
        if (!s.ok()) return s;
        add_bias_rows(up_pre.data(), tokens, inter, ep.up.bias);
        for (int64_t idx = 0; idx < tokens * inter; ++idx) {
            hidden[static_cast<size_t>(idx)] =
                mlp_activation_forward(gate_pre[static_cast<size_t>(idx)],
                                       cfg.activation) *
                up_pre[static_cast<size_t>(idx)];
        }
    } else {
        for (int64_t idx = 0; idx < tokens * inter; ++idx) {
            hidden[static_cast<size_t>(idx)] =
                mlp_activation_forward(gate_pre[static_cast<size_t>(idx)],
                                       cfg.activation);
        }
    }

    s = run_gemm_nt(hidden.data(), tokens, ep.down.weight, h, inter,
                    out.data(), num_threads);
    if (!s.ok()) return s;
    add_bias_rows(out.data(), tokens, h, ep.down.bias);
    return Status::success();
}

Status token_shape(const ConstTensorView& v, int64_t& tokens, int64_t& hidden,
                   const char* name) {
    Status s = dense::check_view(v, name);
    if (!s.ok()) return s;
    s = dense::require_f32(v, name);
    if (!s.ok()) return s;
    if (v.shape.size() < 2) {
        return invalid_argument(std::string(name) + ": expected rank >= 2");
    }
    for (int64_t d : v.shape) {
        if (d < 0) {
            return invalid_argument(std::string(name) + ": negative dimension");
        }
    }
    hidden = v.shape.back();
    if (hidden <= 0) {
        return invalid_argument(std::string(name) + ": hidden dimension must be > 0");
    }
    int64_t t = 1;
    for (size_t i = 0; i + 1 < v.shape.size(); ++i) {
        const int64_t d = v.shape[i];
        if (d != 0 && t > std::numeric_limits<int64_t>::max() / d) {
            return invalid_argument(std::string(name) + ": token count overflow");
        }
        t *= d;
    }
    tokens = t;
    return Status::success();
}

Status validate_moe_weights(const MoeWeights& weights, const MoeConfig& cfg) {
    if (cfg.hidden_size <= 0 || cfg.intermediate_size <= 0) {
        return invalid_argument("moe: hidden_size/intermediate_size must be > 0");
    }
    const int64_t e = cfg.router.num_experts;
    if (e <= 0) {
        return invalid_argument("moe: num_experts must be > 0");
    }
    if (cfg.router.top_k <= 0 || cfg.router.top_k > e) {
        return invalid_argument("moe: top_k must be in [1, num_experts]");
    }
    if (cfg.num_shared_experts < 0) {
        return invalid_argument("moe: negative num_shared_experts");
    }
    if (weights.experts == nullptr) {
        return invalid_argument("moe: null expert weight array");
    }
    if (weights.router_weight == nullptr) {
        return invalid_argument("moe: null router weight");
    }
    if (cfg.num_shared_experts > 0 && weights.shared == nullptr) {
        return invalid_argument("moe: null shared expert weights");
    }
    for (int64_t i = 0; i < e; ++i) {
        const std::string name = "moe.experts[" + std::to_string(i) + "]";
        Status s = validate_expert(weights.experts[i], cfg, name.c_str());
        if (!s.ok()) return s;
    }
    for (int64_t i = 0; i < cfg.num_shared_experts; ++i) {
        const std::string name = "moe.shared[" + std::to_string(i) + "]";
        Status s = validate_expert(weights.shared[i], cfg, name.c_str());
        if (!s.ok()) return s;
    }
    return Status::success();
}

}  // namespace

const char* mlp_activation_name(MlpActivation a) {
    switch (a) {
        case MlpActivation::SiLU: return "silu";
        case MlpActivation::GELU: return "gelu";
        case MlpActivation::ReLU: return "relu";
        case MlpActivation::None: return "none";
    }
    return "unknown";
}

float mlp_activation_forward(float x, MlpActivation a) {
    switch (a) {
        case MlpActivation::SiLU:
            return x * sigmoid_stable(x);
        case MlpActivation::GELU: {
            const float c = 0.7978845608028654f;
            const float k = 0.044715f;
            const float inner = c * (x + k * x * x * x);
            return 0.5f * x * (1.0f + std::tanh(inner));
        }
        case MlpActivation::ReLU:
            return x > 0.0f ? x : 0.0f;
        case MlpActivation::None:
            return x;
    }
    return x;
}

float mlp_activation_backward(float x, MlpActivation a) {
    switch (a) {
        case MlpActivation::SiLU: {
            const float s = sigmoid_stable(x);
            return s * (1.0f + x * (1.0f - s));
        }
        case MlpActivation::GELU: {
            const float c = 0.7978845608028654f;
            const float k = 0.044715f;
            const float inner = c * (x + k * x * x * x);
            const float t = std::tanh(inner);
            const float sech2 = 1.0f - t * t;
            return 0.5f * (1.0f + t) +
                   0.5f * x * sech2 * c * (1.0f + 3.0f * k * x * x);
        }
        case MlpActivation::ReLU:
            return x > 0.0f ? 1.0f : 0.0f;
        case MlpActivation::None:
            return 1.0f;
    }
    return 0.0f;
}

Status moe_forward(const ConstTensorView& input, const MoeWeights& weights,
                   const MoeConfig& cfg, const TensorView& output,
                   MoeCache* cache, const float* noise, int num_threads,
                   const MoeTrainingHooks* hooks) {
    if (cache != nullptr) {
        *cache = MoeCache{};
    }
    int64_t tokens = 0;
    int64_t h = 0;
    Status s = token_shape(input, tokens, h, "moe_forward.input");
    if (!s.ok()) return s;
    if (h != cfg.hidden_size) {
        return shape_mismatch("moe_forward: input hidden mismatch");
    }
    s = token_shape(as_const(output), tokens, h, "moe_forward.output");
    if (!s.ok()) return s;
    if (output.shape != input.shape) {
        return shape_mismatch("moe_forward: output shape mismatch");
    }
    s = validate_moe_weights(weights, cfg);
    if (!s.ok()) return s;

    const int64_t e = cfg.router.num_experts;
    const int64_t k = cfg.router.top_k;
    const int64_t inter = cfg.intermediate_size;

    if (tokens == 0) {
        if (cache != nullptr) {
            cache->routing.num_tokens = 0;
            cache->routing.num_experts = e;
            cache->routing.top_k = k;
            cache->routing.scores.clear();
            cache->routing.expert_counts.assign(static_cast<size_t>(e), 0);
            cache->routing.expert_dropped.assign(static_cast<size_t>(e), 0);
            cache->num_tokens = 0;
            cache->hidden_size = h;
            cache->valid = true;
        }
        return Status::success();
    }

    // Materialize contiguous input rows [T, H].
    std::vector<float> x_buf;
    const float* x_ptr = nullptr;
    if (dense::is_contiguous(input)) {
        x_ptr = input.data_as<float>();
    } else {
        x_buf.resize(static_cast<size_t>(tokens * h));
        dense::copy_strided_to_contiguous_f32(input, x_buf.data());
        x_ptr = x_buf.data();
    }

    // Router linear projection.
    std::vector<float> logits(static_cast<size_t>(tokens * e), 0.0f);
    const ConstTensorView input_2d =
        dense::make_f32_view(x_ptr, Shape{tokens, h});
    const ConstTensorView router_w =
        dense::make_f32_view(weights.router_weight, Shape{e, h});
    s = router_logits_forward(
        input_2d, router_w, weights.router_bias,
        dense::make_f32_view(logits.data(), Shape{tokens, e}), num_threads);
    if (!s.ok()) return s;

    // Routing (capacity/drop/residual policy, deterministic top-k).
    const ConstTensorView logits_view =
        dense::make_f32_view(static_cast<const float*>(logits.data()),
                             Shape{tokens, e});
    RouterOutput routing;
    s = router_forward(logits_view, cfg.router, routing, noise, nullptr);
    if (!s.ok()) return s;

    // Output accumulator starts from optional residual stream.
    std::vector<float> y(static_cast<size_t>(tokens * h), 0.0f);
    if (cfg.add_input_residual) {
        std::memcpy(y.data(), x_ptr,
                    static_cast<size_t>(tokens * h) * sizeof(float));
    }

    if (cache != nullptr) {
        cache->routing = routing;
        cache->logits = logits;
        cache->expert_outputs.assign(
            static_cast<size_t>(tokens * k * h), 0.0f);
        cache->num_tokens = tokens;
        cache->hidden_size = h;
    }

    // Group accepted slots by expert in token-major, rank-major order.
    std::vector<std::vector<int64_t>> groups(static_cast<size_t>(e));
    const int64_t slots = tokens * k;
    for (int64_t slot = 0; slot < slots; ++slot) {
        if (routing.assignment_mask[static_cast<size_t>(slot)] == 0) continue;
        const int32_t ex = routing.expert_indices[static_cast<size_t>(slot)];
        if (ex < 0 || ex >= e) {
            return out_of_bounds("moe_forward: invalid expert index");
        }
        groups[static_cast<size_t>(ex)].push_back(slot);
    }

    // Residual overflow policy: dropped assignment contributes its gate-
    // weighted input row as an identity expert; cache stores the input row so
    // the router gradient sees the identity contribution.
    for (int64_t slot = 0; slot < slots; ++slot) {
        if (routing.assignment_mask[static_cast<size_t>(slot)] != 0) continue;
        if (cfg.router.overflow_policy != OverflowPolicy::Residual) continue;
        const int64_t t = slot / k;
        const float wgt = routing.gate_weights[static_cast<size_t>(slot)];
        const float* xr = x_ptr + t * h;
        float* yr = y.data() + t * h;
        for (int64_t j = 0; j < h; ++j) yr[j] += wgt * xr[j];
        if (cache != nullptr) {
            float* dst =
                cache->expert_outputs.data() + slot * h;
            std::memcpy(dst, xr, static_cast<size_t>(h) * sizeof(float));
        }
    }

    // Per-expert FFNs over gathered token rows.
    std::vector<float> xg;
    std::vector<float> out_e;
    for (int64_t ex = 0; ex < e; ++ex) {
        const std::vector<int64_t>& g = groups[static_cast<size_t>(ex)];
        if (g.empty()) continue;
        const int64_t m = static_cast<int64_t>(g.size());
        xg.resize(static_cast<size_t>(m * h));
        for (int64_t r = 0; r < m; ++r) {
            const int64_t slot = g[static_cast<size_t>(r)];
            const int64_t t = slot / k;
            std::memcpy(xg.data() + r * h, x_ptr + t * h,
                        static_cast<size_t>(h) * sizeof(float));
        }
        s = apply_expert(xg.data(), m, weights.experts[ex], cfg, num_threads,
                         out_e);
        if (!s.ok()) return s;
        for (int64_t r = 0; r < m; ++r) {
            const int64_t slot = g[static_cast<size_t>(r)];
            const int64_t t = slot / k;
            const float wgt =
                routing.gate_weights[static_cast<size_t>(slot)];
            float* yr = y.data() + t * h;
            const float* er = out_e.data() + r * h;
            for (int64_t j = 0; j < h; ++j) yr[j] += wgt * er[j];
            if (cache != nullptr) {
                std::memcpy(cache->expert_outputs.data() + slot * h, er,
                            static_cast<size_t>(h) * sizeof(float));
            }
        }
    }

    // Shared experts apply to every token with unit gate.
    for (int64_t sidx = 0; sidx < cfg.num_shared_experts; ++sidx) {
        s = apply_expert(x_ptr, tokens, weights.shared[sidx], cfg, num_threads,
                         out_e);
        if (!s.ok()) return s;
        for (int64_t i = 0; i < tokens * h; ++i) {
            y[static_cast<size_t>(i)] += out_e[static_cast<size_t>(i)];
        }
    }

    // Write output shape/strides.
    dense::copy_contiguous_to_strided_f32(y.data(), output);
    if (cache != nullptr) cache->valid = true;

    if (hooks != nullptr && hooks->on_routing != nullptr) {
        const ConstTensorView lv = dense::make_f32_view(
            static_cast<const float*>(logits.data()), Shape{tokens, e});
        hooks->on_routing(hooks->context, routing, lv);
    }
    return Status::success();
}

Status moe_router_backward(const ConstTensorView& input,
                           const ConstTensorView& grad_output,
                           const MoeCache& cache,
                           const MoeWeights& weights, const MoeConfig& cfg,
                           const TensorView& grad_logits,
                           TensorView* grad_router_weight,
                           TensorView* grad_router_bias,
                           TensorView* grad_input,
                           const ConstTensorView* grad_gate_extra,
                           TensorView* grad_noise, int num_threads,
                           const MoeTrainingHooks* hooks) {
    if (!cache.valid) {
        return invalid_argument("moe_router_backward: cache not populated");
    }
    int64_t tokens = 0;
    int64_t h = 0;
    Status s = token_shape(input, tokens, h, "moe_router_backward.input");
    if (!s.ok()) return s;
    if (tokens != cache.num_tokens || h != cache.hidden_size ||
        h != cfg.hidden_size) {
        return shape_mismatch("moe_router_backward: cache shape mismatch");
    }
    int64_t gt = 0;
    int64_t gh = 0;
    s = token_shape(grad_output, gt, gh, "moe_router_backward.grad_output");
    if (!s.ok()) return s;
    if (gt != tokens || gh != h || grad_output.shape != input.shape) {
        return shape_mismatch("moe_router_backward: grad_output shape mismatch");
    }
    const int64_t e = cfg.router.num_experts;
    const int64_t k = cfg.router.top_k;
    if (cache.logits.size() != static_cast<size_t>(tokens * e) ||
        cache.routing.scores.size() != static_cast<size_t>(tokens * e)) {
        return invalid_argument("moe_router_backward: invalid cache state");
    }
    s = check_f32_rank(grad_logits, 2, "moe_router_backward.grad_logits");
    if (!s.ok()) return s;
    if (grad_logits.shape[0] != tokens || grad_logits.shape[1] != e) {
        return shape_mismatch("moe_router_backward: grad_logits shape mismatch");
    }
    if (weights.router_weight == nullptr) {
        return invalid_argument("moe_router_backward: null router weight");
    }
    std::vector<float> go_buf;
    const float* go_ptr = nullptr;
    if (dense::is_contiguous(grad_output)) {
        go_ptr = grad_output.data_as<float>();
    } else {
        go_buf.resize(static_cast<size_t>(tokens * h));
        dense::copy_strided_to_contiguous_f32(grad_output, go_buf.data());
        go_ptr = go_buf.data();
    }
    // Always prepare a contiguous rank-2 [T, H] input view for parameter grads.
    std::vector<float> x_buf;
    const float* x_ptr = nullptr;
    if (input.rank() == 2 && dense::is_contiguous(input)) {
        x_ptr = input.data_as<float>();
    } else {
        x_buf.resize(static_cast<size_t>(tokens * h));
        dense::copy_strided_to_contiguous_f32(input, x_buf.data());
        x_ptr = x_buf.data();
    }

    std::vector<float> grad_gate(static_cast<size_t>(tokens * k), 0.0f);
    if (tokens > 0) {
        if (cache.expert_outputs.size() !=
            static_cast<size_t>(tokens * k * h)) {
            return invalid_argument("moe_router_backward: expert cache mismatch");
        }
        for (int64_t t = 0; t < tokens; ++t) {
            const float* gr = go_ptr + t * h;
            for (int64_t rank = 0; rank < k; ++rank) {
                const int64_t slot = t * k + rank;
                const float* eo =
                    cache.expert_outputs.data() + slot * h;
                double acc = 0.0;
                for (int64_t j = 0; j < h; ++j) {
                    acc += static_cast<double>(gr[j]) *
                           static_cast<double>(eo[j]);
                }
                grad_gate[static_cast<size_t>(slot)] = static_cast<float>(acc);
            }
        }
    }

    if (grad_gate_extra != nullptr) {
        s = check_f32_rank(*grad_gate_extra, 2,
                           "moe_router_backward.grad_gate_extra");
        if (!s.ok()) return s;
        if (grad_gate_extra->shape[0] != tokens ||
            grad_gate_extra->shape[1] != k) {
            return shape_mismatch(
                "moe_router_backward: grad_gate_extra shape mismatch");
        }
        const float* ge = grad_gate_extra->data_as<float>();
        for (int64_t t = 0; t < tokens; ++t) {
            for (int64_t rank = 0; rank < k; ++rank) {
                const int64_t off =
                    t * grad_gate_extra->strides[0] +
                    rank * grad_gate_extra->strides[1];
                grad_gate[static_cast<size_t>(t * k + rank)] += ge[off];
            }
        }
    }

    const ConstTensorView logits_view =
        dense::make_f32_view(cache.logits.data(), Shape{tokens, e});
    const ConstTensorView grad_gate_view = dense::make_f32_view(
        static_cast<const float*>(grad_gate.data()), Shape{tokens, k});
    s = router_backward(logits_view, cache.routing, cfg.router,
                        grad_gate_view, grad_logits, grad_noise);
    if (!s.ok()) return s;

    const ConstTensorView input_view =
        dense::make_f32_view(x_ptr, Shape{tokens, h});
    const ConstTensorView router_w =
        dense::make_f32_view(weights.router_weight, Shape{e, h});
    TensorView gw;
    if (grad_router_weight != nullptr) gw = *grad_router_weight;
    s = router_parameter_grads(input_view, router_w, as_const(grad_logits),
                               gw, grad_router_bias, grad_input, num_threads);
    if (!s.ok()) return s;

    if (hooks != nullptr && hooks->on_router_grad != nullptr) {
        hooks->on_router_grad(hooks->context, grad_logits);
    }
    return Status::success();
}

Status moe_aux_loss(const MoeCache& cache, const MoeConfig& cfg,
                    const AuxLossOptions& opts, const TensorView& loss_out,
                    TensorView* grad_logits, TensorView* grad_probs,
                    AuxLossBreakdown* breakdown) {
    if (!cache.valid) {
        return invalid_argument("moe_aux_loss: cache not populated");
    }
    const int64_t tokens = cache.num_tokens;
    const int64_t e = cfg.router.num_experts;
    if (cache.logits.size() != static_cast<size_t>(tokens * e)) {
        return invalid_argument("moe_aux_loss: cache shape mismatch");
    }
    const ConstTensorView logits_view =
        dense::make_f32_view(cache.logits.data(), Shape{tokens, e});
    return auxiliary_loss_forward(logits_view, cache.routing, cfg.router, opts,
                                  loss_out, grad_logits, grad_probs, breakdown);
}

int64_t expert_parameter_count(const MoeConfig& cfg, bool include_bias) {
    const int64_t h = cfg.hidden_size;
    const int64_t inter = cfg.intermediate_size;
    if (h <= 0 || inter <= 0) return 0;
    int64_t count = 0;
    const int64_t gate = inter * h + (include_bias ? inter : 0);
    count += gate;
    if (cfg.gated_mlp) {
        count += gate;
    }
    count += h * inter + (include_bias ? h : 0);
    return count;
}

}  // namespace sparse
}  // namespace qwan
