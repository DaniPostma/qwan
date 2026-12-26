#pragma once

#include "codec.hpp"
#include "online_types.hpp"

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::online {

enum class DriftKind : uint32_t {
    None = 0,
    LossShift = 1,
    FeatureShift = 2,
    LossAndFeature = 3,
};

struct DriftSignal {
    bool drifted = false;
    DriftKind kind = DriftKind::None;
    double score = 0.0;
    double loss_reference = 0.0;
    double loss_recent = 0.0;
    double loss_z = 0.0;
    double feature_score = 0.0;
    double feature_l2 = 0.0;
    uint64_t step = 0;
    std::string reason;
};

struct ConflictSignal {
    bool conflict = false;
    uint32_t task_id = 0;
    uint32_t other_task = 0;
    double cosine = 0.0;
    double loss_ratio = 0.0;
    double grad_norm = 0.0;
    uint64_t step = 0;
    std::string reason;
};

struct DriftHooks {
    std::function<void(const DriftSignal&)> on_drift;
    std::function<void(const ConflictSignal&)> on_conflict;
};

bool validate_drift_config(const DriftConfig& cfg, std::string* error = nullptr);

// Online drift monitor. Two complementary signals:
//   * LossShift     - sliding-window split test (relative change + Welch z).
//   * FeatureShift  - standardized distance of new inputs from a frozen
//                     baseline built from the first `window` observations
//                     (max z-score and normalized L2 distance).
// Detection starts a cooldown and resets both baselines so the next segment is
// re-baselined instead of emitting repeated alarms.
class DriftMonitor {
public:
    explicit DriftMonitor(DriftConfig config = DriftConfig{});

    const DriftConfig& config() const { return cfg_; }
    void set_config(const DriftConfig& cfg) { cfg_ = cfg; }
    void reset();
    void reset_baseline();

    DriftSignal evaluate(const std::vector<float>& input, double loss, uint64_t step);
    DriftSignal loss_only(double loss, uint64_t step);
    DriftSignal feature_only(const std::vector<float>& input, uint64_t step);

    bool in_cooldown(uint64_t step) const { return step < cooldown_until_; }
    uint64_t observations() const { return observations_; }
    uint64_t loss_observations() const { return loss_observations_; }
    uint64_t feature_observations() const { return feature_observations_; }
    const std::vector<double>& loss_window() const { return loss_window_; }
    bool feature_baseline_ready() const { return feature_ready_; }
    std::size_t feature_dim() const { return feature_dim_; }

    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

private:
    DriftConfig cfg_;
    std::vector<double> loss_window_;
    bool feature_ready_ = false;
    std::size_t feature_dim_ = 0;
    std::vector<double> feature_mean_;
    std::vector<double> feature_m2_;
    uint64_t feature_count_ = 0;
    uint64_t observations_ = 0;
    uint64_t loss_observations_ = 0;
    uint64_t feature_observations_ = 0;
    uint64_t cooldown_until_ = 0;

    void observe_features(const std::vector<float>& input);
    double loss_drift_score(uint64_t step, double* ref_out, double* recent_out,
                            double* z_out, double* rel_out) const;
    bool feature_shift_score(const std::vector<float>& input, double* max_z_out,
                             double* l2_out) const;
    void start_cooldown(uint64_t step);
};

struct ConflictTaskState {
    std::vector<float> direction;
    double loss_ema = 0.0;
    uint64_t observations = 0;
    uint64_t last_step = 0;
};

// Gradient/conflict detector across tasks. Stores a normalized gradient
// direction and EMA loss per task; a new gradient conflicting with another
// task (cosine below threshold) or a loss spike relative to the task's own EMA
// raises a ConflictSignal.
class ConflictDetector {
public:
    explicit ConflictDetector(DriftConfig config = DriftConfig{});

    const DriftConfig& config() const { return cfg_; }
    void set_config(const DriftConfig& cfg) { cfg_ = cfg; }
    void reset();

    ConflictSignal observe(uint32_t task_id, const std::vector<float>& grad,
                           double loss, uint64_t step);
    ConflictSignal observe_params(uint32_t task_id,
                                  const std::vector<Parameter>& params, double loss,
                                  uint64_t step);

    const std::map<uint32_t, ConflictTaskState>& tasks() const { return tasks_; }
    std::size_t task_count() const { return tasks_.size(); }

    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

private:
    DriftConfig cfg_;
    std::map<uint32_t, ConflictTaskState> tasks_;
    uint64_t observations_ = 0;
};

}  // namespace qwan::train::online
