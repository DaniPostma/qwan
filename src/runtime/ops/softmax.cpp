#include "softmax.hpp"

#include <cmath>
#include <limits>

namespace qwan {
namespace ops {
namespace {

struct MaskInfo {
    bool present = false;
    bool scalar = false;
    bool axis_1d = false;
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> strides{};
};

struct SliceLayout {
    std::size_t outer = 1;
    std::size_t axis_size = 0;
    std::size_t inner = 1;
};

Status prepare_common(TensorView x, MutableTensorView y, int axis,
                      float temperature, int& axis_out, SliceLayout& l) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(y);
    if (s != Status::Ok) return s;
    if (x.shape != y.shape) return Status::ShapeMismatch;
    if (!(temperature > 0.0f) || !std::isfinite(temperature)) {
        return Status::InvalidArgument;
    }
    s = normalize_axis(x.shape, axis, axis_out);
    if (s != Status::Ok) return s;
    l.outer = shape_prefix_numel(x.shape, axis_out);
    l.axis_size = x.shape.dims[static_cast<std::size_t>(axis_out)];
    l.inner = shape_suffix_numel(x.shape, axis_out + 1);
    if (l.axis_size == 0) return Status::InvalidArgument;
    return Status::Ok;
}

Status prepare_mask(TensorView x, std::size_t axis_size,
                    TensorView mask, MaskInfo& info) {
    info = MaskInfo();
    if (mask.data == nullptr) return Status::Ok;
    Status s = validate_view(mask);
    if (s != Status::Ok) return s;
    info.present = true;
    if (mask.shape.rank == 0) {
        info.scalar = true;
        return Status::Ok;
    }
    if (mask.shape == x.shape) {
        s = broadcast_strides(mask.shape, x.shape, info.strides);
        return s;
    }
    s = broadcast_strides(mask.shape, x.shape, info.strides);
    if (s == Status::Ok) return Status::Ok;
    if (mask.shape.rank == 1 && mask.numel() == axis_size) {
        info.axis_1d = true;
        return Status::Ok;
    }
    return Status::ShapeMismatch;
}

inline float mask_value(const MaskInfo& info, TensorView mask, std::size_t a,
                        std::size_t flat, const Shape& out_shape) {
    if (!info.present) return 0.0f;
    if (info.scalar) return mask.data[0];
    if (info.axis_1d) return mask.data[a];
    return mask.data[broadcast_offset(flat, out_shape, info.strides)];
}

// Shared forward for softmax / log-softmax, with or without mask.
Status softmax_impl(TensorView x, TensorView mask, MutableTensorView y,
                    int axis, float temperature, bool log_mode) {
    int ax = 0;
    SliceLayout l;
    Status s = prepare_common(x, y, axis, temperature, ax, l);
    if (s != Status::Ok) return s;
    MaskInfo minfo;
    s = prepare_mask(x, l.axis_size, mask, minfo);
    if (s != Status::Ok) return s;
    if (x.numel() == 0) return Status::Ok;

    const std::size_t M = l.axis_size;
    const float neg_inf = -std::numeric_limits<float>::infinity();
    const float pos_inf = std::numeric_limits<float>::infinity();
    const float inv_temp = 1.0f / temperature;

    for (std::size_t o = 0; o < l.outer; ++o) {
        for (std::size_t i = 0; i < l.inner; ++i) {
            float row_max = neg_inf;
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * l.inner + i;
                const float z =
                    x.data[idx] * inv_temp +
                    mask_value(minfo, mask, a, idx, x.shape);
                if (z > row_max) row_max = z;
            }

            if (row_max == neg_inf) {
                // Entire slice masked: softmax is 0; log-softmax is -inf.
                for (std::size_t a = 0; a < M; ++a) {
                    const std::size_t idx = (o * M + a) * l.inner + i;
                    y.data[idx] = log_mode ? neg_inf : 0.0f;
                }
                continue;
            }

            if (row_max == pos_inf) {
                // Stable handling of +inf entries: distribute mass uniformly
                // over entries that are +inf.
                std::size_t count_inf = 0;
                for (std::size_t a = 0; a < M; ++a) {
                    const std::size_t idx = (o * M + a) * l.inner + i;
                    const float z =
                        x.data[idx] * inv_temp +
                        mask_value(minfo, mask, a, idx, x.shape);
                    if (z == pos_inf) ++count_inf;
                }
                const float inv_count =
                    count_inf > 0 ? 1.0f / static_cast<float>(count_inf) : 0.0f;
                const float log_count =
                    count_inf > 0 ? std::log(static_cast<float>(count_inf)) : 0.0f;
                for (std::size_t a = 0; a < M; ++a) {
                    const std::size_t idx = (o * M + a) * l.inner + i;
                    const float z =
                        x.data[idx] * inv_temp +
                        mask_value(minfo, mask, a, idx, x.shape);
                    if (z == pos_inf) {
                        y.data[idx] = log_mode ? -log_count : inv_count;
                    } else {
                        y.data[idx] = log_mode ? neg_inf : 0.0f;
                    }
                }
                continue;
            }

            double sum_exp = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * l.inner + i;
                const float z =
                    x.data[idx] * inv_temp +
                    mask_value(minfo, mask, a, idx, x.shape);
                const double e = std::exp(static_cast<double>(z - row_max));
                sum_exp += e;
            }
            if (!(sum_exp > 0.0)) {
                // Defensive fallback (should not occur when row_max is finite).
                for (std::size_t a = 0; a < M; ++a) {
                    const std::size_t idx = (o * M + a) * l.inner + i;
                    y.data[idx] = log_mode ? neg_inf : 0.0f;
                }
                continue;
            }
            if (log_mode) {
                const float log_sum = std::log(sum_exp);
                for (std::size_t a = 0; a < M; ++a) {
                    const std::size_t idx = (o * M + a) * l.inner + i;
                    const float z =
                        x.data[idx] * inv_temp +
                        mask_value(minfo, mask, a, idx, x.shape);
                    if (z == neg_inf) {
                        y.data[idx] = neg_inf;
                    } else {
                        y.data[idx] = static_cast<float>(
                            (static_cast<double>(z) -
                             static_cast<double>(row_max)) - log_sum);
                    }
                }
            } else {
                const double inv_sum = 1.0 / sum_exp;
                for (std::size_t a = 0; a < M; ++a) {
                    const std::size_t idx = (o * M + a) * l.inner + i;
                    const float z =
                        x.data[idx] * inv_temp +
                        mask_value(minfo, mask, a, idx, x.shape);
                    if (z == neg_inf) {
                        y.data[idx] = 0.0f;
                    } else {
                        const double e =
                            std::exp(static_cast<double>(z - row_max));
                        y.data[idx] = static_cast<float>(e * inv_sum);
                    }
                }
            }
        }
    }
    return Status::Ok;
}

}  // namespace

