#include "executor_internal.hpp"

namespace qwan {
namespace runtime {
namespace exec_impl {

// Implemented in executor_kernels_ops.cpp.
bool kernel_embedding(KernelContext& ctx, std::string& error);
bool kernel_linear(KernelContext& ctx, std::string& error);
bool kernel_matmul(KernelContext& ctx, std::string& error);
bool kernel_attention(KernelContext& ctx, std::string& error);
bool kernel_rope(KernelContext& ctx, std::string& error);
bool kernel_cross_entropy(KernelContext& ctx, std::string& error);
bool kernel_mse_l1(KernelContext& ctx, std::string& error);

namespace {

static bool need_input(const KernelContext& ctx, size_t n, std::string& err,
                       const char* op) {
    if (!ctx.inputs || ctx.inputs->size() < n) {
        err = std::string(op) + ": expected at least " + std::to_string(n) + " inputs";
        return false;
    }
    for (size_t i = 0; i < n; ++i) {
        if (!(*ctx.inputs)[i]) {
            err = std::string(op) + ": null input " + std::to_string(i);
            return false;
        }
    }
    return true;
}

static bool need_output(const KernelContext& ctx, size_t idx, Tensor*& out,
                        std::string& err, const char* op) {
    if (!ctx.outputs || ctx.outputs->size() <= idx) {
        err = std::string(op) + ": missing output " + std::to_string(idx);
        return false;
    }
    out = (*ctx.outputs)[idx];
    if (!out) {
        err = std::string(op) + ": null output " + std::to_string(idx);
        return false;
    }
    return true;
}

static std::vector<uint64_t> row_major_strides(const std::vector<uint64_t>& shape) {
    std::vector<uint64_t> strides(shape.size(), 1);
    for (size_t i = shape.size(); i-- > 1;) {
        strides[i - 1] = strides[i] * shape[i];
    }
    return strides;
}

static void decode_coords(uint64_t flat, const std::vector<uint64_t>& shape,
                          std::vector<uint64_t>& coords) {
    coords.assign(shape.size(), 0);
    for (size_t i = shape.size(); i-- > 0;) {
        uint64_t d = shape[i];
        if (d == 0) {
            coords[i] = 0;
        } else {
            coords[i] = flat % d;
            flat /= d;
        }
    }
}

static bool unary_value(const std::string& op, float x, const GraphNode& node, float& y,
                        std::string& err) {
    if (op == "relu") {
        y = x > 0.0f ? x : 0.0f;
    } else if (op == "gelu") {
        const float c = 0.7978845608028654f;  // sqrt(2/pi)
        float inner = c * (x + 0.044715f * x * x * x);
        y = 0.5f * x * (1.0f + std::tanh(inner));
    } else if (op == "silu") {
        if (x >= 0.0f) {
            float e = std::exp(-x);
            y = x / (1.0f + e);
        } else {
            float e = std::exp(x);
            y = x * e / (1.0f + e);
        }
    } else if (op == "sigmoid") {
        if (x >= 0.0f) {
            float e = std::exp(-x);
            y = 1.0f / (1.0f + e);
        } else {
            float e = std::exp(x);
            y = e / (1.0f + e);
        }
    } else if (op == "tanh") {
        y = std::tanh(x);
    } else if (op == "exp") {
        y = std::exp(x);
    } else if (op == "log") {
        if (x <= 0.0f) {
            err = "log requires positive input";
            return false;
        }
        y = std::log(x);
    } else if (op == "sqrt") {
        if (x < 0.0f) {
            err = "sqrt requires non-negative input";
            return false;
        }
        y = std::sqrt(x);
    } else if (op == "abs") {
        y = std::fabs(x);
    } else if (op == "leaky_relu") {
        double alpha = 0.01;
        attr_float(node, {"alpha"}, alpha);
        y = x >= 0.0f ? x : (float)alpha * x;
    } else if (op == "elu") {
        double alpha = 1.0;
        attr_float(node, {"alpha"}, alpha);
        y = x > 0.0f ? x : (float)alpha * (std::exp(x) - 1.0f);
    } else if (op == "softplus") {
        y = x > 20.0f ? x : std::log1p(std::exp(x));
    } else if (op == "clip") {
        double lo = -(double)FLT_MAX, hi = (double)FLT_MAX;
        attr_float(node, {"min", "min_val", "clip_min"}, lo);
        attr_float(node, {"max", "max_val", "clip_max"}, hi);
        if (lo > hi) {
            err = "clip min > max";
            return false;
        }
        y = std::max((float)lo, std::min((float)hi, x));
    } else if (op == "neg") {
        y = -x;
    } else if (op == "square") {
        y = x * x;
    } else if (op == "identity") {
        y = x;
    } else if (op == "activation") {
        std::string kind;
        if (!attr_string(node, {"kind", "activation", "act"}, kind) || kind.empty()) {
            err = "activation op requires kind/activation attr";
            return false;
        }
        std::string canon = canonical_op(kind);
        if (canon == "activation") {
            err = "activation kind cannot be 'activation'";
            return false;
        }
        return unary_value(canon, x, node, y, err);
    } else {
        err = "unsupported unary op '" + op + "'";
        return false;
    }
    return true;
}

static bool kernel_unary(KernelContext& ctx, std::string& error, const std::string& op) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& x = *(*ctx.inputs)[0];
    uint64_t n = x.numel();
    if (!output_ok(*out, n, error, ctx.node->op.c_str())) return false;
    for (uint64_t i = 0; i < n; ++i) {
        float y = 0.0f;
        if (!unary_value(op, read_as_float(x, i), *ctx.node, y, error)) return false;
        write_from_float(*out, i, y);
    }
    return true;
}

static bool kernel_binary(KernelContext& ctx, std::string& error, const std::string& op) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& a = *(*ctx.inputs)[0];
    uint64_t n = out->numel();
    if (!output_ok(*out, n, error, ctx.node->op.c_str())) return false;

