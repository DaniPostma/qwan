#include "calibration.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan {
namespace runtime {
namespace earlyexit {

namespace {

float sigmoid_stable(double x) {
    if (!(x == x)) return 0.5f;
    if (x >= 0.0) {
        double e = std::exp(-x);
        return static_cast<float>(1.0 / (1.0 + e));
    }
    double e = std::exp(x);
    return static_cast<float>(e / (1.0 + e));
}

// Mean NLL of softmax(logits / T). Returns +inf on malformed values.
double mean_nll(const float* logits, const std::vector<int>& labels,
                std::size_t n, std::size_t classes, double temperature) {
    if (n == 0 || classes == 0 || logits == nullptr) return 1e30;
    if (!(temperature > 0.0) || !std::isfinite(temperature)) return 1e30;
    double total = 0.0;
    for (std::size_t s = 0; s < n; ++s) {
        const float* row = logits + s * classes;
        double max_v = -std::numeric_limits<double>::infinity();
        for (std::size_t c = 0; c < classes; ++c) {
            if (!std::isfinite(row[c])) return 1e30;
            double z = static_cast<double>(row[c]) / temperature;
            if (z > max_v) max_v = z;
        }
        double sum = 0.0;
        for (std::size_t c = 0; c < classes; ++c) {
            double z = static_cast<double>(row[c]) / temperature;
            sum += std::exp(z - max_v);
        }
        if (!(sum > 0.0) || !std::isfinite(sum)) return 1e30;
        double logsumexp = max_v + std::log(sum);
        int label = labels[s];
        if (label < 0 || label >= static_cast<int>(classes)) return 1e30;
        double logp = static_cast<double>(row[label]) / temperature - logsumexp;
        total += -logp;
    }
    return total / static_cast<double>(n);
}

}  // namespace

float max_softmax_probability(const float* logits, std::size_t n,
                              float temperature) {
    if (logits == nullptr || n == 0) return 0.0f;
    if (!(temperature > 0.0f) || !is_finite_float(temperature)) {
        temperature = 1.0f;
    }
    float max_v = -std::numeric_limits<float>::infinity();
    for (std::size_t i = 0; i < n; ++i) {
        float v = logits[i];
        if (v != v) return 0.0f;
        if (v > max_v) max_v = v;
    }
    if (!std::isfinite(static_cast<double>(max_v))) return 0.0f;
    double sum = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        sum += std::exp(static_cast<double>((logits[i] - max_v) / temperature));
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) return 0.0f;
    return static_cast<float>(1.0 / sum);
}

Status TemperatureCalibrator::fit(const float* logits,
                                  const std::vector<int>& labels,
                                  std::size_t num_classes, float l2) {
    if (logits == nullptr || num_classes < 2) return Status::InvalidArgument;
    if (labels.empty()) return Status::InvalidArgument;
    for (int label : labels) {
        if (label < 0 || label >= static_cast<int>(num_classes))
            return Status::InvalidArgument;
    }
    if (l2 < 0.0f || !is_finite_float(l2)) l2 = 0.0f;

    const std::size_t n = labels.size();
    auto objective = [&](double log_t) {
        double t = std::exp(log_t);
        double nll = mean_nll(logits, labels, n, num_classes, t);
        return nll + static_cast<double>(l2) * log_t * log_t;
    };

    // Coarse deterministic scan over T in [0.05, 20.0].
    const double lo = std::log(0.05);
    const double hi = std::log(20.0);
    const int kGrid = 81;
    double best_log_t = 0.0;
    double best_val = objective(0.0);
    for (int i = 0; i < kGrid; ++i) {
        double lt = lo + (hi - lo) * static_cast<double>(i) /
                             static_cast<double>(kGrid - 1);
        double v = objective(lt);
        if (v < best_val) {
            best_val = v;
            best_log_t = lt;
        }
    }

    // Golden-section local refinement.
    double step = (hi - lo) / static_cast<double>(kGrid - 1);
    double a = std::max(lo, best_log_t - step);
    double b = std::min(hi, best_log_t + step);
    const double inv_phi = 0.6180339887498949;
    double c = b - (b - a) * inv_phi;
    double d = a + (b - a) * inv_phi;
    double fc = objective(c);
    double fd = objective(d);
    for (int i = 0; i < 48; ++i) {
        if (fc < fd) {
            b = d;
            d = c;
            fd = fc;
            c = b - (b - a) * inv_phi;
            fc = objective(c);
        } else {
            a = c;
            c = d;
            fc = fd;
            d = a + (b - a) * inv_phi;
            fd = objective(d);
        }
    }
    double log_t = 0.5 * (a + b);
    if (objective(log_t) <= best_val) {
        best_log_t = log_t;
    }
    temperature_ = static_cast<float>(std::exp(best_log_t));
    if (!(temperature_ > 0.0f) || !is_finite_float(temperature_)) {
        temperature_ = 1.0f;
        fitted_ = false;
        return Status::InvalidArgument;
    }
    fitted_ = true;
    return Status::Ok;
}

Status TemperatureCalibrator::fit_samples(
    const std::vector<std::vector<float>>& logits,
    const std::vector<int>& labels, float l2) {
    if (logits.empty() || logits.size() != labels.size())
        return Status::InvalidArgument;
    std::size_t classes = logits[0].size();
    if (classes == 0) return Status::InvalidArgument;
    std::vector<float> flat;
    flat.reserve(logits.size() * classes);
    for (const auto& row : logits) {
        if (row.size() != classes) return Status::ShapeMismatch;
        for (float v : row) flat.push_back(v);
    }
    return fit(flat.data(), labels, classes, l2);
}

void TemperatureCalibrator::scale_logits(const float* in, float* out,
                                         std::size_t n) const {
    if (in == nullptr || out == nullptr) return;
    float t = temperature_ > 0.0f ? temperature_ : 1.0f;
    for (std::size_t i = 0; i < n; ++i) out[i] = in[i] / t;
}

float TemperatureCalibrator::confidence(const float* logits,
                                        std::size_t n) const {
    return max_softmax_probability(logits, n,
                                   temperature_ > 0.0f ? temperature_ : 1.0f);
}

float TemperatureCalibrator::nll(const float* logits,
                                 const std::vector<int>& labels,
                                 std::size_t num_classes) const {
    if (logits == nullptr || labels.empty() || num_classes == 0)
        return std::numeric_limits<float>::infinity();
    return static_cast<float>(mean_nll(
        logits, labels, labels.size(), num_classes,
        temperature_ > 0.0f ? static_cast<double>(temperature_) : 1.0));
}

Status PlattCalibrator::fit(const std::vector<float>& scores,
                            const std::vector<int>& labels, float l2,
                            int max_iters) {
    if (scores.empty() || scores.size() != labels.size())
        return Status::InvalidArgument;
    for (float s : scores) {
        if (!is_finite_float(s)) return Status::InvalidArgument;
    }
    for (int y : labels) {
        if (y != 0 && y != 1) return Status::InvalidArgument;
    }
    if (l2 < 0.0f || !is_finite_float(l2)) l2 = 0.0f;
    if (max_iters < 1) max_iters = 1;

    double a = 1.0;
    double b = 0.0;
    const double reg = l2 > 0.0f ? static_cast<double>(l2) : 1e-8;
    const std::size_t n = scores.size();

    for (int iter = 0; iter < max_iters; ++iter) {
        double ga = 0.0;
        double gb = 0.0;
        double haa = reg;
        double hab = 0.0;
        double hbb = reg;
        for (std::size_t i = 0; i < n; ++i) {
            double x = static_cast<double>(scores[i]);
            double p = sigmoid_stable(a * x + b);
            double y = static_cast<double>(labels[i]);
            double diff = y - p;
            double w = p * (1.0 - p);
            ga += diff * x;
            gb += diff;
            haa += w * x * x;
            hab += w * x;
            hbb += w;
        }
        ga -= reg * a;
        gb -= reg * b;
        if (std::fabs(ga) < 1e-9 && std::fabs(gb) < 1e-9) break;

        double det = haa * hbb - hab * hab;
        double da = 0.0;
        double db = 0.0;
        if (det > 1e-12) {
            da = (hbb * ga - hab * gb) / det;
            db = (haa * gb - hab * ga) / det;
        } else {
            da = 0.1 * ga;
            db = 0.1 * gb;
        }
        // Damped step to keep parameters finite and stable.
        double norm = std::sqrt(da * da + db * db);
        const double max_step = 5.0;
        if (norm > max_step) {
            double scale = max_step / norm;
            da *= scale;
            db *= scale;
        }
        a += da;
        b += db;
        if (!std::isfinite(a) || !std::isfinite(b)) {
            a = 1.0;
            b = 0.0;
            fitted_ = false;
            return Status::InvalidArgument;
        }
        if (std::fabs(da) < 1e-8 && std::fabs(db) < 1e-8) break;
    }
    a_ = static_cast<float>(a);
    b_ = static_cast<float>(b);
    fitted_ = true;
    return Status::Ok;
}

float PlattCalibrator::apply(float score) const {
    if (!is_finite_float(score)) return 0.0f;
    return sigmoid_stable(static_cast<double>(a_) * score + b_);
}

void PlattCalibrator::apply(const float* in, float* out, std::size_t n) const {
    if (in == nullptr || out == nullptr) return;
    for (std::size_t i = 0; i < n; ++i) out[i] = apply(in[i]);
}

float PlattCalibrator::log_loss(const std::vector<float>& scores,
                                const std::vector<int>& labels) const {
    if (scores.empty() || scores.size() != labels.size())
        return std::numeric_limits<float>::infinity();
    double total = 0.0;
    for (std::size_t i = 0; i < scores.size(); ++i) {
        double p = static_cast<double>(apply(scores[i]));
        if (p < 1e-12) p = 1e-12;
        if (p > 1.0 - 1e-12) p = 1.0 - 1e-12;
        int y = labels[i] ? 1 : 0;
        total += -(y ? std::log(p) : std::log(1.0 - p));
    }
    return static_cast<float>(total / static_cast<double>(scores.size()));
}

Status ConformalCalibrator::fit(const std::vector<float>& nonconformity_scores,
                                float alpha) {
    if (nonconformity_scores.empty()) return Status::InvalidArgument;
    if (!(alpha > 0.0f && alpha < 1.0f) || !is_finite_float(alpha))
        return Status::InvalidArgument;
    for (float s : nonconformity_scores) {
        if (!is_finite_float(s)) return Status::InvalidArgument;
    }
    scores_ = nonconformity_scores;
    std::sort(scores_.begin(), scores_.end());
    const std::size_t n = scores_.size();
    double q = std::ceil(static_cast<double>(n + 1) * (1.0 - alpha));
    if (q < 1.0) q = 1.0;
    if (q > static_cast<double>(n)) q = static_cast<double>(n);
    const std::size_t idx = static_cast<std::size_t>(q - 1.0);
    threshold_ = scores_[idx];
    alpha_ = alpha;
    ready_ = true;
    return Status::Ok;
}

Status ConformalCalibrator::fit_confidences(
    const std::vector<float>& confidences, float alpha) {
    if (confidences.empty()) return Status::InvalidArgument;
    std::vector<float> scores;
    scores.reserve(confidences.size());
    for (float c : confidences) {
        if (!is_finite_float(c)) return Status::InvalidArgument;
        scores.push_back(1.0f - clamp01(c));
    }
    return fit(scores, alpha);
}

float ConformalCalibrator::p_value(float score) const {
    if (!ready_) return 1.0f;
    if (!is_finite_float(score)) return 0.0f;
    // Number of calibration scores >= observed score.
    auto it = std::lower_bound(scores_.begin(), scores_.end(), score);
    std::size_t count = static_cast<std::size_t>(scores_.end() - it);
    return static_cast<float>(static_cast<double>(count + 1) /
                              static_cast<double>(scores_.size() + 1));
}

bool ConformalCalibrator::accept_score(float score) const {
    if (!ready_) return true;
    // Small epsilon protects against threshold round-trip noise in float.
    return score <= threshold_ + 1e-6f;
}

bool ConformalCalibrator::accept_confidence(float confidence) const {
    if (!ready_) return true;
    return accept_score(1.0f - clamp01(confidence));
}

Status CalibrationPipeline::fit_temperature(const float* logits,
                                            const std::vector<int>& labels,
                                            std::size_t num_classes) {
    return temperature_.fit(logits, labels, num_classes,
                            config_.temperature_l2);
}

Status CalibrationPipeline::fit_platt(const std::vector<float>& scores,
                                      const std::vector<int>& labels) {
    return platt_.fit(scores, labels, config_.platt_l2);
}

Status CalibrationPipeline::fit_conformal(const std::vector<float>& confidences,
                                          float alpha) {
    return conformal_.fit_confidences(confidences, alpha);
}

Status CalibrationPipeline::fit_conformal_scores(
    const std::vector<float>& scores, float alpha) {
    return conformal_.fit(scores, alpha);
}

Status CalibrationPipeline::fit_all(const float* logits,
                                    const std::vector<int>& labels,
                                    std::size_t num_classes,
                                    float conformal_alpha) {
    if (logits == nullptr || labels.empty() || num_classes < 2)
        return Status::InvalidArgument;
    const std::size_t n = labels.size();
    Status st = Status::Ok;
    if (config_.use_temperature) {
        st = fit_temperature(logits, labels, num_classes);
        if (st != Status::Ok) return st;
    }

    // Temperature-calibrated confidence per sample.
    std::vector<float> confidences(n, 0.0f);
    std::vector<int> accepted_labels(n, 0);
    for (std::size_t s = 0; s < n; ++s) {
        const float* row = logits + s * num_classes;
        confidences[s] = (config_.use_temperature && temperature_.ready())
                             ? temperature_.confidence(row, num_classes)
                             : max_softmax_probability(row, num_classes, 1.0f);
        int best = 0;
        float best_v = row[0];
        for (std::size_t c = 1; c < num_classes; ++c) {
            if (row[c] > best_v) {
                best_v = row[c];
                best = static_cast<int>(c);
            }
        }
        accepted_labels[s] = (labels[s] == best) ? 1 : 0;
    }

    if (config_.use_platt) {
        st = platt_.fit(confidences, accepted_labels, config_.platt_l2);
        if (st != Status::Ok) return st;
        for (std::size_t s = 0; s < n; ++s) {
            confidences[s] = platt_.apply(confidences[s]);
        }
    }
    if (config_.use_conformal) {
        st = conformal_.fit_confidences(confidences, conformal_alpha);
        if (st != Status::Ok) return st;
    }
    return Status::Ok;
}

float CalibrationPipeline::temperature_confidence(const float* logits,
                                                  std::size_t n) const {
    if (config_.use_temperature && temperature_.ready()) {
        return temperature_.confidence(logits, n);
    }
    return max_softmax_probability(logits, n, 1.0f);
}

float CalibrationPipeline::calibrate_confidence(const float* logits,
                                                std::size_t n) const {
    float conf = temperature_confidence(logits, n);
    if (config_.use_platt && platt_.ready()) {
        conf = platt_.apply(conf);
    }
    return clamp01(conf);
}

bool CalibrationPipeline::conformal_accept(float confidence) const {
    if (!config_.use_conformal || !conformal_.ready()) return true;
    return conformal_.accept_confidence(confidence);
}

void CalibrationPipeline::reset() {
    temperature_.reset();
    platt_.reset();
    conformal_.reset();
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
