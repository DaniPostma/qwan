#pragma once

// Training and calibration hooks for exit heads.
//
// * ExitHeadTrainer: deterministic SGD-with-momentum trainer for Linear/MLP
//   ConfidenceHead instances, supporting MSE (target logits), BCE (scalar
//   confidence target) and multi-class cross-entropy (target label).
// * ExitTrainingHooks / ExitTrainingRecorder: runtime hook points for feeding
//   layer hidden states and exit decisions into training or replay buffers.
// * CalibrationCollector: accumulates labeled logits / confidences and fits
//   temperature, Platt and conformal calibrators (or a full pipeline).

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <utility>
#include <vector>

#include "calibration.hpp"
#include "confidence_head.hpp"
#include "exit_policy.hpp"
#include "types.hpp"

namespace qwan {
namespace runtime {
namespace earlyexit {

enum class LossType : int {
    Auto = 0,
    MSE = 1,           // target_logits
    BCE = 2,           // scalar output vs target_confidence/label
    CrossEntropy = 3,  // multi-class target_label
};

struct TrainConfig {
    float learning_rate = 0.01f;
    float weight_decay = 1e-4f;
    float momentum = 0.9f;
    float grad_clip = 5.0f;  // global L2 norm clip; <=0 disables
    int epochs = 1;
    int batch_size = 32;
    LossType loss = LossType::Auto;

    Status validate() const;
};

struct ExitSample {
    int layer = -1;
    std::vector<float> input;
    std::vector<float> target_logits;
    int target_label = -1;
    float target_confidence = -1.0f;  // BCE target in [0,1]
    float weight = 1.0f;
};

struct TrainStats {
    int epochs_run = 0;
    uint64_t samples_used = 0;
    float initial_loss = 0.0f;
    float final_loss = 0.0f;
    bool converged = false;
};

class ExitHeadTrainer {
public:
    ExitHeadTrainer() = default;
    explicit ExitHeadTrainer(const TrainConfig& cfg) : config_(cfg) {}

    void set_config(const TrainConfig& cfg) { config_ = cfg; }
    const TrainConfig& config() const { return config_; }

    Status add_sample(const ExitSample& sample);
    Status add_logit_sample(int layer, const std::vector<float>& input,
                            const std::vector<float>& target_logits,
                            float weight = 1.0f);
    Status add_label_sample(int layer, const std::vector<float>& input,
                            int target_label, float weight = 1.0f);
    Status add_confidence_sample(int layer, const std::vector<float>& input,
                                 float target_confidence, float weight = 1.0f);

    const std::vector<ExitSample>& samples() const { return samples_; }
    std::size_t sample_count() const { return samples_.size(); }
    std::size_t sample_count_for_layer(int layer) const;
    void clear() { samples_.clear(); }

    // Trains `head` using samples matching `layer` (and config input/output
    // dimensions). Head weights are updated in place. Returns InvalidArgument
    // if config is invalid, no matching samples, or sample shapes mismatch.
    Status train(ConfidenceHead& head, int layer, TrainStats* stats = nullptr);

private:
    TrainConfig config_;
    std::vector<ExitSample> samples_;
};

// Runtime hook points. All callbacks are optional.
struct ExitTrainingHooks {
    // Called after a layer hidden state and optional exit-head logits exist.
    std::function<void(int layer, const float* hidden, std::size_t hidden_dim,
                       const float* logits, std::size_t logits_dim,
                       uint64_t token)>
        on_layer_output;
    // Called for every exit decision (including non-exits).
    std::function<void(const ExitDecision&)> on_exit_decision;
    // Called when a sample is finalized.
    std::function<void(const ExitSample&)> on_sample;
};

// Collects samples for training/calibration, forwarding to hooks when set.
class ExitTrainingRecorder {
public:
    ExitTrainingRecorder() = default;
    explicit ExitTrainingRecorder(ExitTrainingHooks hooks)
        : hooks_(std::move(hooks)) {}

    const ExitTrainingHooks& hooks() const { return hooks_; }
    ExitTrainingHooks& hooks() { return hooks_; }
    void set_hooks(ExitTrainingHooks hooks) { hooks_ = std::move(hooks); }

    void observe_layer_output(int layer, const float* hidden,
                              std::size_t hidden_dim, const float* logits,
                              std::size_t logits_dim, uint64_t token = 0) const;
    void observe_decision(const ExitDecision& decision) const;

    // Adds a sample and invokes hooks.on_sample. Returns the sample index.
    std::size_t record_sample(ExitSample sample);

    const std::vector<ExitSample>& samples() const { return samples_; }
    void clear() { samples_.clear(); }

private:
    ExitTrainingHooks hooks_;
    std::vector<ExitSample> samples_;
};

// Optional callbacks fired as calibration data is observed.
struct CalibrationHooks {
    std::function<void(const float*, std::size_t, int)> on_logits;
    std::function<void(float confidence, int accepted)> on_confidence;
};

// Accumulates labeled logits and/or confidence/acceptance observations.
class CalibrationCollector {
public:
    CalibrationCollector() = default;
    explicit CalibrationCollector(CalibrationHooks hooks)
        : hooks_(std::move(hooks)) {}

    void set_hooks(CalibrationHooks hooks) { hooks_ = std::move(hooks); }
    const CalibrationHooks& hooks() const { return hooks_; }

    // Adds one logit row with its class label. `logits_dim` must be > 0.
    Status add_logits(const float* logits, std::size_t logits_dim, int label);

    // Convenience using a max-probability confidence and binary acceptance.
    void add_confidence(float confidence, int accepted);

    std::size_t logit_sample_count() const { return labels_.size(); }
    std::size_t confidence_sample_count() const { return confidences_.size(); }
    std::size_t logits_dim() const { return logits_dim_; }
    const std::vector<float>& flat_logits() const { return logits_; }
    const std::vector<int>& labels() const { return labels_; }
    const std::vector<float>& confidences() const { return confidences_; }
    const std::vector<int>& accepted() const { return accepted_; }

    void clear();

    Status fit_temperature(TemperatureCalibrator& cal,
                           float l2 = 1e-5f) const;
    Status fit_platt(PlattCalibrator& cal, float l2 = 1e-4f) const;
    Status fit_conformal(ConformalCalibrator& cal, float alpha) const;
    Status fit_conformal_scores(ConformalCalibrator& cal, float alpha) const;

    // Fits the stages enabled by `pipeline.config()`. Requires logits/labels
    // for temperature and (if enabled) Platt/conformal; if logits are absent
    // but confidences are present, only Platt/conformal are fitted when enabled.
    Status fit_pipeline(CalibrationPipeline& pipeline, float alpha) const;

private:
    CalibrationHooks hooks_;
    std::vector<float> logits_;
    std::vector<int> labels_;
    std::vector<float> confidences_;
    std::vector<int> accepted_;
    std::size_t logits_dim_ = 0;
};

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
