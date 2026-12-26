#include "norm.hpp"

#include <cmath>
#include <vector>

namespace qwan {
namespace ops {
namespace {

struct AxisLayout {
    std::size_t outer = 1;
    std::size_t axis_size = 0;
    std::size_t inner = 1;
};

AxisLayout axis_layout(const Shape& s, int axis) {
    AxisLayout l;
    l.outer = shape_prefix_numel(s, axis);
    l.axis_size = s.dims[static_cast<std::size_t>(axis)];
    l.inner = shape_suffix_numel(s, axis + 1);
    return l;
}

Status prepare_optional_param(TensorView p, std::size_t expected, bool& has) {
    has = p.data != nullptr;
    if (!has) return Status::Ok;
    Status s = validate_view(p);
    if (s != Status::Ok) return s;
    if (p.numel() != expected) return Status::ShapeMismatch;
    return Status::Ok;
}

Status prepare_optional_grad(MutableTensorView* p, std::size_t expected,
                             MutableTensorView*& out) {
    out = nullptr;
    if (p == nullptr) return Status::Ok;
    Status s = validate_view(*p);
    if (s != Status::Ok) return s;
    if (p->numel() != expected) return Status::ShapeMismatch;
    out = p;
    return Status::Ok;
}

inline void zero_buffer(MutableTensorView& v) {
    for (std::size_t i = 0; i < v.numel(); ++i) v.data[i] = 0.0f;
}

Status check_norm_common(TensorView x, MutableTensorView y, int axis,
                         float eps, int& axis_out, AxisLayout& layout) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(y);
    if (s != Status::Ok) return s;
    if (x.shape != y.shape) return Status::ShapeMismatch;
    if (!(eps >= 0.0f) || !std::isfinite(eps)) return Status::InvalidArgument;
    s = normalize_axis(x.shape, axis, axis_out);
    if (s != Status::Ok) return s;
    layout = axis_layout(x.shape, axis_out);
    if (layout.axis_size == 0) return Status::InvalidArgument;
    return Status::Ok;
}

}  // namespace

Status layernorm_forward(TensorView x, TensorView gamma, TensorView beta,
                         MutableTensorView y, int axis, float eps) {
    int ax = 0;
    AxisLayout l;
    Status s = check_norm_common(x, y, axis, eps, ax, l);
    if (s != Status::Ok) return s;
    bool has_gamma = false, has_beta = false;
    s = prepare_optional_param(gamma, l.axis_size, has_gamma);
    if (s != Status::Ok) return s;
    s = prepare_optional_param(beta, l.axis_size, has_beta);
    if (s != Status::Ok) return s;
    if (x.numel() == 0) return Status::Ok;

    const std::size_t M = l.axis_size;
    for (std::size_t o = 0; o < l.outer; ++o) {
        for (std::size_t i = 0; i < l.inner; ++i) {
            double sum = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                sum += static_cast<double>(x.data[(o * M + a) * l.inner + i]);
            }
            const double mean = sum / static_cast<double>(M);
            double var_sum = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const double d =
                    static_cast<double>(x.data[(o * M + a) * l.inner + i]) - mean;
                var_sum += d * d;
            }
            double var = var_sum / static_cast<double>(M);
            if (var < 0.0) var = 0.0;
            const float inv_std =
                static_cast<float>(1.0 / std::sqrt(var + static_cast<double>(eps)));
            const float mean_f = static_cast<float>(mean);
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * l.inner + i;
                const float xhat = (x.data[idx] - mean_f) * inv_std;
                float v = xhat;
                if (has_gamma) v *= gamma.data[a];
                if (has_beta) v += beta.data[a];
                y.data[idx] = v;
            }
        }
    }
    return Status::Ok;
}