Status softmax_forward(TensorView x, MutableTensorView y,
                       int axis, float temperature) {
    return softmax_impl(x, TensorView(), y, axis, temperature, false);
}

Status log_softmax_forward(TensorView x, MutableTensorView y,
                           int axis, float temperature) {
    return softmax_impl(x, TensorView(), y, axis, temperature, true);
}

Status softmax_masked_forward(TensorView x, TensorView additive_mask,
                              MutableTensorView y,
                              int axis, float temperature) {
    if (additive_mask.data == nullptr) return Status::InvalidArgument;
    return softmax_impl(x, additive_mask, y, axis, temperature, false);
}

Status log_softmax_masked_forward(TensorView x, TensorView additive_mask,
                                  MutableTensorView y,
                                  int axis, float temperature) {
    if (additive_mask.data == nullptr) return Status::InvalidArgument;
    return softmax_impl(x, additive_mask, y, axis, temperature, true);
}

Status softmax_backward(TensorView y, TensorView grad_out,
                        MutableTensorView grad_x, int axis) {
    Status s = validate_view(y);
    if (s != Status::Ok) return s;
    s = validate_view(grad_out);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    if (y.shape != grad_out.shape || y.shape != grad_x.shape) {
        return Status::ShapeMismatch;
    }
    int ax = 0;
    s = normalize_axis(y.shape, axis, ax);
    if (s != Status::Ok) return s;
    const std::size_t outer = shape_prefix_numel(y.shape, ax);
    const std::size_t M = y.shape.dims[static_cast<std::size_t>(ax)];
    const std::size_t inner = shape_suffix_numel(y.shape, ax + 1);
    if (M == 0) return Status::InvalidArgument;
    if (y.numel() == 0) return Status::Ok;

    for (std::size_t o = 0; o < outer; ++o) {
        for (std::size_t i = 0; i < inner; ++i) {
            double dot = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * inner + i;
                dot += static_cast<double>(y.data[idx]) *
                       static_cast<double>(grad_out.data[idx]);
            }
            const float dot_f = static_cast<float>(dot);
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * inner + i;
                const float yv = y.data[idx];
                const float g = grad_out.data[idx];
                grad_x.data[idx] = yv * (g - dot_f);
            }
        }
    }
    return Status::Ok;
}

Status log_softmax_backward(TensorView y, TensorView grad_out,
                            MutableTensorView grad_x, int axis) {
    Status s = validate_view(y);
    if (s != Status::Ok) return s;
    s = validate_view(grad_out);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    if (y.shape != grad_out.shape || y.shape != grad_x.shape) {
        return Status::ShapeMismatch;
    }
    int ax = 0;
    s = normalize_axis(y.shape, axis, ax);
    if (s != Status::Ok) return s;
    const std::size_t outer = shape_prefix_numel(y.shape, ax);
    const std::size_t M = y.shape.dims[static_cast<std::size_t>(ax)];
    const std::size_t inner = shape_suffix_numel(y.shape, ax + 1);
    if (M == 0) return Status::InvalidArgument;
    if (y.numel() == 0) return Status::Ok;

    for (std::size_t o = 0; o < outer; ++o) {
        for (std::size_t i = 0; i < inner; ++i) {
            double sum_g = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * inner + i;
                sum_g += static_cast<double>(grad_out.data[idx]);
            }
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * inner + i;
                const float yv = y.data[idx];
                const float p = std::exp(yv);  // yv = -inf -> p = 0
                const float g = grad_out.data[idx];
                grad_x.data[idx] =
                    static_cast<float>(static_cast<double>(g) -
                                       static_cast<double>(p) * sum_g);
            }
        }
    }
    return Status::Ok;
}

}  // namespace ops
}  // namespace qwan
