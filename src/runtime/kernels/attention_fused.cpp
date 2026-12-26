// Fused attention forward/backward with online softmax.
#include "attention_fused.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <vector>

#include "simd.hpp"

namespace qwan {
namespace kernels {
namespace {

struct MaskLookup {
    const AttentionMaskView* mask = nullptr;
    int64_t b = 0;
    int64_t qi = 0;

    bool blocked(int64_t k, float* value) const {
        if (!mask || !mask->data) {
            if (value) *value = 0.0f;
            return false;
        }
        const float v = mask->data[static_cast<size_t>(b) * mask->stride_b +
                                   static_cast<size_t>(qi) * mask->stride_q +
                                   static_cast<size_t>(k) * mask->stride_k];
        if (std::isnan(v) || v <= -1.0e30f || !std::isfinite(v)) {
            return true;
        }
        if (value) *value = v;
        return false;
    }
};

bool valid_range(int64_t begin, int64_t end) { return begin < end; }

void key_range(const FusedAttentionShape& shape, int64_t qi, int64_t* begin,
               int64_t* end) {
    int64_t b = 0;
    int64_t e = shape.seq_k;
    if (shape.causal) {
        const int64_t max_key = shape.q_offset + qi;
        e = std::min(shape.seq_k, max_key + 1);
        if (e < 0) e = 0;
        if (shape.window > 0) {
            b = max_key - shape.window + 1;
            if (b < 0) b = 0;
        }
    }
    if (b > e) b = e;
    *begin = b;
    *end = e;
}

const float* row_ptr(const ConstAttentionTensor& t, int64_t b, int64_t seq,
                     int64_t head) {
    return t.data + static_cast<size_t>(b) * t.sb +
           static_cast<size_t>(seq) * t.st + static_cast<size_t>(head) * t.sh;
}

float* row_ptr_mut(const MutableAttentionTensor& t, int64_t b, int64_t seq,
                   int64_t head) {
    return t.data + static_cast<size_t>(b) * t.sb +
           static_cast<size_t>(seq) * t.st + static_cast<size_t>(head) * t.sh;
}

bool validate_const_tensor(const ConstAttentionTensor& t, int64_t batch,
                           int64_t seq, int64_t heads, int64_t dim,
                           const char* name, std::string* error) {
    if (t.sd != 1) {
        if (error) *error = std::string(name) + " must have contiguous head_dim (sd == 1)";
        return false;
    }
    if (t.sb < 0 || t.st < 0 || t.sh < 0) {
        if (error) *error = std::string(name) + " has negative strides";
        return false;
    }
    if (batch <= 0 || seq <= 0 || heads <= 0 || dim <= 0) return true;
    if (!t.data) {
        if (error) *error = std::string(name) + " has null data";
        return false;
    }
    return true;
}

bool validate_mut_tensor(const MutableAttentionTensor& t, int64_t batch,
                         int64_t seq, int64_t heads, int64_t dim,
                         const char* name, std::string* error) {
    if (t.sd != 1) {
        if (error) *error = std::string(name) + " must have contiguous head_dim (sd == 1)";
        return false;
    }
    if (t.sb < 0 || t.st < 0 || t.sh < 0) {
        if (error) *error = std::string(name) + " has negative strides";
        return false;
    }
    if (batch <= 0 || seq <= 0 || heads <= 0 || dim <= 0) return true;
    if (!t.data) {
        if (error) *error = std::string(name) + " has null data";
        return false;
    }
    return true;
}

}  // namespace

Status validate_fused_attention(const FusedAttentionShape& s,
                                std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (s.batch < 0) return fail("negative batch");
    if (s.heads <= 0 || s.kv_heads <= 0) return fail("heads must be positive");
    if (s.heads % s.kv_heads != 0) return fail("heads must be divisible by kv_heads");
    if (s.head_dim <= 0) return fail("head_dim must be positive");
    if (s.seq_q < 0 || s.seq_k < 0) return fail("negative sequence length");
    if (s.q_offset < 0) return fail("negative q_offset");
    if (s.window < 0) return fail("negative window");
    if (!std::isfinite(s.scale)) return fail("non-finite scale");
    if (s.scale < 0.0f) return fail("negative scale");
    return Status::success();
}

float fused_attention_effective_scale(const FusedAttentionShape& shape) {
    if (shape.scale != 0.0f) return shape.scale;
    return 1.0f / std::sqrt(static_cast<float>(shape.head_dim));
}

Status fused_attention_forward(const FusedAttentionShape& shape,
                               const ConstAttentionTensor& q,
                               const ConstAttentionTensor& k,
                               const ConstAttentionTensor& v,
                               const AttentionMaskView* mask,
                               const MutableAttentionTensor& out) {
    std::string err;
    Status st = validate_fused_attention(shape, &err);
    if (!st.ok()) return st;
    if (!validate_const_tensor(q, shape.batch, shape.seq_q, shape.heads,
                               shape.head_dim, "q", &err) ||
        !validate_const_tensor(k, shape.batch, shape.seq_k, shape.kv_heads,
                               shape.head_dim, "k", &err) ||
        !validate_const_tensor(v, shape.batch, shape.seq_k, shape.kv_heads,
                               shape.head_dim, "v", &err) ||
        !validate_mut_tensor(out, shape.batch, shape.seq_q, shape.heads,
                             shape.head_dim, "out", &err)) {
        return Status::error(StatusCode::InvalidArgument, err);
    }
    if (mask && mask->data && (mask->stride_b < 0 || mask->stride_q < 0 ||
                               mask->stride_k < 0)) {
        return Status::error(StatusCode::InvalidArgument, "negative mask stride");
    }
    if (shape.batch == 0 || shape.seq_q == 0) return Status::success();
    const int64_t D = shape.head_dim;
    const int64_t group = shape.heads / shape.kv_heads;
    const float scale = fused_attention_effective_scale(shape);

    AlignedBuffer acc_buf;
    st = acc_buf.allocate(static_cast<size_t>(D) * sizeof(float),
                          kDefaultCacheLineBytes);
    if (!st.ok()) return st;
    float* acc = acc_buf.as_f32();
    constexpr int64_t kTile = 64;
    float scores[kTile];

    for (int64_t b = 0; b < shape.batch; ++b) {
        for (int64_t h = 0; h < shape.heads; ++h) {
            const int64_t kvh = h / group;
            for (int64_t qi = 0; qi < shape.seq_q; ++qi) {
                float* out_row = row_ptr_mut(out, b, qi, h);
                if (shape.seq_k == 0) {
                    std::memset(out_row, 0, static_cast<size_t>(D) * sizeof(float));
                    continue;
                }
                int64_t begin = 0, end = 0;
                key_range(shape, qi, &begin, &end);
                if (!valid_range(begin, end)) {
                    std::memset(out_row, 0, static_cast<size_t>(D) * sizeof(float));
                    continue;
                }
                const float* q_row = row_ptr(q, b, qi, h);
                std::memset(acc, 0, static_cast<size_t>(D) * sizeof(float));
                float m = -std::numeric_limits<float>::infinity();
                double l = 0.0;
                MaskLookup ml;
                ml.mask = mask;
                ml.b = b;
                ml.qi = qi;

                for (int64_t k0 = begin; k0 < end; k0 += kTile) {
                    const int64_t kc = std::min(kTile, end - k0);
                    float tile_max = -std::numeric_limits<float>::infinity();
                    for (int64_t j = 0; j < kc; ++j) {
                        const int64_t kk = k0 + j;
                        float mask_v = 0.0f;
                        if (ml.blocked(kk, &mask_v)) {
                            scores[j] = -std::numeric_limits<float>::infinity();
                            continue;
                        }
                        const float* k_row = row_ptr(k, b, kk, kvh);
                        const float s = simd_dot_f32(q_row, k_row,
                                                     static_cast<size_t>(D)) *
                                            scale +
                                        mask_v;
                        scores[j] = s;
                        if (s > tile_max) tile_max = s;
                    }
                    if (tile_max == -std::numeric_limits<float>::infinity()) continue;
                    const float new_m = tile_max > m ? tile_max : m;
                    const float alpha = (m == -std::numeric_limits<float>::infinity())
                                            ? 0.0f
                                            : std::exp(m - new_m);
                    if (alpha != 1.0f) {
                        if (alpha == 0.0f) {
                            std::memset(acc, 0, static_cast<size_t>(D) * sizeof(float));
                        } else {
                            simd_scale_f32(acc, alpha, static_cast<size_t>(D));
                        }
                        l *= static_cast<double>(alpha);
                    }
                    for (int64_t j = 0; j < kc; ++j) {
                        const float s = scores[j];
                        if (s == -std::numeric_limits<float>::infinity()) continue;
                        const float p = std::exp(s - new_m);
                        l += static_cast<double>(p);
                        const float* v_row = row_ptr(v, b, k0 + j, kvh);
                        simd_axpy_f32(acc, v_row, p, static_cast<size_t>(D));
                    }
                    m = new_m;
                }
                if (l > 0.0) {
                    const float inv_l = static_cast<float>(1.0 / l);
                    for (int64_t d = 0; d < D; ++d) out_row[d] = acc[d] * inv_l;
                } else {
                    std::memset(out_row, 0, static_cast<size_t>(D) * sizeof(float));
                }
            }
        }
    }
    return Status::success();
}

Status fused_attention_backward(const FusedAttentionShape& shape,
                                const ConstAttentionTensor& q,
                                const ConstAttentionTensor& k,
                                const ConstAttentionTensor& v,
                                const ConstAttentionTensor& out,
                                const AttentionMaskView* mask,
                                const ConstAttentionTensor& grad_out,
                                const MutableAttentionTensor& grad_q,
                                const MutableAttentionTensor& grad_k,
                                const MutableAttentionTensor& grad_v) {
    std::string err;
    Status st = validate_fused_attention(shape, &err);
    if (!st.ok()) return st;
    if (!validate_const_tensor(q, shape.batch, shape.seq_q, shape.heads,
                               shape.head_dim, "q", &err) ||
        !validate_const_tensor(k, shape.batch, shape.seq_k, shape.kv_heads,
                               shape.head_dim, "k", &err) ||
        !validate_const_tensor(v, shape.batch, shape.seq_k, shape.kv_heads,
                               shape.head_dim, "v", &err) ||
        !validate_const_tensor(out, shape.batch, shape.seq_q, shape.heads,
                               shape.head_dim, "out", &err) ||
        !validate_const_tensor(grad_out, shape.batch, shape.seq_q, shape.heads,
                               shape.head_dim, "grad_out", &err) ||
        !validate_mut_tensor(grad_q, shape.batch, shape.seq_q, shape.heads,
                             shape.head_dim, "grad_q", &err) ||
        !validate_mut_tensor(grad_k, shape.batch, shape.seq_k, shape.kv_heads,
                             shape.head_dim, "grad_k", &err) ||
        !validate_mut_tensor(grad_v, shape.batch, shape.seq_k, shape.kv_heads,
                             shape.head_dim, "grad_v", &err)) {
        return Status::error(StatusCode::InvalidArgument, err);
    }
    if (mask && mask->data && (mask->stride_b < 0 || mask->stride_q < 0 ||
                               mask->stride_k < 0)) {
        return Status::error(StatusCode::InvalidArgument, "negative mask stride");
    }
    if (shape.batch == 0) return Status::success();

    const int64_t D = shape.head_dim;
    // Zero all gradients so accumulation order is deterministic and callers
    // receive overwrite semantics on every element.
    auto zero_tensor = [&](const MutableAttentionTensor& t, int64_t seq,
                           int64_t heads) {
        for (int64_t b = 0; b < shape.batch; ++b) {
            for (int64_t ti = 0; ti < seq; ++ti) {
                for (int64_t h = 0; h < heads; ++h) {
                    float* p = row_ptr_mut(t, b, ti, h);
                    std::memset(p, 0, static_cast<size_t>(D) * sizeof(float));
                }
            }
        }
    };
    zero_tensor(grad_q, shape.seq_q, shape.heads);
    zero_tensor(grad_k, shape.seq_k, shape.kv_heads);
    zero_tensor(grad_v, shape.seq_k, shape.kv_heads);
    if (shape.seq_q == 0 || shape.seq_k == 0) return Status::success();

    const int64_t group = shape.heads / shape.kv_heads;
    const float scale = fused_attention_effective_scale(shape);
    AlignedBuffer dq_buf;
    st = dq_buf.allocate(static_cast<size_t>(D) * sizeof(float),
                         kDefaultCacheLineBytes);
    if (!st.ok()) return st;
    float* dq = dq_buf.as_f32();

    for (int64_t b = 0; b < shape.batch; ++b) {
        for (int64_t h = 0; h < shape.heads; ++h) {
            const int64_t kvh = h / group;
            for (int64_t qi = 0; qi < shape.seq_q; ++qi) {
                int64_t begin = 0, end = 0;
                key_range(shape, qi, &begin, &end);
                if (!valid_range(begin, end)) continue;
                const float* q_row = row_ptr(q, b, qi, h);
                const float* do_row = row_ptr(grad_out, b, qi, h);
                const float* out_row = row_ptr(out, b, qi, h);
                float* dq_row = row_ptr_mut(grad_q, b, qi, h);
                const float d_val = simd_dot_f32(do_row, out_row,
                                                 static_cast<size_t>(D));
                MaskLookup ml;
                ml.mask = mask;
                ml.b = b;
                ml.qi = qi;

                // Pass 1: max logit over allowed keys.
                float m = -std::numeric_limits<float>::infinity();
                for (int64_t kk = begin; kk < end; ++kk) {
                    float mask_v = 0.0f;
                    if (ml.blocked(kk, &mask_v)) continue;
                    const float* k_row = row_ptr(k, b, kk, kvh);
                    const float s = simd_dot_f32(q_row, k_row,
                                                 static_cast<size_t>(D)) *
                                        scale +
                                    mask_v;
                    if (s > m) m = s;
                }
                if (m == -std::numeric_limits<float>::infinity()) continue;

                // Pass 2: softmax denominator (recomputed, never stored).
                double l = 0.0;
                for (int64_t kk = begin; kk < end; ++kk) {
                    float mask_v = 0.0f;
                    if (ml.blocked(kk, &mask_v)) continue;
                    const float* k_row = row_ptr(k, b, kk, kvh);
                    const float s = simd_dot_f32(q_row, k_row,
                                                 static_cast<size_t>(D)) *
                                        scale +
                                    mask_v;
                    l += static_cast<double>(std::exp(s - m));
                }
                if (l <= 0.0) continue;
                const float inv_l = static_cast<float>(1.0 / l);
                std::memset(dq, 0, static_cast<size_t>(D) * sizeof(float));

                // Pass 3: accumulate dQ, dK, dV.
                for (int64_t kk = begin; kk < end; ++kk) {
                    float mask_v = 0.0f;
                    if (ml.blocked(kk, &mask_v)) continue;
                    const float* k_row = row_ptr(k, b, kk, kvh);
                    const float* v_row = row_ptr(v, b, kk, kvh);
                    const float s = simd_dot_f32(q_row, k_row,
                                                 static_cast<size_t>(D)) *
                                        scale +
                                    mask_v;
                    const float p = std::exp(s - m) * inv_l;
                    const float dp = simd_dot_f32(do_row, v_row,
                                                  static_cast<size_t>(D));
                    const float ds = p * (dp - d_val) * scale;
                    simd_axpy_f32(dq, k_row, ds, static_cast<size_t>(D));
                    float* dk_row = row_ptr_mut(grad_k, b, kk, kvh);
                    float* dv_row = row_ptr_mut(grad_v, b, kk, kvh);
                    simd_axpy_f32(dk_row, q_row, ds, static_cast<size_t>(D));
                    simd_axpy_f32(dv_row, do_row, p, static_cast<size_t>(D));
                }
                std::memcpy(dq_row, dq, static_cast<size_t>(D) * sizeof(float));
            }
        }
    }
    return Status::success();
}

AttentionTrafficEstimate estimate_attention_traffic(
    const FusedAttentionShape& shape, bool backward) {
    AttentionTrafficEstimate est;
    if (shape.batch <= 0 || shape.seq_q <= 0 || shape.heads <= 0 ||
        shape.head_dim <= 0) {
        return est;
    }
    const uint64_t elem = sizeof(float);
    const uint64_t q_elems = static_cast<uint64_t>(shape.batch) *
                             static_cast<uint64_t>(shape.seq_q) *
                             static_cast<uint64_t>(shape.heads) *
                             static_cast<uint64_t>(shape.head_dim);
    const uint64_t kv_elems = static_cast<uint64_t>(shape.batch) *
                              static_cast<uint64_t>(shape.seq_k) *
                              static_cast<uint64_t>(shape.kv_heads) *
                              static_cast<uint64_t>(shape.head_dim);
    const uint64_t qkv_read = (q_elems + 2 * kv_elems) * elem;
    const uint64_t out_write = q_elems * elem;
    est.qkv_read_bytes = qkv_read;
    est.output_write_bytes = out_write;
    if (!backward) {
        est.fused_total_bytes = qkv_read + out_write;
    } else {
        // Backward reads q,k,v,out,grad_out and writes grad_q,grad_k,grad_v.
        est.fused_total_bytes =
            qkv_read + (2 * q_elems + 2 * kv_elems) * elem + out_write;
    }
    // Unfused attention materializes [B,H,Tq,Tk] f32 logits/probabilities:
    // forward writes scores, softmax reads+writes, PV reads probabilities
    // (16 bytes per score); backward stores probabilities and dS (32 bytes).
    const uint64_t score_elems = static_cast<uint64_t>(shape.batch) *
                                 static_cast<uint64_t>(shape.heads) *
                                 static_cast<uint64_t>(shape.seq_q) *
                                 static_cast<uint64_t>(shape.seq_k);
    est.score_matrix_bytes_avoided = score_elems * (backward ? 32u : 16u);
    return est;
}

}  // namespace kernels
}  // namespace qwan