Status layernorm_backward(TensorView x, TensorView grad_out, TensorView gamma,
                          MutableTensorView grad_x,
                          MutableTensorView* grad_gamma,
                          MutableTensorView* grad_beta,
                          int axis, float eps) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(grad_out);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    if (x.shape != grad_out.shape || x.shape != grad_x.shape) {
        return Status::ShapeMismatch;
    }
    if (!(eps >= 0.0f) || !std::isfinite(eps)) return Status::InvalidArgument;
    int ax = 0;
    s = normalize_axis(x.shape, axis, ax);
    if (s != Status::Ok) return s;
    const AxisLayout l = axis_layout(x.shape, ax);
    if (l.axis_size == 0) return Status::InvalidArgument;
    bool has_gamma = false;
    s = prepare_optional_param(gamma, l.axis_size, has_gamma);
    if (s != Status::Ok) return s;
    MutableTensorView* dg = nullptr;
    MutableTensorView* db = nullptr;
    s = prepare_optional_grad(grad_gamma, l.axis_size, dg);
    if (s != Status::Ok) return s;
    s = prepare_optional_grad(grad_beta, l.axis_size, db);
    if (s != Status::Ok) return s;
    if (dg != nullptr) zero_buffer(*dg);
    if (db != nullptr) zero_buffer(*db);
    if (x.numel() == 0) return Status::Ok;

    const std::size_t M = l.axis_size;
    for (std::size_t o = 0; o < l.outer; ++o) {
        for (std::size_t i = 0; i < l.inner; ++i) {
            double sum = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                sum += static_cast<double>(x.data[(o * M + a) * l.inner + i]);
            }
            const double mean = sum / static_cast<double>(M);
            double var_sum = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const double d =
                    static_cast<double>(x.data[(o * M + a) * l.inner + i]) - mean;
                var_sum += d * d;
            }
            double var = var_sum / static_cast<double>(M);
            if (var < 0.0) var = 0.0;
            const float inv_std =
                static_cast<float>(1.0 / std::sqrt(var + static_cast<double>(eps)));
            const float mean_f = static_cast<float>(mean);

            double sum_d = 0.0;
            double sum_dxhat = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * l.inner + i;
                const float xhat = (x.data[idx] - mean_f) * inv_std;
                const float g = grad_out.data[idx];
                const float scale = has_gamma ? gamma.data[a] : 1.0f;
                const double dxhat = static_cast<double>(g) * scale;
                sum_d += dxhat;
                sum_dxhat += dxhat * static_cast<double>(xhat);
                if (dg != nullptr) {
                    const double inc =
                        static_cast<double>(g) * static_cast<double>(xhat);
                    dg->data[a] = static_cast<float>(
                        static_cast<double>(dg->data[a]) + inc);
                }
                if (db != nullptr) {
                    db->data[a] = static_cast<float>(
                        static_cast<double>(db->data[a]) + static_cast<double>(g));
                }
            }
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * l.inner + i;
                const float xhat = (x.data[idx] - mean_f) * inv_std;
                const float g = grad_out.data[idx];
                const float scale = has_gamma ? gamma.data[a] : 1.0f;
                const double dxhat = static_cast<double>(g) * scale;
                const double dx =
                    (static_cast<double>(inv_std) / static_cast<double>(M)) *
                    (static_cast<double>(M) * dxhat - sum_d -
                     static_cast<double>(xhat) * sum_dxhat);
                grad_x.data[idx] = static_cast<float>(dx);
            }
        }
    }
    return Status::Ok;
}