    bool scalar_variant = (op == "add_scalar" || op == "sub_scalar" ||
                           op == "mul_scalar" || op == "div_scalar");
    double scalar = 0.0;
    if (scalar_variant) {
        if (!attr_float(*ctx.node, {"value", "scalar", "alpha"}, scalar)) {
            scalar = (op == "mul_scalar" || op == "div_scalar") ? 1.0 : 0.0;
        }
        if (a.numel() != n && a.numel() != 1) {
            error = std::string(op) + ": scalar op output shape mismatch";
            return false;
        }
    } else {
        if (!need_input(ctx, 2, error, ctx.node->op.c_str())) return false;
    }
    const Tensor* b = scalar_variant ? nullptr : (*ctx.inputs)[1];
    for (uint64_t i = 0; i < n; ++i) {
        uint64_t offA = a.numel() == 1 ? 0 : (a.shape == out->shape ? i
                       : broadcast_offset(i, out->shape, a.shape));
        float va = read_as_float(a, offA);
        float vb;
        if (scalar_variant) {
            vb = (float)scalar;
        } else {
            uint64_t offB = b->numel() == 1 ? 0 : (b->shape == out->shape ? i
                           : broadcast_offset(i, out->shape, b->shape));
            vb = read_as_float(*b, offB);
        }
        float r = 0.0f;
        if (op == "add" || op == "bias_add" || op == "residual_add" || op == "add_scalar") {
            r = va + vb;
        } else if (op == "sub" || op == "sub_scalar") {
            r = va - vb;
        } else if (op == "mul" || op == "mul_scalar") {
            r = va * vb;
        } else if (op == "div" || op == "div_scalar") {
            if (vb == 0.0f) {
                error = std::string(op) + ": division by zero";
                return false;
            }
            r = va / vb;
        }
        write_from_float(*out, i, r);
    }
    return true;
}

static bool kernel_transpose(KernelContext& ctx, std::string& error) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& in = *(*ctx.inputs)[0];
    size_t rank = in.shape.size();
    std::vector<int64_t> perm;
    if (!attr_ints(*ctx.node, {"perm", "axes"}, perm)) {
        for (size_t i = rank; i-- > 0;) perm.push_back((int64_t)i);
    }
    if (perm.size() != rank) {
        error = "transpose: perm rank mismatch";
        return false;
    }
    std::vector<char> used(rank, 0);
    for (int64_t p : perm) {
        if (p < 0 || (size_t)p >= rank || used[(size_t)p]) {
            error = "transpose: invalid perm";
            return false;
        }
        used[(size_t)p] = 1;
    }
    uint64_t n = in.numel();
    if (!output_ok(*out, n, error, "transpose")) return false;
    if (out->numel() != n) {
        error = "transpose: output shape mismatch";
        return false;
    }
    std::vector<uint64_t> strides = row_major_strides(in.shape);
    std::vector<uint64_t> coords;
    for (uint64_t i = 0; i < n; ++i) {
        decode_coords(i, out->shape, coords);
        uint64_t in_off = 0;
        for (size_t k = 0; k < rank; ++k) {
            in_off += coords[k] * strides[(size_t)perm[k]];
        }
        write_from_float(*out, i, read_as_float(in, in_off));
    }
    return true;
}

static bool kernel_concat(KernelContext& ctx, std::string& error) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const auto& ins = *ctx.inputs;
    size_t rank = (*ins)[0]->shape.size();
    int64_t axis = -1;
    attr_int(*ctx.node, {"axis", "dim"}, axis);
    if (axis < 0) axis += (int64_t)rank;
    if (axis < 0 || (size_t)axis >= rank) {
        error = "concat: axis out of range";
        return false;
    }
    uint64_t n = out->numel();
    if (!output_ok(*out, n, error, "concat")) return false;
    std::vector<uint64_t> out_coords;
    std::vector<uint64_t> in_strides;
    for (uint64_t i = 0; i < n; ++i) {
        decode_coords(i, out->shape, out_coords);
        uint64_t ax = out_coords[(size_t)axis];
        size_t chosen = ins.size();
        uint64_t local_ax = 0;
        uint64_t running = 0;
        for (size_t t = 0; t < ins.size(); ++t) {
            uint64_t d = (*ins)[t]->shape[(size_t)axis];
            if (ax < running + d) {
                chosen = t;
                local_ax = ax - running;
                break;
            }
            running += d;
        }
        if (chosen == ins.size()) {
            error = "concat: axis coordinate out of range";
            return false;
        }
        const Tensor& tin = *ins[chosen];
        in_strides = row_major_strides(tin.shape);
        uint64_t off = 0;
        for (size_t d = 0; d < rank; ++d) {
            uint64_t c = (d == (size_t)axis) ? local_ax : out_coords[d];
            off += c * in_strides[d];
        }
        write_from_float(*out, i, read_as_float(tin, off));
    }
    return true;
}

