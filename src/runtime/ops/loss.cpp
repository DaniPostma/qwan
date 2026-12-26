#include "loss.hpp"

#include <cmath>
#include <limits>
#include <vector>

namespace qwan {
namespace ops {
namespace {

Status check_loss_out(std::size_t none_numel, MutableTensorView loss_out,
                      Reduction reduction) {
    Status s = validate_view(loss_out);
    if (s != Status::Ok) return s;
    if (reduction == Reduction::None) {
        if (loss_out.numel() != none_numel) return Status::ShapeMismatch;
    } else {
        if (loss_out.numel() != 1) return Status::ShapeMismatch;
    }
    return Status::Ok;
}

struct RowInfo {
    std::size_t rows = 0;
    std::size_t classes = 0;
};

Status row_info(TensorView logits, RowInfo& info) {
    Status s = validate_view(logits);
    if (s != Status::Ok) return s;
    if (logits.rank() < 1) return Status::InvalidArgument;
    const std::size_t C =
        logits.shape.dims[static_cast<std::size_t>(logits.rank() - 1)];
    if (C == 0) return Status::InvalidArgument;
    const std::size_t total = logits.numel();
    info.classes = C;
    info.rows = total / C;
    return Status::Ok;
}

// Stable log-softmax for one row; writes log_probs and softmax probs.
// Returns InvalidArgument if the row max is not finite (e.g. all -inf / NaN).
Status row_log_softmax(const float* logits_row, std::size_t C,
                       float* logp_row, float* prob_row) {
    float max_v = -std::numeric_limits<float>::infinity();
    for (std::size_t c = 0; c < C; ++c) {
        const float v = logits_row[c];
        if (v > max_v) max_v = v;
    }
    if (!std::isfinite(max_v)) return Status::InvalidArgument;
    double sum_exp = 0.0;
    for (std::size_t c = 0; c < C; ++c) {
        const float v = logits_row[c];
        if (v == -std::numeric_limits<float>::infinity()) continue;
        sum_exp += std::exp(static_cast<double>(v) - static_cast<double>(max_v));
    }
    if (!(sum_exp > 0.0)) return Status::InvalidArgument;
    const double log_sum = std::log(sum_exp);
    const double inv_sum = 1.0 / sum_exp;
    for (std::size_t c = 0; c < C; ++c) {
        const float v = logits_row[c];
        if (v == -std::numeric_limits<float>::infinity()) {
            logp_row[c] = -std::numeric_limits<float>::infinity();
            prob_row[c] = 0.0f;
        } else {
            const double shifted = static_cast<double>(v) -
                                   static_cast<double>(max_v);
            logp_row[c] = static_cast<float>(shifted - log_sum);
            prob_row[c] = static_cast<float>(std::exp(shifted) * inv_sum);
        }
    }
    return Status::Ok;
}

Status check_soft_targets(TensorView logits, TensorView targets,
                          float label_smoothing, RowInfo& info) {
    Status s = row_info(logits, info);
    if (s != Status::Ok) return s;
    s = validate_view(targets);
    if (s != Status::Ok) return s;
    if (targets.shape != logits.shape) return Status::ShapeMismatch;
    if (!(label_smoothing >= 0.0f) || label_smoothing > 1.0f ||
        !std::isfinite(label_smoothing)) {
        return Status::InvalidArgument;
    }
    return Status::Ok;
}

Status check_index_targets(TensorView logits, TensorView targets,
                           float label_smoothing, RowInfo& info) {
    Status s = row_info(logits, info);
    if (s != Status::Ok) return s;
    s = validate_view(targets);
    if (s != Status::Ok) return s;
    if (targets.numel() != info.rows) return Status::SizeMismatch;
    Shape expected;
    expected.rank = logits.rank() - 1;
    for (int i = 0; i < expected.rank; ++i) {
        expected.dims[static_cast<std::size_t>(i)] =
            logits.shape.dims[static_cast<std::size_t>(i)];
    }
    if (targets.shape != expected) return Status::ShapeMismatch;
    if (!(label_smoothing >= 0.0f) || label_smoothing > 1.0f ||
        !std::isfinite(label_smoothing)) {
        return Status::InvalidArgument;
    }
    return Status::Ok;
}

}  // namespace

Status cross_entropy_forward(TensorView logits, TensorView targets,
                             MutableTensorView loss_out,
                             Reduction reduction, float label_smoothing) {
    RowInfo info;
    Status s = check_soft_targets(logits, targets, label_smoothing, info);
    if (s != Status::Ok) return s;
    s = check_loss_out(info.rows, loss_out, reduction);
    if (s != Status::Ok) return s;

    const std::size_t N = info.rows;
    const std::size_t C = info.classes;
    if (N == 0) {
        if (reduction != Reduction::None) loss_out.data[0] = 0.0f;
        return Status::Ok;
    }
    // Small stack only per row? C can be large; allocate temporary row buffers.
    std::vector<float> logp(C);
    std::vector<float> prob(C);
    const float eps = label_smoothing;
    const float uniform = eps / static_cast<float>(C);
    const float keep = 1.0f - eps;

    double total_loss = 0.0;
    for (std::size_t r = 0; r < N; ++r) {
        const float* lr = logits.data + r * C;
        const float* tr = targets.data + r * C;
        s = row_log_softmax(lr, C, logp.data(), prob.data());
        if (s != Status::Ok) return s;
        double row_loss = 0.0;
        for (std::size_t c = 0; c < C; ++c) {
            const float q = keep * tr[c] + uniform;
            const float lp = logp[c];
            if (q != 0.0f) {
                if (lp == -std::numeric_limits<float>::infinity()) {
                    return Status::InvalidArgument;
                }
                row_loss += static_cast<double>(q) * static_cast<double>(lp);
            }
        }
        const float loss = static_cast<float>(-row_loss);
        if (reduction == Reduction::None) {
            loss_out.data[r] = loss;
        } else {
            total_loss += static_cast<double>(loss);
        }
    }
    if (reduction == Reduction::Mean) {
        loss_out.data[0] =
            static_cast<float>(total_loss / static_cast<double>(N));
    } else if (reduction == Reduction::Sum) {
        loss_out.data[0] = static_cast<float>(total_loss);
    }
    return Status::Ok;
}

Status cross_entropy_backward(TensorView logits, TensorView targets,
                              MutableTensorView grad_logits,
                              Reduction reduction, float label_smoothing) {
    RowInfo info;
    Status s = check_soft_targets(logits, targets, label_smoothing, info);
    if (s != Status::Ok) return s;
    s = validate_view(grad_logits);
    if (s != Status::Ok) return s;
    if (grad_logits.shape != logits.shape) return Status::ShapeMismatch;

    const std::size_t N = info.rows;
    const std::size_t C = info.classes;
    if (N == 0) return Status::Ok;
    std::vector<float> logp(C);
    std::vector<float> prob(C);
    const float eps = label_smoothing;
    const float uniform = eps / static_cast<float>(C);
    const float keep = 1.0f - eps;

    double scale = 1.0;
    if (reduction == Reduction::Mean) {
        scale = 1.0 / static_cast<double>(N);
    }
    for (std::size_t r = 0; r < N; ++r) {
        const float* lr = logits.data + r * C;
        const float* tr = targets.data + r * C;
        float* gr = grad_logits.data + r * C;
        s = row_log_softmax(lr, C, logp.data(), prob.data());
        if (s != Status::Ok) return s;
        double qsum = 0.0;
        for (std::size_t c = 0; c < C; ++c) {
            qsum += static_cast<double>(keep * tr[c] + uniform);
        }
        for (std::size_t c = 0; c < C; ++c) {
            const double q = static_cast<double>(keep * tr[c] + uniform);
            const double g = qsum * static_cast<double>(prob[c]) - q;
            gr[c] = static_cast<float>(g * scale);
        }
    }
    return Status::Ok;
}

Status cross_entropy_indices_forward(TensorView logits, TensorView targets,
                                     MutableTensorView loss_out,
                                     Reduction reduction, float label_smoothing,
                                     int ignore_index) {
    RowInfo info;
    Status s = check_index_targets(logits, targets, label_smoothing, info);
    if (s != Status::Ok) return s;
    s = check_loss_out(info.rows, loss_out, reduction);
    if (s != Status::Ok) return s;

    const std::size_t N = info.rows;
    const std::size_t C = info.classes;
    if (N == 0) {
        if (reduction != Reduction::None) loss_out.data[0] = 0.0f;
        return Status::Ok;
    }
    std::vector<float> logp(C);
    std::vector<float> prob(C);
    const float eps = label_smoothing;
    const float uniform = eps / static_cast<float>(C);
    const float keep = 1.0f - eps;
    const float ignore_f = static_cast<float>(ignore_index);

    double total_loss = 0.0;
    std::size_t valid = 0;
    for (std::size_t r = 0; r < N; ++r) {
        const float label_f = targets.data[r];
        if (label_f == ignore_f) {
            if (reduction == Reduction::None) loss_out.data[r] = 0.0f;
            continue;
        }
        if (!std::isfinite(label_f)) return Status::InvalidArgument;
        const float rounded = std::floor(label_f);
        if (rounded != label_f || rounded < 0.0f ||
            static_cast<std::size_t>(rounded) >= C) {
            return Status::InvalidArgument;
        }
        const std::size_t label = static_cast<std::size_t>(rounded);
        const float* lr = logits.data + r * C;
        s = row_log_softmax(lr, C, logp.data(), prob.data());
        if (s != Status::Ok) return s;

        double row_loss = 0.0;
        for (std::size_t c = 0; c < C; ++c) {
            const float q = (c == label ? keep : 0.0f) + uniform;
            if (q != 0.0f) {
                if (logp[c] == -std::numeric_limits<float>::infinity()) {
                    return Status::InvalidArgument;
                }
                row_loss += static_cast<double>(q) * static_cast<double>(logp[c]);
            }
        }
        const float loss = static_cast<float>(-row_loss);
        if (reduction == Reduction::None) {
            loss_out.data[r] = loss;
        } else {
            total_loss += static_cast<double>(loss);
        }
        ++valid;
    }
    if (reduction == Reduction::Mean) {
        loss_out.data[0] =
            valid > 0 ? static_cast<float>(total_loss /
                                           static_cast<double>(valid))
                      : 0.0f;
    } else if (reduction == Reduction::Sum) {
        loss_out.data[0] = static_cast<float>(total_loss);
    }
    return Status::Ok;
}

Status cross_entropy_indices_backward(TensorView logits, TensorView targets,
                                      MutableTensorView grad_logits,
                                      Reduction reduction, float label_smoothing,
                                      int ignore_index) {
    RowInfo info;
    Status s = check_index_targets(logits, targets, label_smoothing, info);
    if (s != Status::Ok) return s;
    s = validate_view(grad_logits);
    if (s != Status::Ok) return s;
    if (grad_logits.shape != logits.shape) return Status::ShapeMismatch;

    const std::size_t N = info.rows;
    const std::size_t C = info.classes;
    if (N == 0) return Status::Ok;
    const float eps = label_smoothing;
    const float uniform = eps / static_cast<float>(C);
    const float keep = 1.0f - eps;
    const float ignore_f = static_cast<float>(ignore_index);

    // Count valid samples first for mean reduction (deterministic, no partials).
    std::size_t valid = 0;
    for (std::size_t r = 0; r < N; ++r) {
        if (targets.data[r] != ignore_f) ++valid;
    }
    double scale = 1.0;
    if (reduction == Reduction::Mean) {
        scale = valid > 0 ? 1.0 / static_cast<double>(valid) : 0.0;
    }
    std::vector<float> logp(C);
    std::vector<float> prob(C);
    for (std::size_t r = 0; r < N; ++r) {
        float* gr = grad_logits.data + r * C;
        const float label_f = targets.data[r];
        if (label_f == ignore_f) {
            for (std::size_t c = 0; c < C; ++c) gr[c] = 0.0f;
            continue;
        }
        if (!std::isfinite(label_f)) return Status::InvalidArgument;
        const float rounded = std::floor(label_f);
        if (rounded != label_f || rounded < 0.0f ||
            static_cast<std::size_t>(rounded) >= C) {
            return Status::InvalidArgument;
        }
        const std::size_t label = static_cast<std::size_t>(rounded);
        const float* lr = logits.data + r * C;
        s = row_log_softmax(lr, C, logp.data(), prob.data());
        if (s != Status::Ok) return s;
        for (std::size_t c = 0; c < C; ++c) {
            const double q =
                static_cast<double>((c == label ? keep : 0.0f) + uniform);
            double g = static_cast<double>(prob[c]) - q;
            g *= scale;
            gr[c] = static_cast<float>(g);
        }
    }
    return Status::Ok;
}

Status mse_forward(TensorView x, TensorView target, MutableTensorView loss_out,
                   Reduction reduction) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(target);
    if (s != Status::Ok) return s;
    if (x.shape != target.shape) return Status::ShapeMismatch;
    s = check_loss_out(x.numel(), loss_out, reduction);
    if (s != Status::Ok) return s;
    const std::size_t N = x.numel();
    if (N == 0) {
        if (reduction != Reduction::None) loss_out.data[0] = 0.0f;
        return Status::Ok;
    }
    double total = 0.0;
    for (std::size_t i = 0; i < N; ++i) {
        const double d = static_cast<double>(x.data[i]) -
                         static_cast<double>(target.data[i]);
        const float v = static_cast<float>(d * d);
        if (reduction == Reduction::None) {
            loss_out.data[i] = v;
        } else {
            total += static_cast<double>(v);
        }
    }
    if (reduction == Reduction::Mean) {
        loss_out.data[0] = static_cast<float>(total / static_cast<double>(N));
    } else if (reduction == Reduction::Sum) {
        loss_out.data[0] = static_cast<float>(total);
    }
    return Status::Ok;
}

Status mse_backward(TensorView x, TensorView target, MutableTensorView grad_x,
                    Reduction reduction) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(target);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    if (x.shape != target.shape || x.shape != grad_x.shape) {
        return Status::ShapeMismatch;
    }
    const std::size_t N = x.numel();
    if (N == 0) return Status::Ok;
    double scale = 2.0;
    if (reduction == Reduction::Mean) {
        scale = 2.0 / static_cast<double>(N);
    }
    for (std::size_t i = 0; i < N; ++i) {
        const double d = static_cast<double>(x.data[i]) -
                         static_cast<double>(target.data[i]);
        grad_x.data[i] = static_cast<float>(scale * d);
    }
    return Status::Ok;
}