Status rmsnorm_forward(TensorView x, TensorView gamma, TensorView beta,
                       MutableTensorView y, int axis, float eps) {
    int ax = 0;
    AxisLayout l;
    Status s = check_norm_common(x, y, axis, eps, ax, l);
    if (s != Status::Ok) return s;
    bool has_gamma = false, has_beta = false;
    s = prepare_optional_param(gamma, l.axis_size, has_gamma);
    if (s != Status::Ok) return s;
    s = prepare_optional_param(beta, l.axis_size, has_beta);
    if (s != Status::Ok) return s;
    if (x.numel() == 0) return Status::Ok;

    const std::size_t M = l.axis_size;
    for (std::size_t o = 0; o < l.outer; ++o) {
        for (std::size_t i = 0; i < l.inner; ++i) {
            double sq = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const double v =
                    static_cast<double>(x.data[(o * M + a) * l.inner + i]);
                sq += v * v;
            }
            double ms = sq / static_cast<double>(M);
            if (ms < 0.0) ms = 0.0;
            const float rstd =
                static_cast<float>(1.0 / std::sqrt(ms + static_cast<double>(eps)));
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * l.inner + i;
                float v = x.data[idx] * rstd;
                if (has_gamma) v *= gamma.data[a];
                if (has_beta) v += beta.data[a];
                y.data[idx] = v;
            }
        }
    }
    return Status::Ok;
}

Status rmsnorm_backward(TensorView x, TensorView grad_out, TensorView gamma,
                        MutableTensorView grad_x,
                        MutableTensorView* grad_gamma,
                        MutableTensorView* grad_beta,
                        int axis, float eps) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(grad_out);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    if (x.shape != grad_out.shape || x.shape != grad_x.shape) {
        return Status::ShapeMismatch;
    }
    if (!(eps >= 0.0f) || !std::isfinite(eps)) return Status::InvalidArgument;
    int ax = 0;
    s = normalize_axis(x.shape, axis, ax);
    if (s != Status::Ok) return s;
    const AxisLayout l = axis_layout(x.shape, ax);
    if (l.axis_size == 0) return Status::InvalidArgument;
    bool has_gamma = false;
    s = prepare_optional_param(gamma, l.axis_size, has_gamma);
    if (s != Status::Ok) return s;
    MutableTensorView* dg = nullptr;
    MutableTensorView* db = nullptr;
    s = prepare_optional_grad(grad_gamma, l.axis_size, dg);
    if (s != Status::Ok) return s;
    s = prepare_optional_grad(grad_beta, l.axis_size, db);
    if (s != Status::Ok) return s;
    if (dg != nullptr) zero_buffer(*dg);
    if (db != nullptr) zero_buffer(*db);
    if (x.numel() == 0) return Status::Ok;

    const std::size_t M = l.axis_size;
    for (std::size_t o = 0; o < l.outer; ++o) {
        for (std::size_t i = 0; i < l.inner; ++i) {
            double sq = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const double v =
                    static_cast<double>(x.data[(o * M + a) * l.inner + i]);
                sq += v * v;
            }
            double ms = sq / static_cast<double>(M);
            if (ms < 0.0) ms = 0.0;
            const float rstd =
                static_cast<float>(1.0 / std::sqrt(ms + static_cast<double>(eps)));

            double sum_dxhat = 0.0;
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * l.inner + i;
                const float xhat = x.data[idx] * rstd;
                const float g = grad_out.data[idx];
                const float scale = has_gamma ? gamma.data[a] : 1.0f;
                const double d = static_cast<double>(g) * scale;
                sum_dxhat += d * static_cast<double>(xhat);
                if (dg != nullptr) {
                    dg->data[a] = static_cast<float>(
                        static_cast<double>(dg->data[a]) +
                        static_cast<double>(g) * static_cast<double>(xhat));
                }
                if (db != nullptr) {
                    db->data[a] = static_cast<float>(
                        static_cast<double>(db->data[a]) + static_cast<double>(g));
                }
            }
            const double mean_dxhat = sum_dxhat / static_cast<double>(M);
            for (std::size_t a = 0; a < M; ++a) {
                const std::size_t idx = (o * M + a) * l.inner + i;
                const float xhat = x.data[idx] * rstd;
                const float g = grad_out.data[idx];
                const float scale = has_gamma ? gamma.data[a] : 1.0f;
                const double d = static_cast<double>(g) * scale;
                const double dx =
                    static_cast<double>(rstd) *
                    (d - static_cast<double>(xhat) * mean_dxhat);
                grad_x.data[idx] = static_cast<float>(dx);
            }
        }
    }
    return Status::Ok;
}