static bool kernel_slice(KernelContext& ctx, std::string& error) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& in = *(*ctx.inputs)[0];
    size_t rank = in.shape.size();
    int64_t axis = 0;
    attr_int(*ctx.node, {"axis", "dim"}, axis);
    if (axis < 0) axis += (int64_t)rank;
    if (axis < 0 || (size_t)axis >= rank) {
        error = "slice: axis out of range";
        return false;
    }
    int64_t dim = (int64_t)in.shape[(size_t)axis];
    int64_t start = 0, end = dim, step = 1;
    attr_int(*ctx.node, {"start", "begin", "offset"}, start);
    bool has_end = attr_int(*ctx.node, {"end", "stop"}, end);
    int64_t length = 0;
    if (!has_end && attr_int(*ctx.node, {"length", "len", "size"}, length)) {
        if (length < 0) {
            error = "slice: negative length";
            return false;
        }
        end = start + length;
    }
    attr_int(*ctx.node, {"step", "stride"}, step);
    if (step <= 0) {
        error = "slice: step must be positive";
        return false;
    }
    if (start < 0) start += dim;
    if (end < 0) end += dim;
    start = std::max<int64_t>(0, std::min<int64_t>(start, dim));
    end = std::max<int64_t>(0, std::min<int64_t>(end, dim));
    uint64_t n = out->numel();
    if (!output_ok(*out, n, error, "slice")) return false;
    std::vector<uint64_t> in_strides = row_major_strides(in.shape);
    std::vector<uint64_t> coords;
    for (uint64_t i = 0; i < n; ++i) {
        decode_coords(i, out->shape, coords);
        int64_t ax = start + (int64_t)coords[(size_t)axis] * step;
        if (ax < 0 || ax >= end || ax >= dim) {
            error = "slice: coordinate out of bounds";
            return false;
        }
        uint64_t off = 0;
        for (size_t d = 0; d < rank; ++d) {
            uint64_t c = (d == (size_t)axis) ? (uint64_t)ax : coords[d];
            off += c * in_strides[d];
        }
        write_from_float(*out, i, read_as_float(in, off));
    }
    return true;
}