Status l1_forward(TensorView x, TensorView target, MutableTensorView loss_out,
                  Reduction reduction) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(target);
    if (s != Status::Ok) return s;
    if (x.shape != target.shape) return Status::ShapeMismatch;
    s = check_loss_out(x.numel(), loss_out, reduction);
    if (s != Status::Ok) return s;
    const std::size_t N = x.numel();
    if (N == 0) {
        if (reduction != Reduction::None) loss_out.data[0] = 0.0f;
        return Status::Ok;
    }
    double total = 0.0;
    for (std::size_t i = 0; i < N; ++i) {
        const float v = std::fabs(x.data[i] - target.data[i]);
        if (reduction == Reduction::None) {
            loss_out.data[i] = v;
        } else {
            total += static_cast<double>(v);
        }
    }
    if (reduction == Reduction::Mean) {
        loss_out.data[0] = static_cast<float>(total / static_cast<double>(N));
    } else if (reduction == Reduction::Sum) {
        loss_out.data[0] = static_cast<float>(total);
    }
    return Status::Ok;
}

Status l1_backward(TensorView x, TensorView target, MutableTensorView grad_x,
                   Reduction reduction) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(target);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    if (x.shape != target.shape || x.shape != grad_x.shape) {
        return Status::ShapeMismatch;
    }
    const std::size_t N = x.numel();
    if (N == 0) return Status::Ok;
    double scale = 1.0;
    if (reduction == Reduction::Mean) {
        scale = 1.0 / static_cast<double>(N);
    }
    for (std::size_t i = 0; i < N; ++i) {
        const float d = x.data[i] - target.data[i];
        const float sgn = d > 0.0f ? 1.0f : (d < 0.0f ? -1.0f : 0.0f);
        grad_x.data[i] = static_cast<float>(scale * static_cast<double>(sgn));
    }
    return Status::Ok;
}

}  // namespace ops
}  // namespace qwan