Status batch_norm_forward(TensorView x, TensorView gamma, TensorView beta,
                          MutableTensorView y,
                          MutableTensorView mean_out,
                          MutableTensorView inv_std_out,
                          int axis, float eps) {
    int ax = 0;
    AxisLayout l;
    Status s = check_norm_common(x, y, axis, eps, ax, l);
    if (s != Status::Ok) return s;
    if (x.rank() < 2) return Status::Unsupported;
    const std::size_t C = l.axis_size;
    bool has_gamma = false, has_beta = false;
    s = prepare_optional_param(gamma, C, has_gamma);
    if (s != Status::Ok) return s;
    s = prepare_optional_param(beta, C, has_beta);
    if (s != Status::Ok) return s;

    const bool write_mean = mean_out.data != nullptr;
    const bool write_inv = inv_std_out.data != nullptr;
    if (write_mean) {
        s = validate_view(mean_out);
        if (s != Status::Ok) return s;
        if (mean_out.numel() != C) return Status::ShapeMismatch;
    }
    if (write_inv) {
        s = validate_view(inv_std_out);
        if (s != Status::Ok) return s;
        if (inv_std_out.numel() != C) return Status::ShapeMismatch;
    }
    if (x.numel() == 0) return Status::Ok;

    const std::size_t count = l.outer * l.inner;
    if (count == 0) return Status::InvalidArgument;
    std::vector<float> mean(C, 0.0f);
    std::vector<float> inv_std(C, 0.0f);
    for (std::size_t c = 0; c < C; ++c) {
        double sum = 0.0;
        for (std::size_t o = 0; o < l.outer; ++o) {
            for (std::size_t i = 0; i < l.inner; ++i) {
                sum += static_cast<double>(x.data[(o * C + c) * l.inner + i]);
            }
        }
        const double mu = sum / static_cast<double>(count);
        double var_sum = 0.0;
        for (std::size_t o = 0; o < l.outer; ++o) {
            for (std::size_t i = 0; i < l.inner; ++i) {
                const double d =
                    static_cast<double>(x.data[(o * C + c) * l.inner + i]) - mu;
                var_sum += d * d;
            }
        }
        double var = var_sum / static_cast<double>(count);
        if (var < 0.0) var = 0.0;
        mean[c] = static_cast<float>(mu);
        inv_std[c] = static_cast<float>(
            1.0 / std::sqrt(var + static_cast<double>(eps)));
        if (write_mean) mean_out.data[c] = mean[c];
        if (write_inv) inv_std_out.data[c] = inv_std[c];
    }
    for (std::size_t o = 0; o < l.outer; ++o) {
        for (std::size_t c = 0; c < C; ++c) {
            for (std::size_t i = 0; i < l.inner; ++i) {
                const std::size_t idx = (o * C + c) * l.inner + i;
                float v = (x.data[idx] - mean[c]) * inv_std[c];
                if (has_gamma) v *= gamma.data[c];
                if (has_beta) v += beta.data[c];
                y.data[idx] = v;
            }
        }
    }
    return Status::Ok;
}