static bool kernel_gather(KernelContext& ctx, std::string& error) {
    if (!need_input(ctx, 2, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& data = *(*ctx.inputs)[0];
    const Tensor& indices = *(*ctx.inputs)[1];
    size_t rank = data.shape.size();
    int64_t axis = 0;
    attr_int(*ctx.node, {"axis", "dim"}, axis);
    if (axis < 0) axis += (int64_t)rank;
    if (axis < 0 || (size_t)axis >= rank) {
        error = "gather: axis out of range";
        return false;
    }
    uint64_t outer = 1, inner = 1;
    for (size_t d = 0; d < (size_t)axis; ++d) outer *= data.shape[d];
    for (size_t d = (size_t)axis + 1; d < rank; ++d) inner *= data.shape[d];
    uint64_t axis_dim = data.shape[(size_t)axis];
    uint64_t idx_count = indices.numel();
    uint64_t need = outer * idx_count * inner;
    if (!output_ok(*out, need, error, "gather")) return false;
    for (uint64_t o = 0; o < outer; ++o) {
        for (uint64_t ii = 0; ii < idx_count; ++ii) {
            int64_t iv = (int64_t)std::llround((double)read_as_float(indices, ii));
            if (iv < 0) iv += (int64_t)axis_dim;
            if (iv < 0 || (uint64_t)iv >= axis_dim) {
                error = "gather: index out of bounds";
                return false;
            }
            for (uint64_t k = 0; k < inner; ++k) {
                uint64_t out_off = (o * idx_count + ii) * inner + k;
                uint64_t in_off = (o * axis_dim + (uint64_t)iv) * inner + k;
                write_from_float(*out, out_off, read_as_float(data, in_off));
            }
        }
    }
    return true;
}

static bool kernel_cast(KernelContext& ctx, std::string& error) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& in = *(*ctx.inputs)[0];
    uint64_t n = in.numel();
    if (!output_ok(*out, n, error, "cast")) return false;
    if (out->numel() != n) {
        error = "cast: output numel mismatch";
        return false;
    }
    for (uint64_t i = 0; i < n; ++i) write_from_float(*out, i, read_as_float(in, i));
    return true;
}

static bool kernel_quantize(KernelContext& ctx, std::string& error) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& in = *(*ctx.inputs)[0];
    if (out->dtype != DType::I8 && out->dtype != DType::U8 && out->dtype != DType::I4) {
        error = "quantize: output dtype must be i8/u8/i4";
        return false;
    }
    uint64_t n = in.numel();
    if (!output_ok(*out, n, error, "quantize")) return false;
    if (out->numel() != n) {
        error = "quantize: output numel mismatch";
        return false;
    }
    float qmax = (out->dtype == DType::I4) ? 7.0f : 127.0f;
    float default_zp = (out->dtype == DType::U8) ? 128.0f : 0.0f;
    out->quant.bits = dtype_storage_bits(out->dtype);
    out->quant.group_size = 0;

    double scale_attr = 0.0;
    if (attr_float(*ctx.node, {"scale"}, scale_attr) && scale_attr != 0.0) {
        double zp_attr = default_zp;
        attr_float(*ctx.node, {"zero_point", "zp"}, zp_attr);
        out->quant.scheme = QuantScheme::PerTensor;
        out->quant.scales = {(float)scale_attr};
        out->quant.zero_points = {(float)zp_attr};
        for (uint64_t i = 0; i < n; ++i) {
            write_from_float(*out, i, read_as_float(in, i));
        }
        return true;
    }

    std::string scheme;
    attr_string(*ctx.node, {"scheme"}, scheme);
    int64_t group_size = 0;
    attr_int(*ctx.node, {"group_size"}, group_size);
    if (scheme == "per_group" || group_size > 0) {
        if (group_size <= 0) group_size = (int64_t)(n == 0 ? 1 : n);
        uint64_t gs = (uint64_t)group_size;
        uint64_t groups = n == 0 ? 1 : (n + gs - 1) / gs;
        out->quant.scheme = QuantScheme::PerGroup;
        out->quant.group_size = (uint32_t)gs;
        out->quant.scales.assign((size_t)groups, 1.0f);
        out->quant.zero_points.assign((size_t)groups, default_zp);
        for (uint64_t g = 0; g < groups; ++g) {
            uint64_t start = g * gs;
            uint64_t end = std::min(n, start + gs);
            float maxabs = 0.0f;
            for (uint64_t i = start; i < end; ++i) {
                maxabs = std::max(maxabs, std::fabs(read_as_float(in, i)));
            }
            float s = maxabs / qmax;
            if (s <= 0.0f) s = 1.0f;
            out->quant.scales[(size_t)g] = s;
        }
    } else if (scheme == "per_channel") {
        if (in.shape.empty() || in.shape[0] == 0) {
            error = "quantize: per_channel requires rank >= 1 and nonzero first dim";
            return false;
        }
        uint64_t channels = in.shape[0];
        uint64_t row = n / channels;
        out->quant.scheme = QuantScheme::PerChannel;
        out->quant.scales.assign((size_t)channels, 1.0f);
        out->quant.zero_points.assign((size_t)channels, default_zp);
        for (uint64_t c = 0; c < channels; ++c) {
            float maxabs = 0.0f;
            for (uint64_t k = 0; k < row; ++k) {
                maxabs = std::max(maxabs, std::fabs(read_as_float(in, c * row + k)));
            }
            float s = maxabs / qmax;
            if (s <= 0.0f) s = 1.0f;
            out->quant.scales[(size_t)c] = s;
        }
    } else {
        float maxabs = 0.0f;
        for (uint64_t i = 0; i < n; ++i) {
            maxabs = std::max(maxabs, std::fabs(read_as_float(in, i)));
        }
        float s = maxabs / qmax;
        if (s <= 0.0f) s = 1.0f;
        out->quant.scheme = QuantScheme::PerTensor;
        out->quant.scales = {s};
        out->quant.zero_points = {default_zp};
    }
    for (uint64_t i = 0; i < n; ++i) {
        write_from_float(*out, i, read_as_float(in, i));
    }
    return true;
}

