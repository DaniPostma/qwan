#include "positional.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan {
namespace runtime {
namespace attention {

namespace {

inline double rope_inv_freq(int64_t pair_idx, int64_t head_dim, float base) {
    const double exponent =
        (2.0 * static_cast<double>(pair_idx)) / static_cast<double>(head_dim);
    return 1.0 / std::pow(static_cast<double>(base), exponent);
}

Status check_rope_inputs(const TensorView& x,
                         const std::vector<int64_t>& positions,
                         const RopeConfig& cfg, const MutableTensorView& out,
                         int64_t& B, int64_t& T, int64_t& H, int64_t& D) {
    if (cfg.head_dim <= 0 || (cfg.head_dim & 1) != 0 || !(cfg.base > 0.0f))
        return Status::InvalidArgument;
    if (!x.valid() || !out.valid()) return Status::InvalidArgument;
    if (x.ndim() == 4) {
        B = static_cast<int64_t>(x.shape[0]);
        T = static_cast<int64_t>(x.shape[1]);
        H = static_cast<int64_t>(x.shape[2]);
        D = static_cast<int64_t>(x.shape[3]);
    } else if (x.ndim() == 3) {
        B = 1;
        T = static_cast<int64_t>(x.shape[0]);
        H = static_cast<int64_t>(x.shape[1]);
        D = static_cast<int64_t>(x.shape[2]);
    } else {
        return Status::ShapeMismatch;
    }
    if (D != cfg.head_dim || (D & 1) != 0) return Status::ShapeMismatch;
    if (B <= 0 || T <= 0 || H <= 0) return Status::Ok;  // empty tensor
    if (static_cast<int64_t>(positions.size()) != B * T)
        return Status::InvalidArgument;
    if (out.numel() != x.numel()) return Status::ShapeMismatch;
    return Status::Ok;
}

Status rope_apply(const TensorView& x, const std::vector<int64_t>& positions,
                  const RopeConfig& cfg, const MutableTensorView& out,
                  float sin_sign) {
    int64_t B = 0, T = 0, H = 0, D = 0;
    const Status st = check_rope_inputs(x, positions, cfg, out, B, T, H, D);
    if (!is_ok(st)) return st;
    if (B == 0 || T == 0 || H == 0) return Status::Ok;

    const int64_t half = D / 2;
    const bool interleaved = cfg.style == RopeStyle::Interleaved;
    for (int64_t b = 0; b < B; ++b) {
        for (int64_t t = 0; t < T; ++t) {
            const double pos =
                static_cast<double>(positions[static_cast<std::size_t>(b * T + t)]);
            for (int64_t h = 0; h < H; ++h) {
                const std::size_t base =
                    static_cast<std::size_t>(((b * T + t) * H + h) * D);
                for (int64_t k = 0; k < half; ++k) {
                    const double angle =
                        pos * rope_inv_freq(k, D, cfg.base);
                    const float c = static_cast<float>(std::cos(angle));
                    const float s =
                        static_cast<float>(std::sin(angle)) * sin_sign;
                    std::size_t i0, i1;
                    if (interleaved) {
                        i0 = base + static_cast<std::size_t>(2 * k);
                        i1 = base + static_cast<std::size_t>(2 * k + 1);
                    } else {
                        i0 = base + static_cast<std::size_t>(k);
                        i1 = base + static_cast<std::size_t>(k + half);
                    }
                    const float x0 = x.data[i0];
                    const float x1 = x.data[i1];
                    // Read both before writing so in-place aliasing is safe.
                    out.data[i0] = x0 * c - x1 * s;
                    out.data[i1] = x0 * s + x1 * c;
                }
            }
        }
    }
    return Status::Ok;
}

}  // namespace

std::vector<float> sinusoidal_positional_encoding(int64_t length, int64_t dim,
                                                  int64_t offset, float base) {
    if (length <= 0 || dim <= 0) return {};
    std::vector<float> out(
        static_cast<std::size_t>(length) * static_cast<std::size_t>(dim),
        0.0f);
    const int64_t half = dim / 2;
    const double log_base = std::log(static_cast<double>(base));
    for (int64_t p = 0; p < length; ++p) {
        const double pos = static_cast<double>(offset + p);
        for (int64_t i = 0; i < half; ++i) {
            const double denom =
                std::exp((2.0 * static_cast<double>(i) / static_cast<double>(dim)) *
                         log_base);
            const double angle = pos / denom;
            const std::size_t row =
                static_cast<std::size_t>(p * dim + 2 * i);
            out[row] = static_cast<float>(std::sin(angle));
            out[row + 1] = static_cast<float>(std::cos(angle));
        }
        if (dim & 1) {
            const double denom =
                std::exp((2.0 * static_cast<double>(half) /
                          static_cast<double>(dim)) *
                         log_base);
            const double angle = pos / denom;
            out[static_cast<std::size_t>(p * dim + dim - 1)] =
                static_cast<float>(std::sin(angle));
        }
    }
    return out;
}

Status fill_sinusoidal_positions(const std::vector<int64_t>& positions,
                                 int64_t dim, const MutableTensorView& out,
                                 float base) {
    if (dim <= 0 || !(base > 0.0f)) return Status::InvalidArgument;
    if (!out.valid()) return Status::InvalidArgument;
    if (out.numel() != positions.size() * static_cast<std::size_t>(dim))
        return Status::ShapeMismatch;
    const int64_t half = dim / 2;
    const double log_base = std::log(static_cast<double>(base));
    for (std::size_t p = 0; p < positions.size(); ++p) {
        const double pos = static_cast<double>(positions[p]);
        float* row = out.data + p * static_cast<std::size_t>(dim);
        for (int64_t i = 0; i < half; ++i) {
            const double denom =
                std::exp((2.0 * static_cast<double>(i) /
                          static_cast<double>(dim)) *
                         log_base);
            const double angle = pos / denom;
            row[2 * i] = static_cast<float>(std::sin(angle));
            row[2 * i + 1] = static_cast<float>(std::cos(angle));
        }
        if (dim & 1) {
            const double denom =
                std::exp((2.0 * static_cast<double>(half) /
                          static_cast<double>(dim)) *
                         log_base);
            row[dim - 1] =
                static_cast<float>(std::sin(pos / denom));
        }
    }
    return Status::Ok;
}

Status add_learned_position_embeddings(const TensorView& x,
                                       const TensorView& table, int64_t offset,
                                       const MutableTensorView& out) {
    if (!x.valid() || !table.valid() || !out.valid())
        return Status::InvalidArgument;
    if (x.ndim() != 3 || table.ndim() != 2) return Status::ShapeMismatch;
    const int64_t B = static_cast<int64_t>(x.shape[0]);
    const int64_t T = static_cast<int64_t>(x.shape[1]);
    const int64_t D = static_cast<int64_t>(x.shape[2]);
    const int64_t max_pos = static_cast<int64_t>(table.shape[0]);
    if (static_cast<int64_t>(table.shape[1]) != D)
        return Status::ShapeMismatch;
    if (out.numel() != x.numel()) return Status::ShapeMismatch;
    if (offset < 0 || offset + T > max_pos) return Status::InvalidArgument;

    for (int64_t b = 0; b < B; ++b) {
        for (int64_t t = 0; t < T; ++t) {
            const std::size_t xbase =
                static_cast<std::size_t>((b * T + t) * D);
            const std::size_t tbase =
                static_cast<std::size_t>((offset + t) * D);
            for (int64_t d = 0; d < D; ++d) {
                out.data[xbase + static_cast<std::size_t>(d)] =
                    x.data[xbase + static_cast<std::size_t>(d)] +
                    table.data[tbase + static_cast<std::size_t>(d)];
            }
        }
    }
    return Status::Ok;
}

Status add_learned_position_embeddings_backward(const TensorView& grad_out,
                                                int64_t max_pos, int64_t offset,
                                                const MutableTensorView& grad_table) {
    if (!grad_out.valid() || !grad_table.valid())
        return Status::InvalidArgument;
    if (grad_out.ndim() != 3 || max_pos <= 0) return Status::ShapeMismatch;
    const int64_t B = static_cast<int64_t>(grad_out.shape[0]);
    const int64_t T = static_cast<int64_t>(grad_out.shape[1]);
    const int64_t D = static_cast<int64_t>(grad_out.shape[2]);
    if (grad_table.numel() !=
        static_cast<std::size_t>(max_pos * D))
        return Status::ShapeMismatch;
    if (offset < 0 || offset + T > max_pos) return Status::InvalidArgument;

    for (int64_t b = 0; b < B; ++b) {
        for (int64_t t = 0; t < T; ++t) {
            const std::size_t gbase =
                static_cast<std::size_t>((b * T + t) * D);
            const std::size_t tbase =
                static_cast<std::size_t>((offset + t) * D);
            for (int64_t d = 0; d < D; ++d) {
                grad_table.data[tbase + static_cast<std::size_t>(d)] +=
                    grad_out.data[gbase + static_cast<std::size_t>(d)];
            }
        }
    }
    return Status::Ok;
}

Status rope_forward(const TensorView& x, const std::vector<int64_t>& positions,
                    const RopeConfig& cfg, const MutableTensorView& out) {
    return rope_apply(x, positions, cfg, out, 1.0f);
}

Status rope_backward(const TensorView& x,
                     const std::vector<int64_t>& positions,
                     const RopeConfig& cfg, const MutableTensorView& out) {
    return rope_apply(x, positions, cfg, out, -1.0f);
}

std::vector<float> alibi_slopes(int num_heads) {
    if (num_heads <= 0) return {};
    std::vector<float> slopes(static_cast<std::size_t>(num_heads));
    for (int h = 0; h < num_heads; ++h) {
        const double exp_val =
            -8.0 * static_cast<double>(h + 1) / static_cast<double>(num_heads);
        slopes[static_cast<std::size_t>(h)] =
            static_cast<float>(std::exp2(exp_val));
    }
    return slopes;
}

Status build_alibi_bias(const std::vector<float>& slopes, int64_t q_len,
                        int64_t k_len, int64_t past_len, bool causal,
                        const MutableTensorView& out) {
    if (q_len < 0 || k_len < 0 || past_len < 0)
        return Status::InvalidArgument;
    if (!out.valid()) return Status::InvalidArgument;
    const std::size_t H = slopes.size();
    const std::size_t expected =
        H * static_cast<std::size_t>(q_len) * static_cast<std::size_t>(k_len);
    if (out.numel() != expected) return Status::ShapeMismatch;
    const float ninf = -std::numeric_limits<float>::infinity();
    for (std::size_t h = 0; h < H; ++h) {
        const double slope = static_cast<double>(slopes[h]);
        for (int64_t i = 0; i < q_len; ++i) {
            const int64_t qpos = past_len + i;
            for (int64_t j = 0; j < k_len; ++j) {
                const std::size_t idx =
                    (h * static_cast<std::size_t>(q_len) +
                     static_cast<std::size_t>(i)) *
                        static_cast<std::size_t>(k_len) +
                    static_cast<std::size_t>(j);
                if (causal && j > qpos) {
                    out.data[idx] = ninf;
                } else {
                    out.data[idx] = static_cast<float>(
                        -slope * static_cast<double>(qpos - j));
                }
            }
        }
    }
    return Status::Ok;
}

}  // namespace attention
}  // namespace runtime
}  // namespace qwan
