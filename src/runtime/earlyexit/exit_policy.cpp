#include "exit_policy.hpp"

#include <cmath>
#include <limits>

namespace qwan {
namespace runtime {
namespace earlyexit {

Status ExitPolicyConfig::validate() const {
    if (!is_finite_float(confidence_threshold) ||
        confidence_threshold < 0.0f || confidence_threshold > 1.0f)
        return Status::InvalidArgument;
    if (!is_finite_float(entropy_max) || entropy_max < 0.0f)
        return Status::InvalidArgument;
    if (!is_finite_float(margin_min) || margin_min < 0.0f ||
        margin_min > 1.0f)
        return Status::InvalidArgument;
    if (min_exit_layer < 0) return Status::InvalidArgument;
    if (max_exit_layer != -1 && max_exit_layer < min_exit_layer)
        return Status::InvalidArgument;
    switch (method) {
        case ExitMethod::Threshold:
        case ExitMethod::Entropy:
        case ExitMethod::Margin:
        case ExitMethod::Combined:
        case ExitMethod::Conformal:
            break;
        default:
            return Status::InvalidArgument;
    }
    return Status::Ok;
}

Status compute_softmax_probabilities(const float* logits, std::size_t n,
                                     float* out) {
    if (logits == nullptr || out == nullptr || n == 0)
        return Status::InvalidArgument;
    float max_v = -std::numeric_limits<float>::infinity();
    for (std::size_t i = 0; i < n; ++i) {
        if (!is_finite_float(logits[i])) return Status::InvalidArgument;
        if (logits[i] > max_v) max_v = logits[i];
    }
    double sum = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        double e = std::exp(static_cast<double>(logits[i] - max_v));
        out[i] = static_cast<float>(e);
        sum += e;
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) return Status::InvalidArgument;
    double inv = 1.0 / sum;
    for (std::size_t i = 0; i < n; ++i) {
        out[i] = static_cast<float>(static_cast<double>(out[i]) * inv);
    }
    return Status::Ok;
}

Status compute_exit_scores(const float* logits, std::size_t n,
                           ExitScores& out) {
    if (logits == nullptr || n == 0) return Status::InvalidArgument;
    std::vector<float> probs(n);
    Status st = compute_softmax_probabilities(logits, n, probs.data());
    if (st != Status::Ok) return st;

    out = ExitScores{};
    out.classes = n;

    // Top logits (needed for diagnostics and logit-gap experiments).
    std::size_t idx1 = 0;
    out.top1_logit = logits[0];
    for (std::size_t i = 1; i < n; ++i) {
        if (logits[i] > out.top1_logit) {
            out.top1_logit = logits[i];
            idx1 = i;
        }
    }
    if (n > 1) {
        bool have2 = false;
        float top2 = -std::numeric_limits<float>::infinity();
        for (std::size_t i = 0; i < n; ++i) {
            if (i == idx1) continue;
            if (!have2 || logits[i] > top2) {
                top2 = logits[i];
                have2 = true;
            }
        }
        out.top2_logit = top2;
    } else {
        out.top2_logit = out.top1_logit;
    }

    // Probabilities: max and second max, entropy.
    std::size_t p1 = 0;
    float max_p = probs[0];
    for (std::size_t i = 1; i < n; ++i) {
        if (probs[i] > max_p) {
            max_p = probs[i];
            p1 = i;
        }
    }
    float second_p = 0.0f;
    for (std::size_t i = 0; i < n; ++i) {
        if (i == p1) continue;
        if (probs[i] > second_p) second_p = probs[i];
    }
    double entropy = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        double p = probs[i];
        if (p > 0.0) entropy -= p * std::log(p);
    }
    if (entropy < 0.0) entropy = 0.0;  // round-off guard