static bool kernel_dequantize(KernelContext& ctx, std::string& error) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& in = *(*ctx.inputs)[0];
    uint64_t n = in.numel();
    if (!output_ok(*out, n, error, "dequantize")) return false;
    if (out->numel() != n) {
        error = "dequantize: output numel mismatch";
        return false;
    }
    // Output is dequantized: ensure cast path does not apply stale scales.
    out->quant.scheme = QuantScheme::None;
    out->quant.scales.clear();
    out->quant.zero_points.clear();
    for (uint64_t i = 0; i < n; ++i) write_from_float(*out, i, read_as_float(in, i));
    return true;
}

static bool kernel_layernorm(KernelContext& ctx, std::string& error, bool rms) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& x = *(*ctx.inputs)[0];
    if (x.shape.empty()) {
        error = "norm: input must have rank >= 1";
        return false;
    }
    uint64_t d = x.shape.back();
    if (d == 0) {
        error = "norm: normalized dimension is 0";
        return false;
    }
    uint64_t n = x.numel();
    uint64_t rows = n / d;
    if (!output_ok(*out, n, error, rms ? "rmsnorm" : "layernorm")) return false;
    if (out->numel() != n) {
        error = "norm: output numel mismatch";
        return false;
    }
    double eps = 1e-5;
    attr_float(*ctx.node, {"eps", "epsilon"}, eps);
    const Tensor* gamma = ctx.inputs->size() >= 2 ? (*ctx.inputs)[1] : nullptr;
    const Tensor* beta = (!rms && ctx.inputs->size() >= 3) ? (*ctx.inputs)[2] : nullptr;
    for (uint64_t r = 0; r < rows; ++r) {
        uint64_t base = r * d;
        double mean = 0.0;
        for (uint64_t j = 0; j < d; ++j) mean += read_as_float(x, base + j);
        mean /= (double)d;
        double var = 0.0;
        if (!rms) {
            for (uint64_t j = 0; j < d; ++j) {
                double diff = (double)read_as_float(x, base + j) - mean;
                var += diff * diff;
            }
            var /= (double)d;
        } else {
            for (uint64_t j = 0; j < d; ++j) {
                double v = (double)read_as_float(x, base + j);
                var += v * v;
            }
            var /= (double)d;
            mean = 0.0;
        }
        double inv = 1.0 / std::sqrt(var + eps);
        for (uint64_t j = 0; j < d; ++j) {
            double val = ((double)read_as_float(x, base + j) - mean) * inv;
            if (gamma) {
                uint64_t gi = gamma->numel() == d ? j : (gamma->numel() == 1 ? 0 : j % gamma->numel());
                val *= (double)read_as_float(*gamma, gi);
            }
            if (beta) {
                uint64_t bi = beta->numel() == d ? j : (beta->numel() == 1 ? 0 : j % beta->numel());
                val += (double)read_as_float(*beta, bi);
            }
            write_from_float(*out, base + j, (float)val);
        }
    }
    return true;
}

