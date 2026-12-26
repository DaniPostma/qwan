#pragma once

// Exit-head calibration primitives and a composable pipeline.
//
// * TemperatureCalibrator: single scalar temperature fitted by deterministic
//   grid + golden-section search on negative log-likelihood (NLL).
// * PlattCalibrator: logistic map sigmoid(a * score + b) fitted by damped
//   Newton iteration with L2 regularization on binary acceptance labels.
// * ConformalCalibrator: split-conformal threshold over nonconformity scores
//   (default score = 1 - confidence). Provides finite-sample p-values and a
//   calibrated acceptance threshold at miscoverage alpha.
//
// All routines are deterministic and use C++17 standard library only.

#include <cstddef>
#include <cstdint>
#include <vector>

#include "types.hpp"

namespace qwan {
namespace runtime {
namespace earlyexit {

// Max softmax probability for logits scaled by `temperature`.
float max_softmax_probability(const float* logits, std::size_t n,
                              float temperature = 1.0f);

class TemperatureCalibrator {
public:
    TemperatureCalibrator() = default;

    // logits: row-major [num_samples, num_classes]. labels: [num_samples].
    // Finds temperature T > 0 minimizing mean NLL of softmax(logits / T) plus
    // l2 * log(T)^2. Returns InvalidArgument on malformed input.
    Status fit(const float* logits, const std::vector<int>& labels,
               std::size_t num_classes, float l2 = 1e-5f);

    Status fit_samples(const std::vector<std::vector<float>>& logits,
                       const std::vector<int>& labels, float l2 = 1e-5f);

    // Divides each logit by the fitted temperature. `out` may alias `in`.
    void scale_logits(const float* in, float* out, std::size_t n) const;

    // Calibrated max-class probability under softmax(logits / T).
    float confidence(const float* logits, std::size_t n) const;

    // Mean NLL of the supplied samples at the current temperature.
    float nll(const float* logits, const std::vector<int>& labels,
              std::size_t num_classes) const;

    float temperature() const { return temperature_; }
    bool ready() const { return fitted_; }
    void reset() {
        temperature_ = 1.0f;
        fitted_ = false;
    }

private:
    float temperature_ = 1.0f;
    bool fitted_ = false;
};

class PlattCalibrator {
public:
    PlattCalibrator() = default;

    // Fits sigmoid(a * score + b) to binary labels in {0,1}.
    Status fit(const std::vector<float>& scores,
               const std::vector<int>& labels, float l2 = 1e-4f,
               int max_iters = 60);

    float apply(float score) const;
    void apply(const float* in, float* out, std::size_t n) const;

    float a() const { return a_; }
    float b() const { return b_; }
    bool ready() const { return fitted_; }
    float log_loss(const std::vector<float>& scores,
                   const std::vector<int>& labels) const;
    void reset() {
        a_ = 1.0f;
        b_ = 0.0f;
        fitted_ = false;
    }

private:
    float a_ = 1.0f;
    float b_ = 0.0f;
    bool fitted_ = false;
};

class ConformalCalibrator {
public:
    ConformalCalibrator() = default;

    // Nonconformity scores: higher = less confident. alpha in (0, 1).
    Status fit(const std::vector<float>& nonconformity_scores, float alpha);

    // Convenience: fits on scores = 1 - confidence.
    Status fit_confidences(const std::vector<float>& confidences, float alpha);

    // True when the conformal threshold is available.
    bool ready() const { return ready_; }
    float alpha() const { return alpha_; }
    float threshold() const { return threshold_; }
    std::size_t sample_count() const { return scores_.size(); }

    // Empirical conformal p-value for a nonconformity score.
    float p_value(float score) const;

    // Accept iff nonconformity <= fitted threshold. Before fit returns true so
    // a pipeline without calibration data does not silently block exits; callers
    // that require calibrated acceptance should gate on ready().
    bool accept_score(float score) const;
    bool accept_confidence(float confidence) const;

    void reset() {
        scores_.clear();
        threshold_ = 0.0f;
        alpha_ = 0.1f;
        ready_ = false;
    }

private:
    std::vector<float> scores_;  // sorted ascending
    float threshold_ = 0.0f;
    float alpha_ = 0.1f;
    bool ready_ = false;
};

struct CalibrationConfig {
    bool use_temperature = true;
    bool use_platt = false;
    bool use_conformal = false;
    float conformal_alpha = 0.1f;
    float temperature_l2 = 1e-5f;
    float platt_l2 = 1e-4f;
};

// Composable calibrated confidence + conformal acceptance.
class CalibrationPipeline {
public:
    CalibrationPipeline() = default;
    explicit CalibrationPipeline(const CalibrationConfig& cfg) : config_(cfg) {}

    const CalibrationConfig& config() const { return config_; }
    void set_config(const CalibrationConfig& cfg) { config_ = cfg; }

    Status fit_temperature(const float* logits, const std::vector<int>& labels,
                           std::size_t num_classes);
    Status fit_platt(const std::vector<float>& scores,
                     const std::vector<int>& labels);
    Status fit_conformal(const std::vector<float>& confidences, float alpha);
    Status fit_conformal_scores(const std::vector<float>& scores, float alpha);

    // Fits temperature, then (if enabled) Platt and conformal on calibrated
    // max-probabilities over the same labeled logits.
    Status fit_all(const float* logits, const std::vector<int>& labels,
                   std::size_t num_classes, float conformal_alpha);

    // Raw max-prob with temperature applied (no Platt).
    float temperature_confidence(const float* logits, std::size_t n) const;

    // Temperature -> Platt confidence. Applies each stage only when its
    // corresponding config flag is enabled and that stage is fitted.
    float calibrate_confidence(const float* logits, std::size_t n) const;

    // Conformal gate: true if not enabled/unfitted, else accept_confidence.
    bool conformal_accept(float confidence) const;
    float conformal_threshold() const { return conformal_.threshold(); }

    const TemperatureCalibrator& temperature_calibrator() const {
        return temperature_;
    }
    const PlattCalibrator& platt_calibrator() const { return platt_; }
    const ConformalCalibrator& conformal_calibrator() const { return conformal_; }
    TemperatureCalibrator& temperature_calibrator() { return temperature_; }
    PlattCalibrator& platt_calibrator() { return platt_; }
    ConformalCalibrator& conformal_calibrator() { return conformal_; }

    void reset();

private:
    CalibrationConfig config_;
    TemperatureCalibrator temperature_;
    PlattCalibrator platt_;
    ConformalCalibrator conformal_;
};

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
