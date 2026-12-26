// QWAN runtime quantization: calibration observers and range estimation.
//
// Three deterministic calibration methods are supported per codec group:
//   MinMax     - exact per-group min/max over every observed element.
//   Percentile - clip symmetric |x| (or asymmetric low/high tails) at the
//                configured percentile before deriving scale/zero point.
//   MSE        - grid-search clipping bounds to minimise quantization MSE over
//                a bounded, deterministic per-group reservoir of samples.
// Calibration is side-effect free with respect to quantized payloads: it only
// produces QuantizationParams for quantize_tensor_with_params().
#pragma once

#include "codec.hpp"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace qwan {
namespace quant {

enum class CalibrationMethod : uint8_t {
    MinMax = 0,
    Percentile = 1,
    MSE = 2,
};

inline const char* calibration_method_name(CalibrationMethod m) {
    switch (m) {
        case CalibrationMethod::MinMax: return "minmax";
        case CalibrationMethod::Percentile: return "percentile";
        case CalibrationMethod::MSE: return "mse";
    }
    return "unknown";
}

struct CalibrationConfig {
    CalibrationMethod method = CalibrationMethod::MinMax;
    float percentile = 0.999f;          // (0.5, 1.0]
    int mse_candidates = 32;            // grid size budget for MSE search
    size_t max_samples_per_group = 1024;  // reservoir cap; 0 disables samples
};

// Validates config and spec.
Status validate_calibration_config(const CalibrationConfig& config);

// Streaming observer fixed to one codec spec and tensor shape.
class CalibrationObserver {
public:
    CalibrationObserver() = default;

    // Resets/initialises the observer. `rows`/`cols` are the full logical
    // tensor shape that every observe() call must match.
    Status reset(const CodecSpec& spec, int64_t rows, int64_t cols,
                 CalibrationConfig config = CalibrationConfig{});

    // Accumulates one f32 row-major [rows, cols] sample (e.g. one calibration
    // activation batch / weight snapshot). Non-finite values count as 0.
    Status observe(const float* data, int64_t rows, int64_t cols);

    // Produces scale/zero-point params per group. May be called repeatedly;
    // observation may continue afterwards.
    Status finalize(QuantizationParams& out) const;

    bool initialized() const { return initialized_; }
    const CodecSpec& spec() const { return spec_; }
    int64_t rows() const { return rows_; }
    int64_t cols() const { return cols_; }
    const CalibrationConfig& config() const { return config_; }
    int64_t group_count() const { return layout_.group_count; }
    uint64_t group_observations(int64_t group_index) const;

private:
    struct GroupStats {
        float min = 0.0f;
        float max = 0.0f;
        bool any = false;
        uint64_t seen = 0;
        std::vector<float> samples;
    };

    CodecSpec spec_{};
    int64_t rows_ = 0;
    int64_t cols_ = 0;
    CalibrationConfig config_{};
    TensorLayout layout_{};
    std::vector<GroupStats> groups_;
    bool initialized_ = false;
};

// One-shot helper: observe a single tensor then finalize params.
Status calibrate_tensor(const float* src, int64_t rows, int64_t cols,
                        const CodecSpec& spec, CalibrationConfig config,
                        QuantizationParams& out);

// Computes params from explicit group statistics (exposed for plan/compiler
// calibration reuse without allocating an observer).
struct GroupCalibrationStats {
    float min = 0.0f;
    float max = 0.0f;
    bool any = false;
    const float* samples = nullptr;
    size_t sample_count = 0;
};

Status calibrate_group(const CodecSpec& spec, const GroupCalibrationStats& stats,
                       CalibrationConfig config, float& out_scale,
                       int32_t& out_zero_point);

}  // namespace quant
}  // namespace qwan