static bool kernel_softmax(KernelContext& ctx, std::string& error, bool log_softmax) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& x = *(*ctx.inputs)[0];
    uint64_t n = x.numel();
    if (!output_ok(*out, n, error, "softmax")) return false;
    if (out->numel() != n) {
        error = "softmax: output numel mismatch";
        return false;
    }
    if (x.shape.empty()) {
        write_from_float(*out, 0, log_softmax ? 0.0f : 1.0f);
        return true;
    }
    int64_t axis = -1;
    attr_int(*ctx.node, {"axis", "dim"}, axis);
    if (axis < 0) axis += (int64_t)x.shape.size();
    if (axis < 0 || (size_t)axis >= x.shape.size()) {
        error = "softmax: axis out of range";
        return false;
    }
    uint64_t dim = x.shape[(size_t)axis];
    if (dim == 0) return true;
    uint64_t outer = 1, inner = 1;
    for (size_t d = 0; d < (size_t)axis; ++d) outer *= x.shape[d];
    for (size_t d = (size_t)axis + 1; d < x.shape.size(); ++d) inner *= x.shape[d];
    for (uint64_t o = 0; o < outer; ++o) {
        for (uint64_t i = 0; i < inner; ++i) {
            uint64_t base = o * dim * inner + i;
            float maxv = -FLT_MAX;
            for (uint64_t a = 0; a < dim; ++a) {
                maxv = std::max(maxv, read_as_float(x, base + a * inner));
            }
            double sum = 0.0;
            for (uint64_t a = 0; a < dim; ++a) {
                sum += std::exp((double)read_as_float(x, base + a * inner) - maxv);
            }
            if (sum <= 0.0) {
                error = "softmax: exp sum is zero";
                return false;
            }
            float lsum = (float)std::log(sum);
            for (uint64_t a = 0; a < dim; ++a) {
                float shifted = read_as_float(x, base + a * inner) - maxv;
                float val = log_softmax ? (shifted - lsum) : (float)(std::exp((double)shifted) / sum);
                write_from_float(*out, base + a * inner, val);
            }
        }
    }
    return true;
}

static bool kernel_reduce(KernelContext& ctx, std::string& error, bool is_mean) {
    if (!need_input(ctx, 1, error, ctx.node->op.c_str())) return false;
    Tensor* out = nullptr;
    if (!need_output(ctx, 0, out, error, ctx.node->op.c_str())) return false;
    const Tensor& x = *(*ctx.inputs)[0];
    std::vector<int64_t> axes;
    bool has_axes = attr_ints(*ctx.node, {"axis", "axes", "dim"}, axes);
    int64_t keepdims = 0;
    attr_int(*ctx.node, {"keepdims", "keep_dims"}, keepdims);
    std::vector<char> reduce(x.shape.size(), 0);
    if (!has_axes || axes.empty()) {
        std::fill(reduce.begin(), reduce.end(), 1);
    } else {
        for (int64_t a : axes) {
            if (a < 0) a += (int64_t)x.shape.size();
            if (a < 0 || (size_t)a >= x.shape.size()) {
                error = "reduce: axis out of range";
                return false;
            }
            reduce[(size_t)a] = 1;
        }
    }
    uint64_t in_numel = x.numel();
    uint64_t out_numel = out->numel();
    if (!output_ok(*out, out_numel, error, is_mean ? "mean" : "sum")) return false;
    std::vector<uint64_t> in_strides = row_major_strides(x.shape);
    std::vector<uint64_t> out_coords;
    for (uint64_t oi = 0; oi < out_numel; ++oi) {
        decode_coords(oi, out->shape, out_coords);
        std::vector<uint64_t> base_coords(x.shape.size(), 0);
        size_t out_pos = 0;
        for (size_t d = 0; d < x.shape.size(); ++d) {
            if (reduce[d]) {
                if (keepdims) ++out_pos;
                base_coords[d] = 0;
            } else {
                base_coords[d] = out_pos < out_coords.size() ? out_coords[out_pos] : 0;
                ++out_pos;
            }
        }
        uint64_t red_count = 1;
        std::vector<size_t> red_dims;
        for (size_t d = 0; d < x.shape.size(); ++d) {
            if (reduce[d]) {
                red_dims.push_back(d);
                red_count *= x.shape[d];
            }
        }
        double acc = 0.0;
        for (uint64_t r = 0; r < red_count; ++r) {
            uint64_t rem = r;
            std::vector<uint64_t> coords = base_coords;
            for (size_t k = red_dims.size(); k-- > 0;) {
                size_t d = red_dims[k];
                uint64_t dim = x.shape[d];
                coords[d] = dim == 0 ? 0 : rem % dim;
                if (dim != 0) rem /= dim;
            }
            uint64_t off = 0;
            for (size_t d = 0; d < x.shape.size(); ++d) off += coords[d] * in_strides[d];
            acc += read_as_float(x, off);
        }
        if (is_mean && red_count > 0) acc /= (double)red_count;
        write_from_float(*out, oi, (float)acc);
    }
    (void)in_numel;
    return true;
}

} // namespace

