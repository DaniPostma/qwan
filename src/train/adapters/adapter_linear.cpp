#include "adapter_linear.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace qwan {
namespace train {
namespace adapters {

namespace {

bool set_err(std::string* error, const std::string& msg) {
    if (error) *error = msg;
    return false;
}

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

struct ActiveEntry {
    Adapter* adapter = nullptr;
    uint32_t target_index = 0;
    const AdapterTarget* target = nullptr;
    float factor = 0.0f;  // stack_scale * application weight
};

bool collect_active(const LinearBaseView& base, const AdapterStack& stack,
                    const std::string& module, float stack_scale,
                    std::vector<ActiveEntry>& out, std::string* error) {
    out.clear();
    if (!finite_f(stack_scale)) {
        return set_err(error, "adapter linear: stack_scale must be finite");
    }
    for (const AdapterApplication& app : stack.entries) {
        if (app.adapter == nullptr) continue;
        if (!finite_f(app.weight)) {
            return set_err(error, "adapter linear: entry weight must be finite");
        }
        if (!app.adapter->enabled() || app.weight == 0.0f) continue;
        const int idx = app.adapter->find_target(module);
        if (idx < 0) continue;
        const AdapterTarget& t =
            app.adapter->target(static_cast<std::size_t>(idx));
        if (t.in_features != base.in_features ||
            t.out_features != base.out_features) {
            return set_err(error,
                           "adapter linear: target shape does not match module '" +
                               module + "'");
        }
        const uint64_t rank = app.adapter->rank();
        uint64_t a_elems = 0, b_elems = 0;
        if (rank == 0 ||
            (t.in_features != 0 &&
             rank > std::numeric_limits<uint64_t>::max() / t.in_features) ||
            (t.out_features != 0 &&
             rank > std::numeric_limits<uint64_t>::max() / t.out_features)) {
            return set_err(error, "adapter linear: target size overflow");
        }
        a_elems = rank * t.in_features;
        b_elems = rank * t.out_features;
        if (t.a.size() != a_elems || t.b.size() != b_elems ||
            t.grad_a.size() != a_elems || t.grad_b.size() != b_elems) {
            return set_err(error, "adapter linear: target parameter buffer mismatch");
        }
        ActiveEntry e;
        e.adapter = app.adapter;
        e.target_index = static_cast<uint32_t>(idx);
        e.target = &t;
        e.factor = static_cast<float>(static_cast<double>(stack_scale) *
                                      static_cast<double>(app.weight));
        if (!finite_f(e.factor) || !finite_f(app.adapter->scale())) {
            return set_err(error, "adapter linear: non-finite effective scale");
        }
        out.push_back(e);
    }
    if (stack.composition == AdapterComposition::Sequential && !out.empty() &&
        base.in_features != base.out_features) {
        return set_err(error,
                       "adapter linear: sequential composition requires a square "
                       "projection (in_features == out_features)");
    }
    return true;
}

void check_size_product(uint64_t rows, uint64_t dim, bool& ok) {
    ok = !(dim != 0 && rows > std::numeric_limits<uint64_t>::max() / dim);
}

bool base_forward(const LinearBaseView& base, const float* x, uint64_t rows,
                  std::vector<float>& out, std::string* error) {
    bool ok = false;
    check_size_product(rows, base.out_features, ok);
    bool ok2 = false;
    check_size_product(rows, base.in_features, ok2);
    if (!ok || !ok2) return set_err(error, "adapter linear: input size overflow");
    const uint64_t in = base.in_features;
    const uint64_t outdim = base.out_features;
    out.assign(static_cast<std::size_t>(rows * outdim), 0.0f);
    for (uint64_t m = 0; m < rows; ++m) {
        for (uint64_t o = 0; o < outdim; ++o) {
            double acc = base.bias != nullptr ? static_cast<double>(base.bias[o])
                                              : 0.0;
            if (base.quant != nullptr) {
                for (uint64_t i = 0; i < in; ++i) {
                    acc += static_cast<double>(x[m * in + i]) *
                           static_cast<double>(quant_dequant_at(*base.quant, o, i));
                }
            } else {
                const float* wrow = base.weight + o * in;
                for (uint64_t i = 0; i < in; ++i) {
                    acc += static_cast<double>(x[m * in + i]) *
                           static_cast<double>(wrow[i]);
                }
            }
            out[static_cast<std::size_t>(m * outdim + o)] =
                static_cast<float>(acc);
        }
    }
    return true;
}

bool base_backward(const LinearBaseView& base, const float* x, uint64_t rows,
                   const float* g_pre_out, float* grad_x,
                   std::vector<float>* grad_weight,
                   std::vector<float>* grad_bias, std::string* error) {
    const uint64_t in = base.in_features;
    const uint64_t outdim = base.out_features;
    if (grad_weight != nullptr) {
        if (base.quant != nullptr) {
            return set_err(error,
                           "adapter linear: cannot backprop base weight gradient "
                           "through a quantized base");
        }
        if (grad_weight->empty()) {
            grad_weight->assign(static_cast<std::size_t>(outdim * in), 0.0f);
        } else if (grad_weight->size() != outdim * in) {
            return set_err(error, "adapter linear: grad_base_weight size mismatch");
        }
    }
    if (grad_bias != nullptr) {
        if (grad_bias->empty()) {
            grad_bias->assign(static_cast<std::size_t>(outdim), 0.0f);
        } else if (grad_bias->size() != outdim) {
            return set_err(error, "adapter linear: grad_base_bias size mismatch");
        }
    }
    for (uint64_t m = 0; m < rows; ++m) {
        for (uint64_t o = 0; o < outdim; ++o) {
            const float g = g_pre_out[static_cast<std::size_t>(m * outdim + o)];
            if (grad_bias != nullptr) {
                (*grad_bias)[static_cast<std::size_t>(o)] += g;
            }
            if (grad_x != nullptr) {
                for (uint64_t i = 0; i < in; ++i) {
                    const float w = base.quant != nullptr
                                        ? quant_dequant_at(*base.quant, o, i)
                                        : base.weight[o * in + i];
                    grad_x[static_cast<std::size_t>(m * in + i)] += g * w;
                }
            }
            if (grad_weight != nullptr) {
                for (uint64_t i = 0; i < in; ++i) {
                    (*grad_weight)[static_cast<std::size_t>(o * in + i)] +=
                        g * x[static_cast<std::size_t>(m * in + i)];
                }
            }
        }
    }
    return true;
}

}  // namespace

bool validate_linear_base(const LinearBaseView& base, std::string* error) {
    if (base.in_features == 0 || base.out_features == 0) {
        return set_err(error, "adapter linear: base in/out features must be >= 1");
    }
    if (base.quant != nullptr) {
        if (base.weight != nullptr) {
            return set_err(error,
                           "adapter linear: provide either f32 weight or quant, "
                           "not both");
        }
        if (!validate_quant_matrix(*base.quant, error)) return false;
        if (static_cast<uint64_t>(base.quant->rows) != base.out_features ||
            static_cast<uint64_t>(base.quant->cols) != base.in_features) {
            return set_err(error,
                           "adapter linear: quantized base shape does not match "
                           "in/out features");
        }
    } else if (base.weight == nullptr) {
        return set_err(error, "adapter linear: base weight is null");
    }
    if (error) error->clear();
    return true;
}

bool fused_linear_forward(const LinearBaseView& base, const AdapterStack& stack,
                          const std::string& module_name, const float* x,
                          uint64_t rows, float* out, FusedLinearContext* ctx,
                          const FusedLinearOptions& opts, std::string* error) {
    if (!validate_linear_base(base, error)) return false;
    if (rows > 0 && (x == nullptr || out == nullptr)) {
        return set_err(error, "adapter linear: null x/out in forward");
    }
    if (!finite_f(opts.stack_scale)) {
        return set_err(error, "adapter linear: stack_scale must be finite");
    }
    std::vector<ActiveEntry> active;
    if (!collect_active(base, stack, module_name, opts.stack_scale, active, error)) {
        return false;
    }
    std::vector<float> pre;
    if (!base_forward(base, x, rows, pre, error)) return false;
    const uint64_t in = base.in_features;
    const uint64_t outdim = base.out_features;
    bool ok = false;
    check_size_product(rows, outdim, ok);
    if (!ok) return set_err(error, "adapter linear: output size overflow");

    if (rows > 0 && !active.empty()) {
        if (stack.composition == AdapterComposition::Sequential) {
            std::vector<float> delta;
            for (const ActiveEntry& e : active) {
                delta.assign(static_cast<std::size_t>(rows * outdim), 0.0f);
                if (!e.adapter->forward_delta(e.target_index, pre.data(), rows,
                                              delta.data(), false, error)) {
                    return false;
                }
                const double c = static_cast<double>(e.factor);
                for (std::size_t idx = 0; idx < pre.size(); ++idx) {
                    pre[idx] += static_cast<float>(c * static_cast<double>(delta[idx]));
                }
            }
        } else {
            std::vector<float> delta;
            for (const ActiveEntry& e : active) {
                delta.assign(static_cast<std::size_t>(rows * outdim), 0.0f);
                if (!e.adapter->forward_delta(e.target_index, x, rows,
                                              delta.data(), false, error)) {
                    return false;
                }
                const double c = static_cast<double>(e.factor);
                for (std::size_t idx = 0; idx < pre.size(); ++idx) {
                    pre[idx] += static_cast<float>(c * static_cast<double>(delta[idx]));
                }
            }
        }
    }

    if (ctx != nullptr) {
        ctx->rows = rows;
        ctx->in_features = in;
        ctx->out_features = outdim;
        if (opts.save_pre_activation ||
            opts.activation != dense::Activation::None) {
            ctx->pre_activation = pre;
            ctx->has_pre_activation = true;
        } else {
            ctx->pre_activation.clear();
            ctx->has_pre_activation = false;
        }
    }
    if (opts.activation == dense::Activation::None) {
        std::copy(pre.begin(), pre.end(), out);
    } else {
        const std::size_t n = pre.size();
        for (std::size_t i = 0; i < n; ++i) {
            out[i] = dense::activation_forward(pre[i], opts.activation);
        }
    }
    if (error) error->clear();
    return true;
}

bool fused_linear_backward(const LinearBaseView& base, const AdapterStack& stack,
                           const std::string& module_name, const float* x,
                           uint64_t rows, const float* grad_out, float* grad_x,
                           std::vector<float>* grad_base_weight,
                           std::vector<float>* grad_base_bias,
                           const FusedLinearContext* ctx,
                           const FusedLinearOptions& opts, std::string* error) {
    if (!validate_linear_base(base, error)) return false;
    if (rows > 0 && (x == nullptr || grad_out == nullptr)) {
        return set_err(error, "adapter linear: null x/grad_out in backward");
    }
    if (!finite_f(opts.stack_scale)) {
        return set_err(error, "adapter linear: stack_scale must be finite");
    }
    if (grad_base_weight != nullptr && base.quant != nullptr) {
        return set_err(error,
                       "adapter linear: cannot backprop base weight gradient "
                       "through a quantized base");
    }
    std::vector<ActiveEntry> active;
    if (!collect_active(base, stack, module_name, opts.stack_scale, active, error)) {
        return false;
    }
    const uint64_t in = base.in_features;
    const uint64_t outdim = base.out_features;
    bool ok = false;
    check_size_product(rows, outdim, ok);
    if (!ok) return set_err(error, "adapter linear: gradient size overflow");

    std::vector<float> g_pre_buf;
    const float* g_pre = grad_out;
    if (opts.activation != dense::Activation::None) {
        if (ctx == nullptr || !ctx->has_pre_activation ||
            ctx->rows != rows || ctx->in_features != in ||
            ctx->out_features != outdim ||
            ctx->pre_activation.size() != rows * outdim) {
            return set_err(error,
                           "adapter linear: backward with activation requires "
                           "forward context pre_activation");
        }
        g_pre_buf.resize(static_cast<std::size_t>(rows * outdim));
        for (std::size_t i = 0; i < g_pre_buf.size(); ++i) {
            g_pre_buf[i] = grad_out[i] *
                           dense::activation_backward(ctx->pre_activation[i],
                                                      opts.activation);
        }
        g_pre = g_pre_buf.data();
    }
    if (grad_x != nullptr && rows > 0) {
        std::fill(grad_x, grad_x + rows * in, 0.0f);
    }

    if (stack.composition == AdapterComposition::Sequential && !active.empty()) {
        // Replay forward to recover each adapter's residual-stream input.
        std::vector<float> cur;
        if (!base_forward(base, x, rows, cur, error)) return false;
        std::vector<std::vector<float>> inputs;
        inputs.reserve(active.size());
        for (const ActiveEntry& e : active) {
            inputs.push_back(cur);
            std::vector<float> delta(static_cast<std::size_t>(rows * outdim), 0.0f);
            if (!e.adapter->forward_delta(e.target_index, cur.data(), rows,
                                          delta.data(), false, error)) {
                return false;
            }
            const double c = static_cast<double>(e.factor);
            for (std::size_t idx = 0; idx < cur.size(); ++idx) {
                cur[idx] +=
                    static_cast<float>(c * static_cast<double>(delta[idx]));
            }
        }
        std::vector<float> g(g_pre, g_pre + rows * outdim);
        for (std::size_t k = active.size(); k-- > 0;) {
            const ActiveEntry& e = active[k];
            std::vector<float> dinput = g;
            if (!e.adapter->backward_target(e.target_index, inputs[k].data(), rows,
                                            g.data(), dinput.data(), e.factor,
                                            error)) {
                return false;
            }
            g.swap(dinput);
        }
        if (error) error->clear();
        return base_backward(base, x, rows, g.data(), grad_x, grad_base_weight,
                             grad_base_bias, error);
    }

    if (!base_backward(base, x, rows, g_pre, grad_x, grad_base_weight,
                       grad_base_bias, error)) {
        return false;
    }
    for (const ActiveEntry& e : active) {
        if (!e.adapter->backward_target(e.target_index, x, rows, g_pre, grad_x,
                                        e.factor, error)) {
            return false;
        }
    }
    if (error) error->clear();
    return true;
}

AdapterAwareLinear::AdapterAwareLinear(LinearBaseView base,
                                       std::string module_name)
    : base_(base), module_name_(std::move(module_name)) {}

bool AdapterAwareLinear::valid() const {
    return validate_linear_base(base_, nullptr);
}

bool AdapterAwareLinear::forward(const AdapterStack& stack, const float* x,
                                 uint64_t rows, float* out,
                                 FusedLinearContext* ctx,
                                 const FusedLinearOptions& opts,
                                 std::string* error) const {
    return fused_linear_forward(base_, stack, module_name_, x, rows, out, ctx,
                                opts, error);
}

bool AdapterAwareLinear::backward(const AdapterStack& stack, const float* x,
                                  uint64_t rows, const float* grad_out,
                                  float* grad_x,
                                  std::vector<float>* grad_base_weight,
                                  std::vector<float>* grad_base_bias,
                                  const FusedLinearContext* ctx,
                                  const FusedLinearOptions& opts,
                                  std::string* error) const {
    return fused_linear_backward(base_, stack, module_name_, x, rows, grad_out,
                                 grad_x, grad_base_weight, grad_base_bias, ctx,
                                 opts, error);
}

uint64_t fused_linear_scratch_bytes(const AdapterStack& stack, uint64_t rows,
                                    uint64_t in_features, uint64_t out_features,
                                    bool backward) {
    uint64_t out_elems = 0;
    if (out_features != 0 && rows > std::numeric_limits<uint64_t>::max() / out_features) {
        return 0;
    }
    out_elems = rows * out_features;
    uint64_t elems = out_elems;                  // pre / base output
    elems += out_elems;                          // per-entry delta temp
    if (stack.composition == AdapterComposition::Sequential) {
        const uint64_t count = stack.size() == 0 ? 1 : stack.size();
        if (count > std::numeric_limits<uint64_t>::max() / out_elems) return 0;
        elems += count * out_elems;              // replayed inputs
    }
    if (backward) {
        if (elems > std::numeric_limits<uint64_t>::max() - 2 * out_elems) return 0;
        elems += 2 * out_elems;                  // g_pre + residual grad buffers
    }
    if (in_features != 0 && elems > std::numeric_limits<uint64_t>::max() / 4) return 0;
    return elems * 4;
}

}  // namespace adapters
}  // namespace train
}  // namespace qwan