    out.confidence = clamp01(max_p);
    out.margin = n > 1 ? clamp01(max_p - second_p) : 1.0f;
    out.entropy = static_cast<float>(entropy);
    return Status::Ok;
}

Status ExitPolicy::set_config(const ExitPolicyConfig& cfg) {
    Status st = cfg.validate();
    if (st != Status::Ok) return st;
    config_ = cfg;
    return Status::Ok;
}

float ExitPolicy::effective_entropy(const ExitScores& scores) const {
    if (!config_.normalize_entropy) return scores.entropy;
    if (scores.classes <= 1) return 0.0f;
    double denom = std::log(static_cast<double>(scores.classes));
    if (!(denom > 0.0)) return 0.0f;
    return static_cast<float>(static_cast<double>(scores.entropy) / denom);
}

bool ExitPolicy::gate_met(const ExitScores& scores,
                          float calibrated_confidence,
                          const CalibrationPipeline* calibration,
                          float* effective_threshold,
                          ExitReason* reason) const {
    if (effective_threshold != nullptr) *effective_threshold = 0.0f;
    if (reason != nullptr) *reason = ExitReason::None;

    const float cal = calibrated_confidence;
    switch (config_.method) {
        case ExitMethod::Threshold: {
            if (effective_threshold != nullptr)
                *effective_threshold = config_.confidence_threshold;
            bool met = is_finite_float(cal) &&
                       cal >= config_.confidence_threshold;
            if (met && reason != nullptr) *reason = ExitReason::Confidence;
            return met;
        }
        case ExitMethod::Entropy: {
            float ent = effective_entropy(scores);
            if (effective_threshold != nullptr)
                *effective_threshold = config_.entropy_max;
            bool met = is_finite_float(ent) && ent <= config_.entropy_max;
            if (met && reason != nullptr) *reason = ExitReason::Entropy;
            return met;
        }
        case ExitMethod::Margin: {
            if (effective_threshold != nullptr)
                *effective_threshold = config_.margin_min;
            bool met = is_finite_float(scores.margin) &&
                       scores.margin >= config_.margin_min;
            if (met && reason != nullptr) *reason = ExitReason::Margin;
            return met;
        }
        case ExitMethod::Combined: {
            if (effective_threshold != nullptr)
                *effective_threshold = config_.confidence_threshold;
            bool conf_ok = is_finite_float(cal) &&
                           cal >= config_.confidence_threshold;
            bool ent_ok = true;
            if (config_.check_entropy) {
                float ent = effective_entropy(scores);
                ent_ok = is_finite_float(ent) &&
                         ent <= config_.entropy_max;
            }
            bool margin_ok = true;
            if (config_.check_margin) {
                margin_ok = is_finite_float(scores.margin) &&
                            scores.margin >= config_.margin_min;
            }
            bool met = conf_ok && ent_ok && margin_ok;
            if (met && reason != nullptr) *reason = ExitReason::Combined;
            return met;
        }
        case ExitMethod::Conformal: {
            if (calibration != nullptr &&
                calibration->config().use_conformal &&
                calibration->conformal_calibrator().ready()) {
                float thresh = 1.0f -
                    calibration->conformal_threshold();
                if (effective_threshold != nullptr)
                    *effective_threshold = thresh;
                bool met = calibration->conformal_accept(cal);
                if (met && reason != nullptr) *reason = ExitReason::Conformal;
                return met;
            }
            if (effective_threshold != nullptr)
                *effective_threshold = config_.confidence_threshold;
            bool met = is_finite_float(cal) &&
                       cal >= config_.confidence_threshold;
            if (met && reason != nullptr) *reason = ExitReason::Conformal;
            return met;
        }
    }
    return false;
}

ExitDecision ExitPolicy::evaluate_scores(int layer, const ExitScores& scores,
                                         float calibrated_confidence,
                                         const CalibrationPipeline* calibration,
                                         int slot, uint64_t token) const {
    ExitDecision d;
    d.layer = layer;
    d.slot = slot;
    d.token = token;
    d.confidence = scores.confidence;
    d.calibrated_confidence = calibrated_confidence;
    d.entropy = scores.entropy;
    d.margin = scores.margin;

    if (layer < config_.min_exit_layer) {
        d.should_exit = false;
        d.reason = ExitReason::MinLayer;
        return d;
    }
    if (config_.max_exit_layer >= 0 && layer >= config_.max_exit_layer &&
        config_.force_exit_at_max) {
        d.should_exit = true;
        d.reason = ExitReason::MaxLayer;
        d.threshold = config_.confidence_threshold;
        return d;
    }

    float threshold = 0.0f;
    ExitReason reason = ExitReason::None;
    bool met = gate_met(scores, calibrated_confidence, calibration,
                        &threshold, &reason);
    d.threshold = threshold;
    d.should_exit = met;
    d.reason = met ? reason : ExitReason::None;
    return d;
}

ExitEvaluation ExitPolicy::evaluate(int layer, const float* logits,
                                    std::size_t n,
                                    const CalibrationPipeline* calibration,
                                    int slot, uint64_t token) const {
    ExitEvaluation ev;
    ev.status = compute_exit_scores(logits, n, ev.scores);
    if (ev.status != Status::Ok) {
        ev.decision.layer = layer;
        ev.decision.slot = slot;
        ev.decision.token = token;
        ev.decision.should_exit = false;
        ev.decision.reason = ExitReason::NoHead;
        return ev;
    }
    ev.calibrated_confidence = scores_calibrated(ev.scores, logits, n,
                                                 calibration);
    ev.decision = evaluate_scores(layer, ev.scores, ev.calibrated_confidence,
                                  calibration, slot, token);
    return ev;
}

float ExitPolicy::scores_calibrated(const ExitScores& scores,
                                    const float* logits, std::size_t n,
                                    const CalibrationPipeline* calibration) {
    if (calibration != nullptr) {
        return calibration->calibrate_confidence(logits, n);
    }
    return scores.confidence;
}

ExitDecision ExitPolicy::decide(int layer, const float* logits, std::size_t n,
                                const CalibrationPipeline* calibration,
                                int slot, uint64_t token) const {
    return evaluate(layer, logits, n, calibration, slot, token).decision;
}

ExitDecision ExitPolicy::forced(int layer, int slot, uint64_t token,
                                ExitReason reason) const {
    ExitDecision d;
    d.should_exit = true;
    d.layer = layer;
    d.slot = slot;
    d.token = token;
    d.reason = reason;
    return d;
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