bool run_builtin_kernel(KernelContext& ctx, std::string& error) {
    error.clear();
    if (!ctx.node) {
        error = "kernel context missing node";
        return false;
    }
    if (!ctx.inputs || !ctx.outputs) {
        error = "kernel context missing bindings";
        return false;
    }
    const GraphNode& node = *ctx.node;
    std::string op = canonical_op(node.op);

    if (op == "embedding") return kernel_embedding(ctx, error);
    if (op == "linear") return kernel_linear(ctx, error);
    if (op == "matmul") return kernel_matmul(ctx, error);
    if (op == "attention") return kernel_attention(ctx, error);
    if (op == "rope") return kernel_rope(ctx, error);
    if (op == "cross_entropy") return kernel_cross_entropy(ctx, error);
    if (op == "mse_loss" || op == "l1_loss") return kernel_mse_l1(ctx, error);
    if (op == "layernorm") return kernel_layernorm(ctx, error, false);
    if (op == "rmsnorm") return kernel_layernorm(ctx, error, true);
    if (op == "softmax") {
        bool log_sm = (node.op == "log_softmax");
        return kernel_softmax(ctx, error, log_sm);
    }
    if (op == "mean" || op == "sum") {
        return kernel_reduce(ctx, error, op == "mean");
    }
    if (op == "add" || op == "sub" || op == "mul" || op == "div" ||
        op == "bias_add" || op == "residual_add" || op == "add_scalar" ||
        op == "sub_scalar" || op == "mul_scalar" || op == "div_scalar") {
        return kernel_binary(ctx, error, op);
    }
    if (op == "transpose") return kernel_transpose(ctx, error);
    if (op == "reshape" || op == "flatten" || op == "identity") {
        if (!need_input(ctx, 1, error, node.op.c_str())) return false;
        Tensor* out = nullptr;
        if (!need_output(ctx, 0, out, error, node.op.c_str())) return false;
        const Tensor& x = *(*ctx.inputs)[0];
        uint64_t n = x.numel();
        if (!output_ok(*out, n, error, node.op.c_str())) return false;
        if (out->numel() != n) {
            error = "reshape/flatten: numel mismatch";
            return false;
        }
        for (uint64_t i = 0; i < n; ++i) write_from_float(*out, i, read_as_float(x, i));
        return true;
    }
    if (op == "concat") return kernel_concat(ctx, error);
    if (op == "slice") return kernel_slice(ctx, error);
    if (op == "gather") return kernel_gather(ctx, error);
    if (op == "cast") return kernel_cast(ctx, error);
    if (op == "quantize") return kernel_quantize(ctx, error);
    if (op == "dequantize") return kernel_dequantize(ctx, error);
    return kernel_unary(ctx, error, op);
}

} // namespace exec_impl
} // namespace runtime
} // namespace qwan
