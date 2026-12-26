#pragma once

// Exit policy: combines per-layer head logits with threshold, entropy, margin,
// combined gating, or conformal acceptance. Layer bounds enforce minimum and
// maximum exit depths. Calibration is optional; when absent the raw softmax
// confidence is used.

#include <cstddef>
#include <cstdint>
#include <vector>

#include "calibration.hpp"
#include "types.hpp"

namespace qwan {
namespace runtime {
namespace earlyexit {

enum class ExitMethod : int {
    Threshold = 0,  // calibrated confidence >= confidence_threshold
    Entropy = 1,     // predictive entropy <= entropy_max
    Margin = 2,      // top1-top2 probability margin >= margin_min
    Combined = 3,    // threshold AND entropy AND margin gates
    Conformal = 4,   // conformal acceptance if fitted, else threshold
};

enum class ExitReason : int {
    None = 0,
    Confidence = 1,
    Entropy = 2,
    Margin = 3,
    Combined = 4,
    Conformal = 5,
    MinLayer = 6,   // blocked because layer < min_exit_layer
    MaxLayer = 7,   // forced because layer >= max_exit_layer
    Forced = 8,     // caller-requested forced exit
    NoHead = 9,     // no confidence signal available
};

inline const char* exit_reason_string(ExitReason r) {
    switch (r) {
        case ExitReason::None: return "none";
        case ExitReason::Confidence: return "confidence";
        case ExitReason::Entropy: return "entropy";
        case ExitReason::Margin: return "margin";
        case ExitReason::Combined: return "combined";
        case ExitReason::Conformal: return "conformal";
        case ExitReason::MinLayer: return "min_layer";
        case ExitReason::MaxLayer: return "max_layer";
        case ExitReason::Forced: return "forced";
        case ExitReason::NoHead: return "no_head";
    }
    return "unknown";
}

struct ExitScores {
    float confidence = 0.0f;  // max softmax probability
    float entropy = 0.0f;     // natural-log predictive entropy
    float margin = 0.0f;      // top1 - top2 probability
    float top1_logit = 0.0f;
    float top2_logit = 0.0f;
    std::size_t classes = 0;
};

struct ExitDecision {
    bool should_exit = false;
    int layer = -1;
    int slot = -1;
    uint64_t token = 0;
    ExitReason reason = ExitReason::None;
    float confidence = 0.0f;            // raw max prob
    float calibrated_confidence = 0.0f; // after pipeline
    float entropy = 0.0f;
    float margin = 0.0f;
    float threshold = 0.0f;             // effective gate value used
};

struct ExitPolicyConfig {
    ExitMethod method = ExitMethod::Combined;
    float confidence_threshold = 0.80f;
    float entropy_max = 0.60f;
    bool normalize_entropy = false;  // divide by log(n) when n > 1
    float margin_min = 0.20f;
    bool check_entropy = true;   // Combined gate toggle
    bool check_margin = true;    // Combined gate toggle
    int min_exit_layer = 0;
    int max_exit_layer = -1;  // -1 = unbounded; otherwise forced exit at layer
    bool force_exit_at_max = true;

    Status validate() const;
};

// Computes softmax confidence, entropy, margin, and top logits from one row of
// logits. `logits` must contain at least `n` finite-ish values; NaN produces
// InvalidArgument. n == 1 yields confidence=1, entropy=0, margin=1.
Status compute_exit_scores(const float* logits, std::size_t n, ExitScores& out);

// Writes stable softmax probabilities into `out` (length n).
Status compute_softmax_probabilities(const float* logits, std::size_t n,
                                     float* out);

struct ExitEvaluation {
    Status status = Status::Ok;
    ExitScores scores;
    float calibrated_confidence = 0.0f;
    ExitDecision decision;
};

class ExitPolicy {
public:
    ExitPolicy() = default;
    explicit ExitPolicy(const ExitPolicyConfig& cfg) : config_(cfg) {}

    Status set_config(const ExitPolicyConfig& cfg);
    const ExitPolicyConfig& config() const { return config_; }

    // Evaluate one slot's logits at `layer`. The calibration pipeline may be
    // null (raw confidence only). Returns an evaluation with status field so
    // callers can distinguish malformed inputs from a non-exit decision.
    ExitEvaluation evaluate(int layer, const float* logits, std::size_t n,
                            const CalibrationPipeline* calibration = nullptr,
                            int slot = -1, uint64_t token = 0) const;

    // Convenience wrapper: on error returns a non-exit decision with
    // reason NoHead and layer/slot populated.
    ExitDecision decide(int layer, const float* logits, std::size_t n,
                        const CalibrationPipeline* calibration = nullptr,
                        int slot = -1, uint64_t token = 0) const;

    // Applies policy gates to precomputed scores and calibrated confidence.
    ExitDecision evaluate_scores(int layer, const ExitScores& scores,
                                 float calibrated_confidence,
                                 const CalibrationPipeline* calibration = nullptr,
                                 int slot = -1, uint64_t token = 0) const;

    // Forced exit decision (e.g. budget clamp or max depth).
    ExitDecision forced(int layer, int slot = -1, uint64_t token = 0,
                        ExitReason reason = ExitReason::Forced) const;

    // Returns true if the gate condition for the configured method is met,
    // ignoring layer min/max bounds. Sets `reason` to the matching gate.
    bool gate_met(const ExitScores& scores, float calibrated_confidence,
                  const CalibrationPipeline* calibration,
                  float* effective_threshold = nullptr,
                  ExitReason* reason = nullptr) const;

private:
    float effective_entropy(const ExitScores& scores) const;
    static float scores_calibrated(const ExitScores& scores,
                                   const float* logits, std::size_t n,
                                   const CalibrationPipeline* calibration);
    ExitPolicyConfig config_;
};

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