Status batch_norm_backward(TensorView x, TensorView grad_out, TensorView gamma,
                           MutableTensorView grad_x,
                           MutableTensorView* grad_gamma,
                           MutableTensorView* grad_beta,
                           int axis, float eps) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(grad_out);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    if (x.shape != grad_out.shape || x.shape != grad_x.shape) {
        return Status::ShapeMismatch;
    }
    if (!(eps >= 0.0f) || !std::isfinite(eps)) return Status::InvalidArgument;
    if (x.rank() < 2) return Status::Unsupported;
    int ax = 0;
    s = normalize_axis(x.shape, axis, ax);
    if (s != Status::Ok) return s;
    const AxisLayout l = axis_layout(x.shape, ax);
    if (l.axis_size == 0) return Status::InvalidArgument;
    const std::size_t C = l.axis_size;
    bool has_gamma = false;
    s = prepare_optional_param(gamma, C, has_gamma);
    if (s != Status::Ok) return s;
    MutableTensorView* dg = nullptr;
    MutableTensorView* db = nullptr;
    s = prepare_optional_grad(grad_gamma, C, dg);
    if (s != Status::Ok) return s;
    s = prepare_optional_grad(grad_beta, C, db);
    if (s != Status::Ok) return s;
    if (dg != nullptr) zero_buffer(*dg);
    if (db != nullptr) zero_buffer(*db);
    if (x.numel() == 0) return Status::Ok;

    const std::size_t count = l.outer * l.inner;
    if (count == 0) return Status::InvalidArgument;
    std::vector<float> mean(C, 0.0f);
    std::vector<float> inv_std(C, 0.0f);
    for (std::size_t c = 0; c < C; ++c) {
        double sum = 0.0;
        for (std::size_t o = 0; o < l.outer; ++o) {
            for (std::size_t i = 0; i < l.inner; ++i) {
                sum += static_cast<double>(x.data[(o * C + c) * l.inner + i]);
            }
        }
        const double mu = sum / static_cast<double>(count);
        double var_sum = 0.0;
        for (std::size_t o = 0; o < l.outer; ++o) {
            for (std::size_t i = 0; i < l.inner; ++i) {
                const double d =
                    static_cast<double>(x.data[(o * C + c) * l.inner + i]) - mu;
                var_sum += d * d;
            }
        }
        double var = var_sum / static_cast<double>(count);
        if (var < 0.0) var = 0.0;
        mean[c] = static_cast<float>(mu);
        inv_std[c] = static_cast<float>(
            1.0 / std::sqrt(var + static_cast<double>(eps)));
    }

    for (std::size_t c = 0; c < C; ++c) {
        double sum_d = 0.0;
        double sum_dxhat = 0.0;
        for (std::size_t o = 0; o < l.outer; ++o) {
            for (std::size_t i = 0; i < l.inner; ++i) {
                const std::size_t idx = (o * C + c) * l.inner + i;
                const float xhat = (x.data[idx] - mean[c]) * inv_std[c];
                const float g = grad_out.data[idx];
                const float scale = has_gamma ? gamma.data[c] : 1.0f;
                const double d = static_cast<double>(g) * scale;
                sum_d += d;
                sum_dxhat += d * static_cast<double>(xhat);
                if (dg != nullptr) {
                    dg->data[c] = static_cast<float>(
                        static_cast<double>(dg->data[c]) +
                        static_cast<double>(g) * static_cast<double>(xhat));
                }
                if (db != nullptr) {
                    db->data[c] = static_cast<float>(
                        static_cast<double>(db->data[c]) + static_cast<double>(g));
                }
            }
        }
        const double mean_d = sum_d / static_cast<double>(count);
        const double mean_dxhat = sum_dxhat / static_cast<double>(count);
        for (std::size_t o = 0; o < l.outer; ++o) {
            for (std::size_t i = 0; i < l.inner; ++i) {
                const std::size_t idx = (o * C + c) * l.inner + i;
                const float xhat = (x.data[idx] - mean[c]) * inv_std[c];
                const float g = grad_out.data[idx];
                const float scale = has_gamma ? gamma.data[c] : 1.0f;
                const double d = static_cast<double>(g) * scale;
                const double dx =
                    static_cast<double>(inv_std[c]) *
                    (d - mean_d - static_cast<double>(xhat) * mean_dxhat);
                grad_x.data[idx] = static_cast<float>(dx);
            }
        }
    }
    return Status::Ok;
}

}  // namespace ops
}  // namespace qwan
