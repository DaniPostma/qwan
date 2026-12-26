#include "training_hooks.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan {
namespace runtime {
namespace earlyexit {

namespace {

float sigmoid_f(double x) {
    if (x >= 0.0) {
        double e = std::exp(-x);
        return static_cast<float>(1.0 / (1.0 + e));
    }
    double e = std::exp(x);
    return static_cast<float>(e / (1.0 + e));
}

void zero_vec(std::vector<float>& v) {
    std::fill(v.begin(), v.end(), 0.0f);
}

float vec_norm_sq(const std::vector<float>& v) {
    double s = 0.0;
    for (float x : v) s += static_cast<double>(x) * static_cast<double>(x);
    return static_cast<float>(s);
}

void apply_sgd_momentum(std::vector<float>& param, std::vector<float>& vel,
                        const std::vector<float>& grad, float lr,
                        float momentum, float scale) {
    const std::size_t n = param.size();
    for (std::size_t i = 0; i < n; ++i) {
        float g = grad[i] * scale;
        vel[i] = momentum * vel[i] + g;
        param[i] -= lr * vel[i];
    }
}

}  // namespace

Status TrainConfig::validate() const {
    if (!is_finite_float(learning_rate) || learning_rate <= 0.0f)
        return Status::InvalidArgument;
    if (!is_finite_float(weight_decay) || weight_decay < 0.0f)
        return Status::InvalidArgument;
    if (!is_finite_float(momentum) || momentum < 0.0f || momentum >= 1.0f)
        return Status::InvalidArgument;
    if (epochs <= 0 || batch_size <= 0) return Status::InvalidArgument;
    if (!is_finite_float(grad_clip)) return Status::InvalidArgument;
    switch (loss) {
        case LossType::Auto:
        case LossType::MSE:
        case LossType::BCE:
        case LossType::CrossEntropy:
            break;
        default:
            return Status::InvalidArgument;
    }
    return Status::Ok;
}

Status ExitHeadTrainer::add_sample(const ExitSample& sample) {
    if (sample.layer < 0) return Status::InvalidArgument;
    if (sample.input.empty()) return Status::InvalidArgument;
    if (!is_finite_float(sample.weight) || sample.weight < 0.0f)
        return Status::InvalidArgument;
    samples_.push_back(sample);
    return Status::Ok;
}

Status ExitHeadTrainer::add_logit_sample(
    int layer, const std::vector<float>& input,
    const std::vector<float>& target_logits, float weight) {
    ExitSample s;
    s.layer = layer;
    s.input = input;
    s.target_logits = target_logits;
    s.weight = weight;
    return add_sample(s);
}

Status ExitHeadTrainer::add_label_sample(int layer,
                                         const std::vector<float>& input,
                                         int target_label, float weight) {
    ExitSample s;
    s.layer = layer;
    s.input = input;
    s.target_label = target_label;
    s.weight = weight;
    return add_sample(s);
}

Status ExitHeadTrainer::add_confidence_sample(
    int layer, const std::vector<float>& input, float target_confidence,
    float weight) {
    ExitSample s;
    s.layer = layer;
    s.input = input;
    s.target_confidence = target_confidence;
    s.weight = weight;
    return add_sample(s);
}

std::size_t ExitHeadTrainer::sample_count_for_layer(int layer) const {
    std::size_t count = 0;
    for (const auto& s : samples_) {
        if (s.layer == layer) ++count;
    }
    return count;
}

Status ExitHeadTrainer::train(ConfidenceHead& head, int layer,
                              TrainStats* stats) {
    Status st = config_.validate();
    if (st != Status::Ok) return st;
    if (!head.initialized()) return Status::InvalidState;
    const HeadConfig& hc = head.config();
    const std::size_t in = hc.input_dim;
    const std::size_t out = hc.output_dim;
    const std::size_t hidden = hc.hidden_dim;

    std::vector<const ExitSample*> selected;
    selected.reserve(samples_.size());
    for (const auto& s : samples_) {
        if (s.layer != layer) continue;
        if (s.input.size() != in) return Status::ShapeMismatch;
        selected.push_back(&s);
    }
    if (selected.empty()) return Status::InvalidArgument;

    HeadWeights& w = head.mutable_weights();
    if (!w.matches(hc)) return Status::InvalidState;
    const bool mlp = hc.kind == HeadKind::MLP;

    // Gradient buffers.
    std::vector<float> gw1(w.w1.size(), 0.0f);
    std::vector<float> gb1(w.b1.size(), 0.0f);
    std::vector<float> gw2(w.w2.size(), 0.0f);
    std::vector<float> gb2(w.b2.size(), 0.0f);
    // Momentum buffers.
    std::vector<float> vw1(w.w1.size(), 0.0f);
    std::vector<float> vb1(w.b1.size(), 0.0f);
    std::vector<float> vw2(w.w2.size(), 0.0f);
    std::vector<float> vb2(w.b2.size(), 0.0f);

    std::vector<float> logits(out);
    std::vector<float> dlogits(out);
    std::vector<float> probs(out);
    std::vector<float> hidden_pre;
    std::vector<float> hidden_post;
    std::vector<float> dh(hidden);
    std::vector<float> dpre(hidden);

    TrainStats result;
    result.samples_used = static_cast<uint64_t>(selected.size());
    bool first_epoch = true;
    float previous_loss = 0.0f;

    for (int epoch = 0; epoch < config_.epochs; ++epoch) {
        double epoch_loss = 0.0;
        std::size_t epoch_count = 0;

        for (std::size_t start = 0; start < selected.size();
             start += static_cast<std::size_t>(config_.batch_size)) {
            const std::size_t end = std::min(
                selected.size(),
                start + static_cast<std::size_t>(config_.batch_size));
            const std::size_t batch_n = end - start;
            zero_vec(gw1);
            zero_vec(gb1);
            zero_vec(gw2);
            zero_vec(gb2);
            double batch_loss = 0.0;

            for (std::size_t bi = start; bi < end; ++bi) {
                const ExitSample& s = *selected[bi];
                const float weight = s.weight;
                st = head.forward_detailed(s.input.data(), in, logits.data(),
                                           out, &hidden_pre, &hidden_post);
                if (st != Status::Ok) return st;

                // Determine effective loss type.
                LossType lt = config_.loss;
                if (lt == LossType::Auto) {
                    if (!s.target_logits.empty()) {
                        lt = LossType::MSE;
                    } else if (out == 1 &&
                               (s.target_confidence >= 0.0f ||
                                s.target_label == 0 ||
                                s.target_label == 1)) {
                        lt = LossType::BCE;
                    } else {
                        lt = LossType::CrossEntropy;
                    }
                }

                double loss = 0.0;
                if (lt == LossType::MSE) {
                    if (s.target_logits.size() != out)
                        return Status::ShapeMismatch;
                    double sq = 0.0;
                    for (std::size_t o = 0; o < out; ++o) {
                        double diff = static_cast<double>(logits[o]) -
                                      static_cast<double>(s.target_logits[o]);
                        sq += diff * diff;
                        dlogits[o] = static_cast<float>(diff) * weight;
                    }
                    loss = 0.5 * sq;
                } else if (lt == LossType::BCE) {
                    if (out != 1) return Status::ShapeMismatch;
                    double target = 0.0;
                    if (s.target_confidence >= 0.0f) {
                        target = clamp01(s.target_confidence);
                    } else if (s.target_label == 0 || s.target_label == 1) {
                        target = static_cast<double>(s.target_label);
                    } else {
                        return Status::InvalidArgument;
                    }
                    double z = static_cast<double>(logits[0]);
                    double softplus = std::max(z, 0.0) +
                                      std::log1p(std::exp(-std::fabs(z)));
                    loss = softplus - target * z;
                    dlogits[0] = static_cast<float>(
                        (static_cast<double>(sigmoid_f(z)) - target) *
                        static_cast<double>(weight));
                } else {  // CrossEntropy
                    int label = s.target_label;
                    if (label < 0 || label >= static_cast<int>(out))
                        return Status::InvalidArgument;
                    double max_v = logits[0];
                    for (std::size_t o = 1; o < out; ++o) {
                        if (logits[o] > max_v) max_v = logits[o];
                    }
                    double sum = 0.0;
                    for (std::size_t o = 0; o < out; ++o) {
                        double e = std::exp(static_cast<double>(logits[o]) -
                                            max_v);
                        probs[o] = static_cast<float>(e);
                        sum += e;
                    }
                    if (!(sum > 0.0) || !std::isfinite(sum))
                        return Status::InvalidArgument;
                    for (std::size_t o = 0; o < out; ++o) {
                        double p = static_cast<double>(probs[o]) / sum;
                        double y = (static_cast<int>(o) == label) ? 1.0 : 0.0;
                        dlogits[o] = static_cast<float>((p - y) *
                                                        static_cast<double>(weight));
                    }
                    loss = -(static_cast<double>(logits[static_cast<std::size_t>(label)]) -
                             (max_v + std::log(sum)));
                }
                if (!std::isfinite(loss)) return Status::InvalidArgument;
                batch_loss += loss * static_cast<double>(weight);

                // Backpropagate dlogits into weights.
                if (!mlp) {
                    for (std::size_t o = 0; o < out; ++o) {
                        const float dl = dlogits[o];
                        const std::size_t row = o * in;
                        for (std::size_t i = 0; i < in; ++i) {
                            gw1[row + i] += dl * s.input[i];
                        }
                        if (hc.bias) gb1[o] += dl;
                    }
                } else {
                    for (std::size_t o = 0; o < out; ++o) {
                        const float dl = dlogits[o];
                        const std::size_t row = o * hidden;
                        for (std::size_t h = 0; h < hidden; ++h) {
                            gw2[row + h] += dl * hidden_post[h];
                        }
                        if (hc.bias) gb2[o] += dl;
                    }
                    for (std::size_t h = 0; h < hidden; ++h) {
                        double acc = 0.0;
                        for (std::size_t o = 0; o < out; ++o) {
                            acc += static_cast<double>(
                                       w.w2[o * hidden + h]) *
                                   static_cast<double>(dlogits[o]);
                        }
                        dh[h] = static_cast<float>(acc);
                        dpre[h] = dh[h] *
                                  activation_derivative(hc.activation,
                                                        hidden_pre[h]);
                    }
                    for (std::size_t h = 0; h < hidden; ++h) {
                        const float dl = dpre[h];
                        const std::size_t row = h * in;
                        for (std::size_t i = 0; i < in; ++i) {
                            gw1[row + i] += dl * s.input[i];
                        }
                        if (hc.bias) gb1[h] += dl;
                    }
                }
            }

            // Average gradients, add weight decay, clip global norm.
            const float inv_n = 1.0f / static_cast<float>(batch_n);
            for (float& g : gw1) g *= inv_n;
            for (float& g : gb1) g *= inv_n;
            for (float& g : gw2) g *= inv_n;
            for (float& g : gb2) g *= inv_n;
            if (config_.weight_decay > 0.0f) {
                for (std::size_t i = 0; i < gw1.size(); ++i)
                    gw1[i] += config_.weight_decay * w.w1[i];
                for (std::size_t i = 0; i < gw2.size(); ++i)
                    gw2[i] += config_.weight_decay * w.w2[i];
            }
            if (config_.grad_clip > 0.0f) {
                double norm_sq = static_cast<double>(vec_norm_sq(gw1)) +
                                 static_cast<double>(vec_norm_sq(gb1)) +
                                 static_cast<double>(vec_norm_sq(gw2)) +
                                 static_cast<double>(vec_norm_sq(gb2));
                double norm = std::sqrt(norm_sq);
                if (norm > static_cast<double>(config_.grad_clip) &&
                    norm > 0.0) {
                    float scale = static_cast<float>(
                        static_cast<double>(config_.grad_clip) / norm);
                    for (float& g : gw1) g *= scale;
                    for (float& g : gb1) g *= scale;
                    for (float& g : gw2) g *= scale;
                    for (float& g : gb2) g *= scale;
                }
            }

            apply_sgd_momentum(w.w1, vw1, gw1, config_.learning_rate,
                               config_.momentum, 1.0f);
            apply_sgd_momentum(w.b1, vb1, gb1, config_.learning_rate,
                               config_.momentum, 1.0f);
            apply_sgd_momentum(w.w2, vw2, gw2, config_.learning_rate,
                               config_.momentum, 1.0f);
            apply_sgd_momentum(w.b2, vb2, gb2, config_.learning_rate,
                               config_.momentum, 1.0f);

            epoch_loss += batch_loss;
            epoch_count += batch_n;
        }

        float mean_loss = epoch_count > 0
                              ? static_cast<float>(epoch_loss /
                                                   static_cast<double>(epoch_count))
                              : 0.0f;
        if (first_epoch) {
            result.initial_loss = mean_loss;
            first_epoch = false;
        } else if (std::fabs(mean_loss - previous_loss) < 1e-7f) {
            result.converged = true;
        }
        previous_loss = mean_loss;
        result.final_loss = mean_loss;
        result.epochs_run = epoch + 1;
    }
    if (result.final_loss <= 1e-7f) result.converged = true;
    if (stats != nullptr) *stats = result;
    return Status::Ok;
}

void ExitTrainingRecorder::observe_layer_output(
    int layer, const float* hidden, std::size_t hidden_dim, const float* logits,
    std::size_t logits_dim, uint64_t token) const {
    if (hooks_.on_layer_output) {
        hooks_.on_layer_output(layer, hidden, hidden_dim, logits, logits_dim,
                               token);
    }
}

void ExitTrainingRecorder::observe_decision(
    const ExitDecision& decision) const {
    if (hooks_.on_exit_decision) hooks_.on_exit_decision(decision);
}

std::size_t ExitTrainingRecorder::record_sample(ExitSample sample) {
    samples_.push_back(sample);
    if (hooks_.on_sample) hooks_.on_sample(samples_.back());
    return samples_.size() - 1;
}

Status CalibrationCollector::add_logits(const float* logits,
                                        std::size_t logits_dim, int label) {
    if (logits == nullptr || logits_dim == 0) return Status::InvalidArgument;
    if (label < 0 || label >= static_cast<int>(logits_dim))
        return Status::InvalidArgument;
    if (logits_dim_ == 0) {
        logits_dim_ = logits_dim;
    } else if (logits_dim_ != logits_dim) {
        return Status::ShapeMismatch;
    }
    for (std::size_t i = 0; i < logits_dim; ++i) {
        if (!is_finite_float(logits[i])) return Status::InvalidArgument;
        logits_.push_back(logits[i]);
    }
    labels_.push_back(label);
    if (hooks_.on_logits) hooks_.on_logits(logits, logits_dim, label);
    return Status::Ok;
}

void CalibrationCollector::add_confidence(float confidence, int accepted) {
    int a = accepted ? 1 : 0;
    float c = clamp01(confidence);
    confidences_.push_back(c);
    accepted_.push_back(a);
    if (hooks_.on_confidence) hooks_.on_confidence(c, a);
}

void CalibrationCollector::clear() {
    logits_.clear();
    labels_.clear();
    confidences_.clear();
    accepted_.clear();
    logits_dim_ = 0;
}

Status CalibrationCollector::fit_temperature(TemperatureCalibrator& cal,
                                             float l2) const {
    if (labels_.empty() || logits_dim_ == 0) return Status::InvalidArgument;
    if (logits_.size() != labels_.size() * logits_dim_)
        return Status::InvalidState;
    return cal.fit(logits_.data(), labels_, logits_dim_, l2);
}

Status CalibrationCollector::fit_platt(PlattCalibrator& cal,
                                       float l2) const {
    if (confidences_.empty() || confidences_.size() != accepted_.size())
        return Status::InvalidArgument;
    return cal.fit(confidences_, accepted_, l2);
}

Status CalibrationCollector::fit_conformal(ConformalCalibrator& cal,
                                           float alpha) const {
    if (confidences_.empty()) return Status::InvalidArgument;
    return cal.fit_confidences(confidences_, alpha);
}

Status CalibrationCollector::fit_conformal_scores(ConformalCalibrator& cal,
                                                  float alpha) const {
    if (confidences_.empty()) return Status::InvalidArgument;
    std::vector<float> scores;
    scores.reserve(confidences_.size());
    for (float c : confidences_) scores.push_back(1.0f - clamp01(c));
    return cal.fit(scores, alpha);
}

Status CalibrationCollector::fit_pipeline(CalibrationPipeline& pipeline,
                                          float alpha) const {
    const CalibrationConfig& cfg = pipeline.config();
    std::vector<float> calibrated_conf;
    calibrated_conf.reserve(labels_.size());

    if (!labels_.empty() && logits_dim_ > 0) {
        Status st = Status::Ok;
        if (cfg.use_temperature) {
            st = pipeline.fit_temperature(logits_.data(), labels_, logits_dim_);
            if (st != Status::Ok) return st;
        }
        const std::size_t n = labels_.size();
        calibrated_conf.resize(n);
        std::vector<int> accepted(n, 0);
        for (std::size_t s = 0; s < n; ++s) {
            const float* row = logits_.data() + s * logits_dim_;
            calibrated_conf[s] =
                (cfg.use_temperature &&
                 pipeline.temperature_calibrator().ready())
                    ? pipeline.temperature_calibrator().confidence(
                          row, logits_dim_)
                    : max_softmax_probability(row, logits_dim_, 1.0f);
            int best = 0;
            float best_v = row[0];
            for (std::size_t c = 1; c < logits_dim_; ++c) {
                if (row[c] > best_v) {
                    best_v = row[c];
                    best = static_cast<int>(c);
                }
            }
            accepted[s] = (labels_[s] == best) ? 1 : 0;
        }
        if (cfg.use_platt) {
            st = pipeline.fit_platt(calibrated_conf, accepted);
            if (st != Status::Ok) return st;
            for (float& c : calibrated_conf) {
                c = pipeline.platt_calibrator().apply(c);
            }
        }
    } else if (!confidences_.empty() &&
               confidences_.size() == accepted_.size()) {
        calibrated_conf = confidences_;
        if (cfg.use_platt) {
            Status st = pipeline.fit_platt(calibrated_conf, accepted_);
            if (st != Status::Ok) return st;
            for (float& c : calibrated_conf) {
                c = pipeline.platt_calibrator().apply(c);
            }
        }
    } else {
        return Status::InvalidArgument;
    }

    if (cfg.use_conformal) {
        return pipeline.fit_conformal(calibrated_conf, alpha);
    }
    return Status::Ok;
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
