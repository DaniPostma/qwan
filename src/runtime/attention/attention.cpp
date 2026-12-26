#include "attention.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <vector>

namespace qwan {
namespace runtime {
namespace attention {

namespace {

inline float neg_inf() { return -std::numeric_limits<float>::infinity(); }

bool validate_mask_shape(const AttentionMask* mask, std::size_t B,
                         std::size_t Tq, std::size_t Tk) {
    if (!mask) return true;
    if (mask->past_len < 0) return false;
    if (mask->key_padding != nullptr) {
        if (mask->key_padding_batch != B || mask->key_padding_len != Tk)
            return false;
    }
    if (mask->additive != nullptr) {
        if (mask->additive_batch != B || mask->additive_q != Tq ||
            mask->additive_k != Tk)
            return false;
    }
    return true;
}

struct CoreShape {
    int64_t B = 0;
    int64_t Tq = 0;
    int64_t Tk = 0;
    int64_t H = 0;
    int64_t Hkv = 0;
    int64_t D = 0;
};

Status read_core_shape(const AttentionConfig& cfg, const TensorView& q,
                       const TensorView& k, const TensorView& v,
                       CoreShape& s) {
    if (!is_valid_config(cfg)) return Status::InvalidArgument;
    if (q.ndim() != 4 || k.ndim() != 4 || v.ndim() != 4)
        return Status::ShapeMismatch;
    s.H = cfg.num_heads;
    s.Hkv = cfg.resolve_kv_heads();
    s.D = cfg.head_dim;
    if (static_cast<int64_t>(q.shape[2]) != s.H ||
        static_cast<int64_t>(q.shape[3]) != s.D)
        return Status::ShapeMismatch;
    if (static_cast<int64_t>(k.shape[2]) != s.Hkv ||
        static_cast<int64_t>(k.shape[3]) != s.D ||
        static_cast<int64_t>(v.shape[2]) != s.Hkv ||
        static_cast<int64_t>(v.shape[3]) != s.D)
        return Status::ShapeMismatch;
    if (k.shape[0] != q.shape[0] || v.shape[0] != q.shape[0] ||
        k.shape[1] != v.shape[1])
        return Status::ShapeMismatch;
    s.B = static_cast<int64_t>(q.shape[0]);
    s.Tq = static_cast<int64_t>(q.shape[1]);
    s.Tk = static_cast<int64_t>(k.shape[1]);
    if (!q.valid() || !k.valid() || !v.valid()) return Status::InvalidArgument;
    return Status::Ok;
}

// Computes attention weights for one query row into probs (length Tk),
// applying masks, stable softmax, and deterministic dropout. Returns the
// post-dropout probabilities (already scaled by 1/(1-p)) in probs.
void compute_row_probs(const AttentionConfig& cfg, const AttentionMask* mask,
                       int64_t b, int64_t h, int64_t i, int64_t B, int64_t Tq,
                       int64_t Tk, const float* qrow, const float* kbase,
                       std::vector<float>& logits, std::vector<float>& probs) {
    (void)B;
    (void)Tq;
    const int64_t Hkv = cfg.resolve_kv_heads();
    const int64_t D = cfg.head_dim;
    const float scale = cfg.resolved_scale();
    const int64_t qpos =
        (mask ? mask->past_len : 0) + i;
    const float* khead = kbase;
    const bool has_kp = mask && mask->key_padding;
    const bool has_add = mask && mask->additive;

    float maxv = neg_inf();
    for (int64_t j = 0; j < Tk; ++j) {
        bool blocked = false;
        if (cfg.causal && j > qpos) blocked = true;
        if (!blocked && has_kp &&
            mask->key_padding[static_cast<std::size_t>(b * Tk + j)] != 0)
            blocked = true;
        float val = neg_inf();
        if (!blocked) {
            const float* krow = khead + j * Hkv * D;
            float dot = 0.0f;
            for (int64_t d = 0; d < D; ++d) dot += qrow[d] * krow[d];
            val = dot * scale;
            if (has_add) {
                const float add =
                    mask->additive[static_cast<std::size_t>(
                        (b * Tq + i) * Tk + j)];
                if (std::isinf(add) && add < 0.0f) {
                    blocked = true;
                    val = neg_inf();
                } else {
                    val += add;
                }
            }
        }
        (void)blocked;
        logits[static_cast<std::size_t>(j)] = val;
        if (val > maxv) maxv = val;
    }

    if (maxv == neg_inf() || !std::isfinite(maxv)) {
        std::fill(probs.begin(), probs.end(), 0.0f);
        return;
    }

    float sum = 0.0f;
    for (int64_t j = 0; j < Tk; ++j) {
        const float v = logits[static_cast<std::size_t>(j)];
        if (v == neg_inf()) {
            probs[static_cast<std::size_t>(j)] = 0.0f;
        } else {
            const float e = std::exp(v - maxv);
            probs[static_cast<std::size_t>(j)] = e;
            sum += e;
        }
    }
    if (!(sum > 0.0f) || !std::isfinite(sum)) {
        std::fill(probs.begin(), probs.end(), 0.0f);
        return;
    }
    const float inv_sum = 1.0f / sum;
    const float drop = cfg.dropout;
    const float inv_keep = drop > 0.0f ? (1.0f / (1.0f - drop)) : 1.0f;
    for (int64_t j = 0; j < Tk; ++j) {
        float p = probs[static_cast<std::size_t>(j)] * inv_sum;
        if (drop > 0.0f && p > 0.0f) {
            const float u = deterministic_uniform(
                cfg.dropout_seed, static_cast<uint64_t>(b),
                static_cast<uint64_t>(h), static_cast<uint64_t>(i),
                static_cast<uint64_t>(j));
            if (u < drop)
                p = 0.0f;
            else
                p *= inv_keep;
        }
        probs[static_cast<std::size_t>(j)] = p;
    }
}

bool check_layer_shape(const LinearLayer& l, int64_t in, int64_t out) {
    if (l.in_features != in || l.out_features != out) return false;
    if (l.weight == nullptr && in != out) return false;
    if (l.weight == nullptr) return true;
    return true;
}

void linear_forward_raw(const LinearLayer& l, const float* x, int64_t N,
                        float* y) {
    const int64_t in = l.in_features;
    const int64_t out = l.out_features;
    if (l.weight == nullptr) {
        for (int64_t n = 0; n < N; ++n) {
            for (int64_t o = 0; o < out; ++o) {
                float v = x[n * in + o];
                if (l.bias) v += l.bias[o];
                y[n * out + o] = v;
            }
        }
        return;
    }
    for (int64_t n = 0; n < N; ++n) {
        const float* xr = x + n * in;
        float* yr = y + n * out;
        for (int64_t o = 0; o < out; ++o) {
            const float* wr = l.weight + o * in;
            float acc = 0.0f;
            for (int64_t i = 0; i < in; ++i) acc += xr[i] * wr[i];
            if (l.bias) acc += l.bias[o];
            yr[o] = acc;
        }
    }
}

// dx += dy * W  (dy [N,out], W [out,in], dx [N,in]).
void linear_backward_input(const LinearLayer& l, const float* dy, int64_t N,
                           float* dx) {
    const int64_t in = l.in_features;
    const int64_t out = l.out_features;
    if (l.weight == nullptr) {
        for (int64_t n = 0; n < N; ++n) {
            for (int64_t i = 0; i < in; ++i)
                dx[n * in + i] += dy[n * out + i];
        }
        return;
    }
    for (int64_t n = 0; n < N; ++n) {
        const float* dyr = dy + n * out;
        float* dxr = dx + n * in;
        for (int64_t i = 0; i < in; ++i) {
            float acc = 0.0f;
            for (int64_t o = 0; o < out; ++o)
                acc += dyr[o] * l.weight[o * in + i];
            dxr[i] += acc;
        }
    }
}

// Accumulates weight/bias gradients (caller zeroes buffers).
void linear_backward_weight(const LinearLayer& l, const float* x,
                            const float* dy, int64_t N,
                            const LinearGrad* grad) {
    if (!grad) return;
    const int64_t in = l.in_features;
    const int64_t out = l.out_features;
    if (l.weight != nullptr && grad->weight_grad != nullptr) {
        for (int64_t o = 0; o < out; ++o) {
            float* dw = grad->weight_grad + o * in;
            for (int64_t i = 0; i < in; ++i) {
                float acc = 0.0f;
                for (int64_t n = 0; n < N; ++n)
                    acc += dy[n * out + o] * x[n * in + i];
                dw[i] += acc;
            }
        }
    }
    if (l.bias != nullptr && grad->bias_grad != nullptr) {
        for (int64_t o = 0; o < out; ++o) {
            float acc = 0.0f;
            for (int64_t n = 0; n < N; ++n) acc += dy[n * out + o];
            grad->bias_grad[o] += acc;
        }
    }
}

// Validates optional projection layers, allowing all-zero identity layers.
bool normalize_layer(LinearLayer l, int64_t in, int64_t out, LinearLayer& res) {
    if (l.weight == nullptr && l.bias == nullptr && l.in_features == 0 &&
        l.out_features == 0) {
        l.in_features = in;
        l.out_features = out;
    }
    if (!check_layer_shape(l, in, out)) return false;
    res = l;
    return true;
}

bool normalize_projections(const AttentionConfig& cfg,
                           const AttentionProjectionParams* proj,
                           int64_t d_model, AttentionProjectionParams& out) {
    if (!proj) return true;
    if (proj->d_model != d_model) return false;
    if (!normalize_layer(proj->q, d_model, d_model, out.q)) return false;
    if (!normalize_layer(proj->k, d_model, cfg.kv_dim(), out.k)) return false;
    if (!normalize_layer(proj->v, d_model, cfg.kv_dim(), out.v)) return false;
    if (!normalize_layer(proj->o, d_model, d_model, out.o)) return false;
    out.d_model = d_model;
    return true;
}

void fill_cache(AttentionCache* cache, const CoreShape& s,
                const TensorView& q, const TensorView& k, const TensorView& v,
                bool has_projection) {
    if (!cache) return;
    cache->batch = s.B;
    cache->q_len = s.Tq;
    cache->k_len = s.Tk;
    cache->num_heads = s.H;
    cache->num_kv_heads = s.Hkv;
    cache->head_dim = s.D;
    cache->has_projection = has_projection;
    const std::size_t qn = static_cast<std::size_t>(s.B * s.Tq * s.H * s.D);
    const std::size_t kn = static_cast<std::size_t>(s.B * s.Tk * s.Hkv * s.D);
    cache->q.assign(q.data, q.data + qn);
    cache->k.assign(k.data, k.data + kn);
    cache->v.assign(v.data, v.data + kn);
}

}  // namespace

Status validate_attention_config(const AttentionConfig& cfg) {
    return is_valid_config(cfg) ? Status::Ok : Status::InvalidArgument;
}

Status projected_attention_forward(const AttentionConfig& cfg,
                                   const TensorView& q,
                                   const TensorView& k,
                                   const TensorView& v,
                                   const AttentionMask* mask,
                                   const MutableTensorView& out) {
    CoreShape s;
    const Status st = read_core_shape(cfg, q, k, v, s);
    if (!is_ok(st)) return st;
    if (!out.valid()) return Status::InvalidArgument;
    if (out.numel() !=
        static_cast<std::size_t>(s.B * s.Tq * s.H * s.D))
        return Status::ShapeMismatch;
    if (!validate_mask_shape(mask, static_cast<std::size_t>(s.B),
                             static_cast<std::size_t>(s.Tq),
                             static_cast<std::size_t>(s.Tk)))
        return Status::InvalidArgument;

    const int64_t H = s.H;
    const int64_t Hkv = s.Hkv;
    const int64_t D = s.D;
    const int64_t group = H / Hkv;
    const int64_t B = s.B;
    const int64_t Tq = s.Tq;
    const int64_t Tk = s.Tk;

    std::fill(out.data, out.data + out.numel(), 0.0f);
    std::vector<float> logits(static_cast<std::size_t>(Tk));
    std::vector<float> probs(static_cast<std::size_t>(Tk));

    for (int64_t b = 0; b < B; ++b) {
        for (int64_t h = 0; h < H; ++h) {
            const int64_t kvh = h / group;
            const float* kbase = k.data + (b * Tk * Hkv + kvh) * D;
            const float* vbase = v.data + (b * Tk * Hkv + kvh) * D;
            for (int64_t i = 0; i < Tq; ++i) {
                const float* qrow =
                    q.data + ((b * Tq + i) * H + h) * D;
                compute_row_probs(cfg, mask, b, h, i, B, Tq, Tk, qrow,
                                  kbase, logits, probs);
                float* orow = out.data + ((b * Tq + i) * H + h) * D;
                for (int64_t d = 0; d < D; ++d) orow[d] = 0.0f;
                for (int64_t j = 0; j < Tk; ++j) {
                    const float p = probs[static_cast<std::size_t>(j)];
                    if (p == 0.0f) continue;
                    const float* vrow = vbase + j * Hkv * D;
                    for (int64_t d = 0; d < D; ++d)
                        orow[d] += p * vrow[d];
                }
            }
        }
    }
    return Status::Ok;
}

Status projected_attention_backward(const AttentionConfig& cfg,
                                    const TensorView& q,
                                    const TensorView& k,
                                    const TensorView& v,
                                    const AttentionMask* mask,
                                    const TensorView& grad_out,
                                    const MutableTensorView& grad_q,
                                    const MutableTensorView& grad_k,
                                    const MutableTensorView& grad_v) {
    CoreShape s;
    const Status st = read_core_shape(cfg, q, k, v, s);
    if (!is_ok(st)) return st;
    if (!grad_out.valid() || !grad_q.valid() || !grad_k.valid() ||
        !grad_v.valid())
        return Status::InvalidArgument;
    if (grad_out.numel() !=
            static_cast<std::size_t>(s.B * s.Tq * s.H * s.D) ||
        grad_q.numel() != static_cast<std::size_t>(s.B * s.Tq * s.H * s.D) ||
        grad_k.numel() != static_cast<std::size_t>(s.B * s.Tk * s.Hkv * s.D) ||
        grad_v.numel() != static_cast<std::size_t>(s.B * s.Tk * s.Hkv * s.D))
        return Status::ShapeMismatch;
    if (!validate_mask_shape(mask, static_cast<std::size_t>(s.B),
                             static_cast<std::size_t>(s.Tq),
                             static_cast<std::size_t>(s.Tk)))
        return Status::InvalidArgument;

    const int64_t H = s.H;
    const int64_t Hkv = s.Hkv;
    const int64_t D = s.D;
    const int64_t group = H / Hkv;
    const int64_t B = s.B;
    const int64_t Tq = s.Tq;
    const int64_t Tk = s.Tk;
    const float scale = cfg.resolved_scale();

    std::fill(grad_q.data, grad_q.data + grad_q.numel(), 0.0f);
    std::fill(grad_k.data, grad_k.data + grad_k.numel(), 0.0f);
    std::fill(grad_v.data, grad_v.data + grad_v.numel(), 0.0f);

    std::vector<float> logits(static_cast<std::size_t>(Tk));
    std::vector<float> probs(static_cast<std::size_t>(Tk));
    std::vector<float> dp(static_cast<std::size_t>(Tk));
    std::vector<float> dlog(static_cast<std::size_t>(Tk));

    for (int64_t b = 0; b < B; ++b) {
        for (int64_t h = 0; h < H; ++h) {
            const int64_t kvh = h / group;
            const float* kbase = k.data + (b * Tk * Hkv + kvh) * D;
            const float* vbase = v.data + (b * Tk * Hkv + kvh) * D;
            for (int64_t i = 0; i < Tq; ++i) {
                const float* qrow =
                    q.data + ((b * Tq + i) * H + h) * D;
                const float* gorow =
                    grad_out.data + ((b * Tq + i) * H + h) * D;
                compute_row_probs(cfg, mask, b, h, i, B, Tq, Tk, qrow,
                                  kbase, logits, probs);

                float row_dot = 0.0f;
                for (int64_t j = 0; j < Tk; ++j) {
                    const float p = probs[static_cast<std::size_t>(j)];
                    float dot = 0.0f;
                    if (p != 0.0f) {
                        const float* vrow = vbase + j * Hkv * D;
                        for (int64_t d = 0; d < D; ++d)
                            dot += gorow[d] * vrow[d];
                    }
                    dp[static_cast<std::size_t>(j)] = dot;
                    row_dot += dot * p;
                }
                for (int64_t j = 0; j < Tk; ++j) {
                    const float p = probs[static_cast<std::size_t>(j)];
                    dlog[static_cast<std::size_t>(j)] =
                        p * (dp[static_cast<std::size_t>(j)] - row_dot) * scale;
                }

                float* dqrow =
                    grad_q.data + ((b * Tq + i) * H + h) * D;
                for (int64_t j = 0; j < Tk; ++j) {
                    const float p = probs[static_cast<std::size_t>(j)];
                    if (p != 0.0f) {
                        float* dvrow =
                            grad_v.data + ((b * Tk + j) * Hkv + kvh) * D;
                        for (int64_t d = 0; d < D; ++d)
                            dvrow[d] += p * gorow[d];
                    }
                    const float dl = dlog[static_cast<std::size_t>(j)];
                    if (dl != 0.0f) {
                        const float* krow = kbase + j * Hkv * D;
                        float* dkrow =
                            grad_k.data + ((b * Tk + j) * Hkv + kvh) * D;
                        for (int64_t d = 0; d < D; ++d) {
                            dqrow[d] += dl * krow[d];
                            dkrow[d] += dl * qrow[d];
                        }
                    }
                }
            }
        }
    }
    return Status::Ok;
}

// ---------------------------------------------------------------------------
// Fused self-attention forward/backward
// ---------------------------------------------------------------------------

Status multi_head_self_attention_forward(const AttentionConfig& cfg,
                                         const TensorView& x,
                                         const AttentionProjectionParams* proj,
                                         const AttentionMask* mask,
                                         const MutableTensorView& out,
                                         AttentionCache* cache) {
    if (!is_valid_config(cfg)) return Status::InvalidArgument;
    if (x.ndim() != 3) return Status::ShapeMismatch;
    const int64_t B = static_cast<int64_t>(x.shape[0]);
    const int64_t T = static_cast<int64_t>(x.shape[1]);
    const int64_t d_model = cfg.d_model();
    const int64_t kv_dim = cfg.kv_dim();
    const int64_t H = cfg.num_heads;
    const int64_t Hkv = cfg.resolve_kv_heads();
    const int64_t D = cfg.head_dim;

    if (!x.valid()) return Status::InvalidArgument;
    if (static_cast<int64_t>(x.shape[2]) != d_model)
        return Status::ShapeMismatch;
    if (out.numel() != static_cast<std::size_t>(B * T * d_model))
        return Status::ShapeMismatch;
    if (!out.valid()) return Status::InvalidArgument;

    if (proj == nullptr) {
        if (Hkv != H) return Status::Unsupported;
        TensorView qv(x.data, {static_cast<std::size_t>(B),
                               static_cast<std::size_t>(T),
                               static_cast<std::size_t>(H),
                               static_cast<std::size_t>(D)});
        const Status st = projected_attention_forward(cfg, qv, qv, qv, mask, out);
        if (!is_ok(st)) return st;
        fill_cache(cache, CoreShape{B, T, T, H, Hkv, D}, qv, qv, qv, false);
        return Status::Ok;
    }

    AttentionProjectionParams p;
    if (!normalize_projections(cfg, proj, d_model, p))
        return Status::InvalidArgument;

    const int64_t N = B * T;
    std::vector<float> qbuf(static_cast<std::size_t>(N * d_model));
    std::vector<float> kbuf(static_cast<std::size_t>(N * kv_dim));
    std::vector<float> vbuf(static_cast<std::size_t>(N * kv_dim));
    linear_forward_raw(p.q, x.data, N, qbuf.data());
    linear_forward_raw(p.k, x.data, N, kbuf.data());
    linear_forward_raw(p.v, x.data, N, vbuf.data());

    TensorView qv(qbuf.data(), {static_cast<std::size_t>(B),
                                static_cast<std::size_t>(T),
                                static_cast<std::size_t>(H),
                                static_cast<std::size_t>(D)});
    TensorView kv(kbuf.data(), {static_cast<std::size_t>(B),
                                static_cast<std::size_t>(T),
                                static_cast<std::size_t>(Hkv),
                                static_cast<std::size_t>(D)});
    TensorView vv(vbuf.data(), {static_cast<std::size_t>(B),
                                static_cast<std::size_t>(T),
                                static_cast<std::size_t>(Hkv),
                                static_cast<std::size_t>(D)});

    std::vector<float> comb(static_cast<std::size_t>(N * d_model));
    MutableTensorView cv(comb.data(), {static_cast<std::size_t>(B),
                                       static_cast<std::size_t>(T),
                                       static_cast<std::size_t>(H),
                                       static_cast<std::size_t>(D)});
    const Status st = projected_attention_forward(cfg, qv, kv, vv, mask, cv);
    if (!is_ok(st)) return st;
    linear_forward_raw(p.o, comb.data(), N, out.data);
    fill_cache(cache, CoreShape{B, T, T, H, Hkv, D}, qv, kv, vv, true);
    return Status::Ok;
}

Status multi_head_self_attention_backward(
    const AttentionConfig& cfg, const TensorView& x,
    const AttentionProjectionParams* proj, const AttentionMask* mask,
    const AttentionCache* cache, const TensorView& grad_out,
    const MutableTensorView& grad_x, AttentionProjectionGrads* grad_proj) {
    if (!is_valid_config(cfg)) return Status::InvalidArgument;
    if (x.ndim() != 3) return Status::ShapeMismatch;
    const int64_t B = static_cast<int64_t>(x.shape[0]);
    const int64_t T = static_cast<int64_t>(x.shape[1]);
    const int64_t d_model = cfg.d_model();
    const int64_t kv_dim = cfg.kv_dim();
    const int64_t H = cfg.num_heads;
    const int64_t Hkv = cfg.resolve_kv_heads();
    const int64_t D = cfg.head_dim;
    if (!x.valid()) return Status::InvalidArgument;
    if (static_cast<int64_t>(x.shape[2]) != d_model)
        return Status::ShapeMismatch;
    if (!grad_out.valid() || !grad_x.valid()) return Status::InvalidArgument;
    if (grad_out.numel() != static_cast<std::size_t>(B * T * d_model) ||
        grad_x.numel() != static_cast<std::size_t>(B * T * d_model))
        return Status::ShapeMismatch;

    AttentionProjectionParams p;
    if (proj != nullptr) {
        if (!normalize_projections(cfg, proj, d_model, p))
            return Status::InvalidArgument;
    } else if (Hkv != H) {
        return Status::Unsupported;
    }

    const int64_t N = B * T;
    std::vector<float> qbuf, kbuf, vbuf;
    const float* qptr = nullptr;
    const float* kptr = nullptr;
    const float* vptr = nullptr;
    bool from_cache = cache && cache->valid() &&
                      cache->batch == B && cache->q_len == T &&
                      cache->k_len == T && cache->num_heads == H &&
                      cache->num_kv_heads == Hkv && cache->head_dim == D &&
                      cache->q.size() ==
                          static_cast<std::size_t>(B * T * H * D) &&
                      cache->k.size() ==
                          static_cast<std::size_t>(B * T * Hkv * D) &&
                      cache->v.size() ==
                          static_cast<std::size_t>(B * T * Hkv * D) &&
                      cache->has_projection == (proj != nullptr) &&
                      (proj != nullptr || Hkv == H);
    if (from_cache) {
        qptr = cache->q.data();
        kptr = cache->k.data();
        vptr = cache->v.data();
    } else if (proj != nullptr) {
        qbuf.resize(static_cast<std::size_t>(N * d_model));
        kbuf.resize(static_cast<std::size_t>(N * kv_dim));
        vbuf.resize(static_cast<std::size_t>(N * kv_dim));
        linear_forward_raw(p.q, x.data, N, qbuf.data());
        linear_forward_raw(p.k, x.data, N, kbuf.data());
        linear_forward_raw(p.v, x.data, N, vbuf.data());
        qptr = qbuf.data();
        kptr = kbuf.data();
        vptr = vbuf.data();
    } else {
        qptr = kptr = vptr = x.data;
    }

    TensorView qv(qptr, {static_cast<std::size_t>(B),
                         static_cast<std::size_t>(T),
                         static_cast<std::size_t>(H),
                         static_cast<std::size_t>(D)});
    TensorView kv(kptr, {static_cast<std::size_t>(B),
                         static_cast<std::size_t>(T),
                         static_cast<std::size_t>(Hkv),
                         static_cast<std::size_t>(D)});
    TensorView vv(vptr, {static_cast<std::size_t>(B),
                         static_cast<std::size_t>(T),
                         static_cast<std::size_t>(Hkv),
                         static_cast<std::size_t>(D)});

    std::vector<float> dcomb(static_cast<std::size_t>(N * d_model), 0.0f);
    if (proj != nullptr) {
        if (p.o.weight != nullptr) {
            for (int64_t n = 0; n < N; ++n) {
                const float* dy = grad_out.data + n * d_model;
                float* dx = dcomb.data() + n * d_model;
                for (int64_t i = 0; i < d_model; ++i) {
                    float acc = 0.0f;
                    for (int64_t o = 0; o < d_model; ++o)
                        acc += dy[o] * p.o.weight[o * d_model + i];
                    dx[i] = acc;
                }
            }
        } else {
            std::copy(grad_out.data,
                      grad_out.data + static_cast<std::size_t>(N * d_model),
                      dcomb.data());
        }
        if (grad_proj != nullptr) {
            const LinearLayer& ol = p.o;
            if (ol.weight != nullptr && grad_proj->o.weight_grad != nullptr) {
                std::vector<float> comb(
                    static_cast<std::size_t>(N * d_model));
                MutableTensorView cv(
                    comb.data(), {static_cast<std::size_t>(B),
                                  static_cast<std::size_t>(T),
                                  static_cast<std::size_t>(H),
                                  static_cast<std::size_t>(D)});
                const Status fst =
                    projected_attention_forward(cfg, qv, kv, vv, mask, cv);
                if (!is_ok(fst)) return fst;
                // dW_o[o, i] += sum_n grad_out[n, o] * comb[n, i]
                for (int64_t o = 0; o < d_model; ++o) {
                    float* dw = grad_proj->o.weight_grad + o * d_model;
                    for (int64_t i = 0; i < d_model; ++i) {
                        float acc = 0.0f;
                        for (int64_t n = 0; n < N; ++n)
                            acc += grad_out.data[n * d_model + o] *
                                   comb[static_cast<std::size_t>(n * d_model + i)];
                        dw[i] += acc;
                    }
                }
            }
            if (ol.bias != nullptr && grad_proj->o.bias_grad != nullptr) {
                for (int64_t o = 0; o < d_model; ++o) {
                    float acc = 0.0f;
                    for (int64_t n = 0; n < N; ++n)
                        acc += grad_out.data[n * d_model + o];
                    grad_proj->o.bias_grad[o] += acc;
                }
            }
        }
    } else {
        std::copy(grad_out.data,
                  grad_out.data + static_cast<std::size_t>(N * d_model),
                  dcomb.data());
    }

    std::vector<float> dq(static_cast<std::size_t>(N * d_model));
    std::vector<float> dk(static_cast<std::size_t>(N * kv_dim));
    std::vector<float> dv(static_cast<std::size_t>(N * kv_dim));
    MutableTensorView dqv(dq.data(), {static_cast<std::size_t>(B),
                                      static_cast<std::size_t>(T),
                                      static_cast<std::size_t>(H),
                                      static_cast<std::size_t>(D)});
    MutableTensorView dkv(dk.data(), {static_cast<std::size_t>(B),
                                      static_cast<std::size_t>(T),
                                      static_cast<std::size_t>(Hkv),
                                      static_cast<std::size_t>(D)});
    MutableTensorView dvv(dv.data(), {static_cast<std::size_t>(B),
                                      static_cast<std::size_t>(T),
                                      static_cast<std::size_t>(Hkv),
                                      static_cast<std::size_t>(D)});
    TensorView dcombv(dcomb.data(), {static_cast<std::size_t>(B),
                                     static_cast<std::size_t>(T),
                                     static_cast<std::size_t>(H),
                                     static_cast<std::size_t>(D)});
    Status st = projected_attention_backward(cfg, qv, kv, vv, mask, dcombv,
                                             dqv, dkv, dvv);
    if (!is_ok(st)) return st;

    std::fill(grad_x.data, grad_x.data + grad_x.numel(), 0.0f);
    if (proj != nullptr) {
        linear_backward_input(p.q, dq.data(), N, grad_x.data);
        linear_backward_input(p.k, dk.data(), N, grad_x.data);
        linear_backward_input(p.v, dv.data(), N, grad_x.data);
        if (grad_proj != nullptr) {
            linear_backward_weight(p.q, x.data, dq.data(), N, &grad_proj->q);
            linear_backward_weight(p.k, x.data, dk.data(), N, &grad_proj->k);
            linear_backward_weight(p.v, x.data, dv.data(), N, &grad_proj->v);
        }
    } else {
        for (int64_t n = 0; n < N; ++n) {
            for (int64_t c = 0; c < d_model; ++c) {
                const std::size_t idx =
                    static_cast<std::size_t>(n * d_model + c);
                grad_x.data[idx] = dq[idx] + dk[idx] + dv[idx];
            }
        }
    }
    return Status::Ok;
}

// ---------------------------------------------------------------------------
// Fused cross-attention forward/backward
// ---------------------------------------------------------------------------

Status multi_head_cross_attention_forward(
    const AttentionConfig& cfg, const TensorView& q_input,
    const TensorView& kv_input, const AttentionProjectionParams* proj,
    const AttentionMask* mask, const MutableTensorView& out,
    AttentionCache* cache) {
    if (!is_valid_config(cfg)) return Status::InvalidArgument;
    if (q_input.ndim() != 3 || kv_input.ndim() != 3)
        return Status::ShapeMismatch;
    if (!q_input.valid() || !kv_input.valid() || !out.valid())
        return Status::InvalidArgument;
    const int64_t B = static_cast<int64_t>(q_input.shape[0]);
    const int64_t Tq = static_cast<int64_t>(q_input.shape[1]);
    const int64_t Tk = static_cast<int64_t>(kv_input.shape[1]);
    const int64_t H = cfg.num_heads;
    const int64_t Hkv = cfg.resolve_kv_heads();
    const int64_t D = cfg.head_dim;
    const int64_t d_model = cfg.d_model();
    const int64_t kv_dim = cfg.kv_dim();
    if (static_cast<int64_t>(kv_input.shape[0]) != B)
        return Status::ShapeMismatch;
    if (out.numel() != static_cast<std::size_t>(B * Tq * d_model))
        return Status::ShapeMismatch;

    if (proj == nullptr) {
        if (static_cast<int64_t>(q_input.shape[2]) != d_model ||
            static_cast<int64_t>(kv_input.shape[2]) != kv_dim)
            return Status::ShapeMismatch;
        TensorView qv(q_input.data, {static_cast<std::size_t>(B),
                                     static_cast<std::size_t>(Tq),
                                     static_cast<std::size_t>(H),
                                     static_cast<std::size_t>(D)});
        TensorView kv(kv_input.data, {static_cast<std::size_t>(B),
                                      static_cast<std::size_t>(Tk),
                                      static_cast<std::size_t>(Hkv),
                                      static_cast<std::size_t>(D)});
        const Status st = projected_attention_forward(cfg, qv, kv, kv, mask, out);
        if (!is_ok(st)) return st;
        fill_cache(cache, CoreShape{B, Tq, Tk, H, Hkv, D}, qv, kv, kv, false);
        return Status::Ok;
    }

    if (static_cast<int64_t>(q_input.shape[2]) != d_model ||
        static_cast<int64_t>(kv_input.shape[2]) != d_model)
        return Status::ShapeMismatch;
    AttentionProjectionParams p;
    if (!normalize_projections(cfg, proj, d_model, p))
        return Status::InvalidArgument;

    const int64_t Nq = B * Tq;
    const int64_t Nk = B * Tk;
    std::vector<float> qbuf(static_cast<std::size_t>(Nq * d_model));
    std::vector<float> kbuf(static_cast<std::size_t>(Nk * kv_dim));
    std::vector<float> vbuf(static_cast<std::size_t>(Nk * kv_dim));
    linear_forward_raw(p.q, q_input.data, Nq, qbuf.data());
    linear_forward_raw(p.k, kv_input.data, Nk, kbuf.data());
    linear_forward_raw(p.v, kv_input.data, Nk, vbuf.data());

    TensorView qv(qbuf.data(), {static_cast<std::size_t>(B),
                                static_cast<std::size_t>(Tq),
                                static_cast<std::size_t>(H),
                                static_cast<std::size_t>(D)});
    TensorView kv(kbuf.data(), {static_cast<std::size_t>(B),
                                static_cast<std::size_t>(Tk),
                                static_cast<std::size_t>(Hkv),
                                static_cast<std::size_t>(D)});
    TensorView vv(vbuf.data(), {static_cast<std::size_t>(B),
                                static_cast<std::size_t>(Tk),
                                static_cast<std::size_t>(Hkv),
                                static_cast<std::size_t>(D)});
    std::vector<float> comb(static_cast<std::size_t>(Nq * d_model));
    MutableTensorView cv(comb.data(), {static_cast<std::size_t>(B),
                                       static_cast<std::size_t>(Tq),
                                       static_cast<std::size_t>(H),
                                       static_cast<std::size_t>(D)});
    const Status st = projected_attention_forward(cfg, qv, kv, vv, mask, cv);
    if (!is_ok(st)) return st;
    linear_forward_raw(p.o, comb.data(), Nq, out.data);
    fill_cache(cache, CoreShape{B, Tq, Tk, H, Hkv, D}, qv, kv, vv, true);
    return Status::Ok;
}

Status multi_head_cross_attention_backward(
    const AttentionConfig& cfg, const TensorView& q_input,
    const TensorView& kv_input, const AttentionProjectionParams* proj,
    const AttentionMask* mask, const AttentionCache* cache,
    const TensorView& grad_out, const MutableTensorView& grad_q_input,
    const MutableTensorView& grad_kv_input,
    AttentionProjectionGrads* grad_proj) {
    if (!is_valid_config(cfg)) return Status::InvalidArgument;
    if (q_input.ndim() != 3 || kv_input.ndim() != 3)
        return Status::ShapeMismatch;
    if (!q_input.valid() || !kv_input.valid() || !grad_out.valid() ||
        !grad_q_input.valid() || !grad_kv_input.valid())
        return Status::InvalidArgument;
    const int64_t B = static_cast<int64_t>(q_input.shape[0]);
    const int64_t Tq = static_cast<int64_t>(q_input.shape[1]);
    const int64_t Tk = static_cast<int64_t>(kv_input.shape[1]);
    const int64_t H = cfg.num_heads;
    const int64_t Hkv = cfg.resolve_kv_heads();
    const int64_t D = cfg.head_dim;
    const int64_t d_model = cfg.d_model();
    const int64_t kv_dim = cfg.kv_dim();
    if (static_cast<int64_t>(kv_input.shape[0]) != B)
        return Status::ShapeMismatch;
    if (!(static_cast<int64_t>(q_input.shape[2]) == d_model ||
          (proj == nullptr &&
           static_cast<int64_t>(q_input.shape[2]) == d_model)) ||
        !(static_cast<int64_t>(kv_input.shape[2]) == d_model ||
          (proj == nullptr && static_cast<int64_t>(kv_input.shape[2]) == kv_dim)))
        return Status::ShapeMismatch;
    if (grad_out.numel() != static_cast<std::size_t>(B * Tq * d_model) ||
        grad_q_input.numel() !=
            static_cast<std::size_t>(B * Tq * q_input.shape[2]) ||
        grad_kv_input.numel() !=
            static_cast<std::size_t>(B * Tk * kv_input.shape[2]))
        return Status::ShapeMismatch;

    AttentionProjectionParams p;
    if (proj != nullptr) {
        if (!normalize_projections(cfg, proj, d_model, p))
            return Status::InvalidArgument;
        if (static_cast<int64_t>(q_input.shape[2]) != d_model ||
            static_cast<int64_t>(kv_input.shape[2]) != d_model)
            return Status::ShapeMismatch;
    } else {
        if (static_cast<int64_t>(q_input.shape[2]) != d_model ||
            static_cast<int64_t>(kv_input.shape[2]) != kv_dim)
            return Status::ShapeMismatch;
    }

    const int64_t Nq = B * Tq;
    const int64_t Nk = B * Tk;
    std::vector<float> qbuf, kbuf, vbuf;
    const float* qptr = nullptr;
    const float* kptr = nullptr;
    const float* vptr = nullptr;
    bool from_cache = cache && cache->valid() && cache->batch == B &&
                      cache->q_len == Tq && cache->k_len == Tk &&
                      cache->num_heads == H && cache->num_kv_heads == Hkv &&
                      cache->head_dim == D &&
                      cache->q.size() ==
                          static_cast<std::size_t>(Nq * d_model) &&
                      cache->k.size() ==
                          static_cast<std::size_t>(Nk * kv_dim) &&
                      cache->v.size() ==
                          static_cast<std::size_t>(Nk * kv_dim) &&
                      cache->has_projection == (proj != nullptr);
    if (from_cache) {
        qptr = cache->q.data();
        kptr = cache->k.data();
        vptr = cache->v.data();
    } else if (proj != nullptr) {
        qbuf.resize(static_cast<std::size_t>(Nq * d_model));
        kbuf.resize(static_cast<std::size_t>(Nk * kv_dim));
        vbuf.resize(static_cast<std::size_t>(Nk * kv_dim));
        linear_forward_raw(p.q, q_input.data, Nq, qbuf.data());
        linear_forward_raw(p.k, kv_input.data, Nk, kbuf.data());
        linear_forward_raw(p.v, kv_input.data, Nk, vbuf.data());
        qptr = qbuf.data();
        kptr = kbuf.data();
        vptr = vbuf.data();
    } else {
        qptr = q_input.data;
        kptr = kv_input.data;
        vptr = kv_input.data;
    }

    TensorView qv(qptr, {static_cast<std::size_t>(B),
                         static_cast<std::size_t>(Tq),
                         static_cast<std::size_t>(H),
                         static_cast<std::size_t>(D)});
    TensorView kv(kptr, {static_cast<std::size_t>(B),
                         static_cast<std::size_t>(Tk),
                         static_cast<std::size_t>(Hkv),
                         static_cast<std::size_t>(D)});
    TensorView vv(vptr, {static_cast<std::size_t>(B),
                         static_cast<std::size_t>(Tk),
                         static_cast<std::size_t>(Hkv),
                         static_cast<std::size_t>(D)});

    std::vector<float> dcomb(static_cast<std::size_t>(Nq * d_model), 0.0f);
    if (proj != nullptr) {
        if (p.o.weight != nullptr) {
            for (int64_t n = 0; n < Nq; ++n) {
                const float* dy = grad_out.data + n * d_model;
                float* dx = dcomb.data() + n * d_model;
                for (int64_t i = 0; i < d_model; ++i) {
                    float acc = 0.0f;
                    for (int64_t o = 0; o < d_model; ++o)
                        acc += dy[o] * p.o.weight[o * d_model + i];
                    dx[i] = acc;
                }
            }
        } else {
            std::copy(grad_out.data,
                      grad_out.data + static_cast<std::size_t>(Nq * d_model),
                      dcomb.data());
        }
        if (grad_proj != nullptr) {
            const LinearLayer& ol = p.o;
            if (ol.weight != nullptr && grad_proj->o.weight_grad != nullptr) {
                std::vector<float> comb(
                    static_cast<std::size_t>(Nq * d_model));
                MutableTensorView cv(
                    comb.data(), {static_cast<std::size_t>(B),
                                  static_cast<std::size_t>(Tq),
                                  static_cast<std::size_t>(H),
                                  static_cast<std::size_t>(D)});
                const Status fst =
                    projected_attention_forward(cfg, qv, kv, vv, mask, cv);
                if (!is_ok(fst)) return fst;
                for (int64_t o = 0; o < d_model; ++o) {
                    float* dw = grad_proj->o.weight_grad + o * d_model;
                    for (int64_t i = 0; i < d_model; ++i) {
                        float acc = 0.0f;
                        for (int64_t n = 0; n < Nq; ++n)
                            acc += grad_out.data[n * d_model + o] *
                                   comb[static_cast<std::size_t>(n * d_model + i)];
                        dw[i] += acc;
                    }
                }
            }
            if (ol.bias != nullptr && grad_proj->o.bias_grad != nullptr) {
                for (int64_t o = 0; o < d_model; ++o) {
                    float acc = 0.0f;
                    for (int64_t n = 0; n < Nq; ++n)
                        acc += grad_out.data[n * d_model + o];
                    grad_proj->o.bias_grad[o] += acc;
                }
            }
        }
    } else {
        std::copy(grad_out.data,
                  grad_out.data + static_cast<std::size_t>(Nq * d_model),
                  dcomb.data());
    }

    std::vector<float> dq(static_cast<std::size_t>(Nq * d_model));
    std::vector<float> dk(static_cast<std::size_t>(Nk * kv_dim));
    std::vector<float> dv(static_cast<std::size_t>(Nk * kv_dim));
    MutableTensorView dqv(dq.data(), {static_cast<std::size_t>(B),
                                      static_cast<std::size_t>(Tq),
                                      static_cast<std::size_t>(H),
                                      static_cast<std::size_t>(D)});
    MutableTensorView dkv(dk.data(), {static_cast<std::size_t>(B),
                                      static_cast<std::size_t>(Tk),
                                      static_cast<std::size_t>(Hkv),
                                      static_cast<std::size_t>(D)});
    MutableTensorView dvv(dv.data(), {static_cast<std::size_t>(B),
                                      static_cast<std::size_t>(Tk),
                                      static_cast<std::size_t>(Hkv),
                                      static_cast<std::size_t>(D)});
    TensorView dcombv(dcomb.data(), {static_cast<std::size_t>(B),
                                     static_cast<std::size_t>(Tq),
                                     static_cast<std::size_t>(H),
                                     static_cast<std::size_t>(D)});
    const Status st = projected_attention_backward(cfg, qv, kv, vv, mask,
                                                   dcombv, dqv, dkv, dvv);
    if (!is_ok(st)) return st;

    std::fill(grad_q_input.data, grad_q_input.data + grad_q_input.numel(),
              0.0f);
    std::fill(grad_kv_input.data, grad_kv_input.data + grad_kv_input.numel(),
              0.0f);
    if (proj != nullptr) {
        linear_backward_input(p.q, dq.data(), Nq, grad_q_input.data);
        linear_backward_input(p.k, dk.data(), Nk, grad_kv_input.data);
        linear_backward_input(p.v, dv.data(), Nk, grad_kv_input.data);
        if (grad_proj != nullptr) {
            linear_backward_weight(p.q, q_input.data, dq.data(), Nq,
                                   &grad_proj->q);
            linear_backward_weight(p.k, kv_input.data, dk.data(), Nk,
                                   &grad_proj->k);
            linear_backward_weight(p.v, kv_input.data, dv.data(), Nk,
                                   &grad_proj->v);
        }
    } else {
        std::copy(dq.begin(), dq.end(), grad_q_input.data);
        for (std::size_t i = 0; i < dk.size(); ++i)
            grad_kv_input.data[i] = dk[i] + dv[i];
    }
    return Status::Ok;
}

}  // namespace attention
}  // namespace runtime
}  // namespace qwan
