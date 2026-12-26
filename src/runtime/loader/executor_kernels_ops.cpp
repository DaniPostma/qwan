#include "executor_internal.hpp"

namespace qwan {
namespace runtime {
namespace exec_impl {

namespace {

static bool need_in(const KernelContext& ctx, size_t n, std::string& err, const char* op) {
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

static bool need_out(const KernelContext& ctx, Tensor*& out, std::string& err,
                     const char* op) {
    if (!ctx.outputs || ctx.outputs->empty() || !(*ctx.outputs)[0]) {
        err = std::string(op) + ": missing output";
        return false;
    }
    out = (*ctx.outputs)[0];
    return true;
}

} // namespace

bool kernel_embedding(KernelContext& ctx, std::string& error) {
    if (!need_in(ctx, 2, error, "embedding")) return false;
    Tensor* out = nullptr;
    if (!need_out(ctx, out, error, "embedding")) return false;
    const Tensor& a = *(*ctx.inputs)[0];
    const Tensor& b = *(*ctx.inputs)[1];
    int wi = 0, ii = 1;
    std::string order;
    if (attr_string(*ctx.node, {"embedding_order"}, order)) {
        if (order == "indices_first") { wi = 1; ii = 0; }
        else if (order == "weight_first") { wi = 0; ii = 1; }
        else {
            error = "embedding: invalid embedding_order";
            return false;
        }
    } else if (!(a.shape.size() >= 2 && b.shape.size() <= 1)) {
        wi = 1;
        ii = 0;
    }
    const Tensor& weight = wi == 0 ? a : b;
    const Tensor& indices = ii == 0 ? a : b;
    if (weight.shape.size() < 2) {
        error = "embedding: weight must have rank >= 2";
        return false;
    }
    uint64_t vocab = weight.shape[0];
    uint64_t row_size = 1;
    for (size_t d = 1; d < weight.shape.size(); ++d) row_size *= weight.shape[d];
    uint64_t idx_count = indices.numel();
    uint64_t need = 0;
    if (!checked_mul(idx_count, row_size, need)) {
        error = "embedding: output size overflow";
        return false;
    }
    if (!output_ok(*out, need, error, "embedding")) return false;
    if (out->numel() != need) {
        error = "embedding: output numel mismatch";
        return false;
    }
    for (uint64_t i = 0; i < idx_count; ++i) {
        int64_t id = (int64_t)std::llround((double)read_as_float(indices, i));
        if (id < 0) id += (int64_t)vocab;
        if (id < 0 || (uint64_t)id >= vocab) {
            error = "embedding: index out of range";
            return false;
        }
        uint64_t base = (uint64_t)id * row_size;
        uint64_t dst = i * row_size;
        for (uint64_t d = 0; d < row_size; ++d) {
            write_from_float(*out, dst + d, read_as_float(weight, base + d));
        }
    }
    return true;
}

bool kernel_linear(KernelContext& ctx, std::string& error) {
    if (!need_in(ctx, 2, error, "linear")) return false;
    Tensor* out = nullptr;
    if (!need_out(ctx, out, error, "linear")) return false;
    const Tensor& x = *(*ctx.inputs)[0];
    const Tensor& w = *(*ctx.inputs)[1];
    const Tensor* bias = ctx.inputs->size() >= 3 ? (*ctx.inputs)[2] : nullptr;
    if (w.shape.size() != 2 || x.shape.empty()) {
        error = "linear: invalid x/weight rank";
        return false;
    }
    int64_t trans = 1;
    if (!attr_int(*ctx.node, {"transpose_weight", "transpose_b"}, trans)) {
        std::string layout;
        if (attr_string(*ctx.node, {"weight_layout"}, layout) && layout == "in_out") trans = 0;
    }
    uint64_t k = trans ? w.shape[1] : w.shape[0];
    uint64_t out_features = trans ? w.shape[0] : w.shape[1];
    if (x.shape.back() != k) {
        error = "linear: input feature dimension mismatch";
        return false;
    }
    uint64_t rows = 1;
    for (size_t d = 0; d + 1 < x.shape.size(); ++d) rows *= x.shape[d];
    uint64_t need = 0;
    if (!checked_mul(rows, out_features, need)) {
        error = "linear: output size overflow";
        return false;
    }
    if (!output_ok(*out, need, error, "linear")) return false;
    if (out->numel() != need) {
        error = "linear: output numel mismatch";
        return false;
    }
    if (bias && bias->numel() != 0 && bias->numel() != out_features && bias->numel() != 1) {
        error = "linear: bias size mismatch";
        return false;
    }
    for (uint64_t m = 0; m < rows; ++m) {
        uint64_t x_base = m * k;
        for (uint64_t o = 0; o < out_features; ++o) {
            float acc = 0.0f;
            for (uint64_t kk = 0; kk < k; ++kk) {
                uint64_t w_off = trans ? o * k + kk : kk * out_features + o;
                acc += read_as_float(x, x_base + kk) * read_as_float(w, w_off);
            }
            if (bias && bias->numel() != 0) {
                acc += read_as_float(*bias, bias->numel() == 1 ? 0 : o);
            }
            write_from_float(*out, m * out_features + o, acc);
        }
    }
    return true;
}

bool kernel_matmul(KernelContext& ctx, std::string& error) {
    if (!need_in(ctx, 2, error, "matmul")) return false;
    Tensor* out = nullptr;
    if (!need_out(ctx, out, error, "matmul")) return false;
    const Tensor& a = *(*ctx.inputs)[0];
    const Tensor& b = *(*ctx.inputs)[1];
    std::vector<uint64_t> ashape = a.shape;
    std::vector<uint64_t> bshape = b.shape;
    if (ashape.empty() || bshape.empty()) {
        error = "matmul: inputs must have rank >= 1";
        return false;
    }
    bool a_vec = ashape.size() == 1;
    bool b_vec = bshape.size() == 1;
    if (a_vec) ashape.insert(ashape.begin(), 1);
    if (b_vec) bshape.push_back(1);
    size_t ar = ashape.size(), br = bshape.size();
    uint64_t m = ashape[ar - 2], k = ashape[ar - 1];
    uint64_t bk = bshape[br - 2], n = bshape[br - 1];
    if (k != bk) {
        error = "matmul: inner dimensions mismatch";
        return false;
    }
    std::vector<uint64_t> ba(ashape.begin(), ashape.end() - 2);
    std::vector<uint64_t> bb(bshape.begin(), bshape.end() - 2);
    std::vector<uint64_t> bout;
    if (!broadcast_shape(ba, bb, bout)) {
        error = "matmul: batch dims not broadcastable";
        return false;
    }
    uint64_t batch_num = 1;
    for (uint64_t d : bout) batch_num *= d;
    uint64_t per = 1;
    if (!a_vec && !b_vec) per = m * n;
    else if (!a_vec) per = m;
    else if (!b_vec) per = n;
    uint64_t need = batch_num * per;
    if (!output_ok(*out, need, error, "matmul")) return false;
    if (out->numel() != need) {
        error = "matmul: output numel mismatch";
        return false;
    }
    for (uint64_t bi = 0; bi < batch_num; ++bi) {
        uint64_t ab = broadcast_offset(bi, bout, ba);
        uint64_t bb_b = broadcast_offset(bi, bout, bb);
        uint64_t a_base = ab * m * k;
        uint64_t b_base = bb_b * k * n;
        for (uint64_t mi = 0; mi < m; ++mi) {
            for (uint64_t ni = 0; ni < n; ++ni) {
                float acc = 0.0f;
                for (uint64_t ki = 0; ki < k; ++ki) {
                    acc += read_as_float(a, a_base + mi * k + ki) *
                           read_as_float(b, b_base + ki * n + ni);
                }
                uint64_t oi;
                if (a_vec && b_vec) oi = bi;
                else if (a_vec) oi = bi * n + ni;
                else if (b_vec) oi = bi * m + mi;
                else oi = (bi * m + mi) * n + ni;
                write_from_float(*out, oi, acc);
            }
        }
    }
    return true;
}

bool kernel_attention(KernelContext& ctx, std::string& error) {
    if (!need_in(ctx, 3, error, "attention")) return false;
    Tensor* out = nullptr;
    if (!need_out(ctx, out, error, "attention")) return false;
    const Tensor& q = *(*ctx.inputs)[0];
    const Tensor& k = *(*ctx.inputs)[1];
    const Tensor& v = *(*ctx.inputs)[2];
    const Tensor* mask = ctx.inputs->size() >= 4 ? (*ctx.inputs)[3] : nullptr;
    size_t r = q.shape.size();
    if (r < 2 || k.shape.size() != r || v.shape.size() != r) {
        error = "attention: q/k/v ranks must match and be >= 2";
        return false;
    }
    uint64_t seq_q = q.shape[r - 2];
    uint64_t d = q.shape[r - 1];
    uint64_t seq_k = k.shape[r - 2];
    uint64_t dv = v.shape[r - 1];
    if (d == 0) {
        error = "attention: head dim is 0";
        return false;
    }
    if (k.shape[r - 1] != d) {
        error = "attention: q/k head dim mismatch";
        return false;
    }
    if (v.shape[r - 2] != seq_k) {
        error = "attention: k/v sequence length mismatch";
        return false;
    }
    uint64_t batch = 1;
    for (size_t i = 0; i + 2 < r; ++i) {
        if (q.shape[i] != k.shape[i] || k.shape[i] != v.shape[i]) {
            error = "attention: batch dimensions must match";
            return false;
        }
        batch *= q.shape[i];
    }
    uint64_t need = batch * seq_q * dv;
    if (!output_ok(*out, need, error, "attention")) return false;
    if (out->numel() != need) {
        error = "attention: output numel mismatch";
        return false;
    }
    double scale = 1.0 / std::sqrt((double)d);
    attr_float(*ctx.node, {"scale"}, scale);
    int64_t causal = 0;
    attr_int(*ctx.node, {"causal", "is_causal"}, causal);
    int64_t mask_bool = 0;
    attr_int(*ctx.node, {"mask_is_bool", "boolean_mask"}, mask_bool);

    std::vector<uint64_t> score_shape(q.shape.begin(), q.shape.end());
    score_shape[r - 1] = seq_k;
    std::vector<uint64_t> mask_shape;
    bool mask_ok = false;
    if (mask) {
        std::vector<uint64_t> bcast;
        if (mask->shape == score_shape) {
            mask_ok = true;
        } else if (broadcast_shape(mask->shape, score_shape, bcast) && bcast == score_shape) {
            mask_ok = true;
        } else if (mask->numel() == 1) {
            mask_ok = true;
        } else {
            error = "attention: mask shape is not broadcastable to [.., seq_q, seq_k]";
            return false;
        }
    }
    std::vector<float> scores(seq_k, 0.0f);
    for (uint64_t b = 0; b < batch; ++b) {
        uint64_t q_base = b * seq_q * d;
        uint64_t k_base = b * seq_k * d;
        uint64_t v_base = b * seq_k * dv;
        uint64_t out_base = b * seq_q * dv;
        for (uint64_t qi = 0; qi < seq_q; ++qi) {
            for (uint64_t kj = 0; kj < seq_k; ++kj) {
                if (causal && kj > qi) {
                    scores[kj] = -FLT_MAX;
                    continue;
                }
                float dot = 0.0f;
                for (uint64_t di = 0; di < d; ++di) {
                    dot += read_as_float(q, q_base + qi * d + di) *
                           read_as_float(k, k_base + kj * d + di);
                }
                float sc = (float)((double)dot * scale);
                if (mask) {
                    uint64_t moff = 0;
                    if (mask->numel() != 1) {
                        uint64_t score_flat = (b * seq_q + qi) * seq_k + kj;
                        moff = broadcast_offset(score_flat, score_shape, mask->shape);
                    }
                    float mv = read_as_float(*mask, moff);
                    if (mask_bool) {
                        if (mv == 0.0f) sc = -FLT_MAX;
                    } else {
                        sc += mv;
                    }
                }
                scores[kj] = sc;
            }
            float maxv = -FLT_MAX;
            for (uint64_t kj = 0; kj < seq_k; ++kj) maxv = std::max(maxv, scores[kj]);
            double sum = 0.0;
            for (uint64_t kj = 0; kj < seq_k; ++kj) {
                float e = (scores[kj] <= -FLT_MAX / 2) ? 0.0f
                                                       : (float)std::exp((double)scores[kj] - maxv);
                scores[kj] = e;
                sum += e;
            }
            if (sum <= 0.0) {
                error = "attention: softmax sum is zero";
                return false;
            }
            for (uint64_t dvj = 0; dvj < dv; ++dvj) {
                double acc = 0.0;
                for (uint64_t kj = 0; kj < seq_k; ++kj) {
                    acc += ((double)scores[kj] / sum) *
                           (double)read_as_float(v, v_base + kj * dv + dvj);
                }
                write_from_float(*out, out_base + qi * dv + dvj, (float)acc);
            }
        }
    }
    return true;
}

bool kernel_rope(KernelContext& ctx, std::string& error) {
    if (!need_in(ctx, 1, error, "rope")) return false;
    Tensor* out = nullptr;
    if (!need_out(ctx, out, error, "rope")) return false;
    const Tensor& x = *(*ctx.inputs)[0];
    const Tensor* pos_t = ctx.inputs->size() >= 2 ? (*ctx.inputs)[1] : nullptr;
    if (x.shape.empty()) {
        error = "rope: input must have rank >= 1";
        return false;
    }
    uint64_t d = x.shape.back();
    if (d == 0) return output_ok(*out, 0, error, "rope");
    int64_t rot = (int64_t)d;
    attr_int(*ctx.node, {"dim", "rotary_dim", "head_dim"}, rot);
    if (rot <= 0 || (uint64_t)rot > d || (rot % 2) != 0) {
        error = "rope: rotary dim must be positive even <= last dim";
        return false;
    }
    double base = 10000.0;
    attr_float(*ctx.node, {"base", "theta"}, base);
    if (base <= 1.0) {
        error = "rope: base must be > 1";
        return false;
    }
    int64_t pos_offset = 0;
    attr_int(*ctx.node, {"position_offset", "offset"}, pos_offset);
    uint64_t n = x.numel();
    if (!output_ok(*out, n, error, "rope")) return false;
    if (out->numel() != n) {
        error = "rope: output numel mismatch";
        return false;
    }
    uint64_t rows = n / d;
    uint64_t half = (uint64_t)rot / 2;
    for (uint64_t r = 0; r < rows; ++r) {
        double pos = (double)r;
        if (pos_t && pos_t->numel() > 0) {
            uint64_t pi = (pos_t->numel() == 1) ? 0 : (r % pos_t->numel());
            pos = (double)read_as_float(*pos_t, pi);
        }
        pos += (double)pos_offset;
        uint64_t base_off = r * d;
        for (uint64_t i = 0; i < half; ++i) {
            double freq = std::pow(base, -2.0 * (double)i / (double)rot);
            double angle = pos * freq;
            float c = (float)std::cos(angle);
            float s = (float)std::sin(angle);
            float v0 = read_as_float(x, base_off + i);
            float v1 = read_as_float(x, base_off + i + half);
            write_from_float(*out, base_off + i, v0 * c - v1 * s);
            write_from_float(*out, base_off + i + half, v0 * s + v1 * c);
        }
        for (uint64_t i = (uint64_t)rot; i < d; ++i) {
            write_from_float(*out, base_off + i, read_as_float(x, base_off + i));
        }
    }
    return true;
}

bool kernel_cross_entropy(KernelContext& ctx, std::string& error) {
    if (!need_in(ctx, 2, error, "cross_entropy")) return false;
    Tensor* out = nullptr;
    if (!need_out(ctx, out, error, "cross_entropy")) return false;
    const Tensor& logits = *(*ctx.inputs)[0];
    const Tensor& targets = *(*ctx.inputs)[1];
    if (logits.shape.empty()) {
        error = "cross_entropy: logits must have rank >= 1";
        return false;
    }
    uint64_t c = logits.shape.back();
    if (c == 0) {
        error = "cross_entropy: class count is 0";
        return false;
    }
    uint64_t numel = logits.numel();
    uint64_t n = numel / c;
    bool none = false;
    bool mean = reduction_is_mean(*ctx.node, none);
    uint64_t out_need = none ? n : 1;
    if (!output_ok(*out, out_need, error, "cross_entropy")) return false;
    bool class_index = targets.numel() == n;
    bool one_hot = targets.numel() == numel;
    if (!class_index && !one_hot) {
        error = "cross_entropy: target shape incompatible with logits";
        return false;
    }
    double total = 0.0;
    for (uint64_t row = 0; row < n; ++row) {
        uint64_t base = row * c;
        float maxv = -FLT_MAX;
        for (uint64_t j = 0; j < c; ++j) {
            maxv = std::max(maxv, read_as_float(logits, base + j));
        }
        double sum = 0.0;
        for (uint64_t j = 0; j < c; ++j) {
            sum += std::exp((double)read_as_float(logits, base + j) - maxv);
        }
        if (sum <= 0.0) {
            error = "cross_entropy: exp sum is zero";
            return false;
        }
        double lse = (double)maxv + std::log(sum);
        double loss = 0.0;
        if (class_index) {
            int64_t t = (int64_t)std::llround(
                (double)read_as_float(targets, targets.numel() == 1 ? 0 : row));
            if (t < 0) t += (int64_t)c;
            if (t < 0 || (uint64_t)t >= c) {
                error = "cross_entropy: class index out of range";
                return false;
            }
            loss = lse - (double)read_as_float(logits, base + (uint64_t)t);
        } else {
            double acc = 0.0;
            for (uint64_t j = 0; j < c; ++j) {
                double t = (double)read_as_float(targets, base + j);
                acc += t * (lse - (double)read_as_float(logits, base + j));
            }
            loss = acc;
        }
        if (none) {
            write_from_float(*out, row, (float)loss);
        } else {
            total += loss;
        }
    }
    if (!none) {
        double res = mean ? (n == 0 ? 0.0 : total / (double)n) : total;
        write_from_float(*out, 0, (float)res);
    }
    return true;
}

bool kernel_mse_l1(KernelContext& ctx, std::string& error) {
    if (!need_in(ctx, 2, error, "loss")) return false;
    Tensor* out = nullptr;
    if (!need_out(ctx, out, error, "loss")) return false;
    const Tensor& pred = *(*ctx.inputs)[0];
    const Tensor& target = *(*ctx.inputs)[1];
    bool is_l1 = canonical_op(ctx.node->op) == "l1_loss";
    bool none = false;
    bool mean = reduction_is_mean(*ctx.node, none);
    std::vector<uint64_t> bshape;
    if (!broadcast_shape(pred.shape, target.shape, bshape)) {
        error = "loss: shapes not broadcastable";
        return false;
    }
    uint64_t bnumel = 1;
    for (uint64_t d : bshape) bnumel *= d;
    uint64_t out_need = none ? bnumel : 1;
    if (!output_ok(*out, out_need, error, "loss")) return false;
    double total = 0.0;
    for (uint64_t i = 0; i < bnumel; ++i) {
        uint64_t po = pred.numel() == 1 ? 0 : broadcast_offset(i, bshape, pred.shape);
        uint64_t to = target.numel() == 1 ? 0 : broadcast_offset(i, bshape, target.shape);
        double diff = (double)read_as_float(pred, po) - (double)read_as_float(target, to);
        double loss = is_l1 ? std::fabs(diff) : diff * diff;
        if (none) {
            write_from_float(*out, i, (float)loss);
        } else {
            total += loss;
        }
    }
    if (!none) {
        double res = mean ? (bnumel == 0 ? 0.0 : total / (double)bnumel) : total;
        write_from_float(*out, 0, (float)res);
    }
    return true;
}

} // namespace exec_impl
} // namespace runtime
} // namespace qwan
