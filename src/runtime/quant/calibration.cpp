#include "calibration.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan {
namespace quant {
namespace {

inline uint64_t mix64(uint64_t z) {
    z += 0x9E3779B97F4A7C15ull;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
}

inline float quantile_sorted(const std::vector<float>& sorted, float q) {
    if (sorted.empty()) return 0.0f;
    if (q <= 0.0f) return sorted.front();
    if (q >= 1.0f) return sorted.back();
    const double pos = static_cast<double>(q) * static_cast<double>(sorted.size());
    size_t idx = static_cast<size_t>(std::ceil(pos));
    if (idx == 0) idx = 1;
    if (idx > sorted.size()) idx = sorted.size();
    return sorted[idx - 1];
}

Status derive_symmetric_scale(const CodecSpec& spec, const CodecTraits& traits,
                              float max_abs, float& scale, int32_t& zp) {
    zp = 0;
    float s = 1.0f;
    if (max_abs > 0.0f && std::isfinite(max_abs) && traits.qmax > 0) {
        s = max_abs / static_cast<float>(traits.qmax);
    }
    Status st = round_scale_for_storage(spec, s, scale);
    if (!st.ok()) return st;
    return Status::success();
}

Status derive_asymmetric_params(const CodecSpec& spec, const CodecTraits& traits,
                                float lo, float hi, float& scale, int32_t& zp) {
    const float rmin = std::min(0.0f, lo);
    const float rmax = std::max(0.0f, hi);
    const float range = rmax - rmin;
    if (!(range > 0.0f) || !std::isfinite(range)) {
        scale = 1.0f;
        zp = 0;
        Status st = round_scale_for_storage(spec, scale, scale);
        return st;
    }
    const int32_t span = traits.qmax - traits.qmin;
    float s = range / static_cast<float>(span);
    Status st = round_scale_for_storage(spec, s, scale);
    if (!st.ok()) return st;
    float zp_f = static_cast<float>(traits.qmin) - round_half_even(rmin / scale);
    if (zp_f < static_cast<float>(traits.qmin)) zp_f = static_cast<float>(traits.qmin);
    if (zp_f > static_cast<float>(traits.qmax)) zp_f = static_cast<float>(traits.qmax);
    zp = static_cast<int32_t>(round_half_even(zp_f));
    return Status::success();
}

double quantize_mse(const CodecTraits& traits, bool symmetric, float scale,
                    int32_t zp, const float* samples, size_t count) {
    double sse = 0.0;
    for (size_t i = 0; i < count; ++i) {
        float x = samples[i];
        if (!std::isfinite(x)) x = 0.0f;
        const float qr = x / scale;
        float qf = 0.0f;
        if (!std::isfinite(qr)) {
            qf = qr < 0.0f ? static_cast<float>(traits.qmin)
                           : static_cast<float>(traits.qmax);
        } else {
            qf = round_half_even(qr);
            if (!symmetric) qf += static_cast<float>(zp);
        }
        int32_t q = 0;
        if (qf <= static_cast<float>(traits.qmin)) {
            q = traits.qmin;
        } else if (qf >= static_cast<float>(traits.qmax)) {
            q = traits.qmax;
        } else {
            q = static_cast<int32_t>(qf);
        }
        const float xhat =
            static_cast<float>(q - (symmetric ? 0 : zp)) * scale;
        const double err = static_cast<double>(x) - static_cast<double>(xhat);
        sse += err * err;
    }
    return sse;
}

}  // namespace

Status validate_calibration_config(const CalibrationConfig& config) {
    if (!std::isfinite(config.percentile) ||
        config.percentile <= 0.5f || config.percentile > 1.0f) {
        return Status::error(StatusCode::InvalidArgument,
                             "percentile must be in (0.5, 1.0]");
    }
    if (config.mse_candidates < 1 || config.mse_candidates > 4096) {
        return Status::error(StatusCode::InvalidArgument,
                             "mse_candidates must be in [1, 4096]");
    }
    if (config.max_samples_per_group > 1048576) {
        return Status::error(StatusCode::InvalidArgument,
                             "max_samples_per_group exceeds 1M");
    }
    return Status::success();
}

Status calibrate_group(const CodecSpec& spec, const GroupCalibrationStats& stats,
                       CalibrationConfig config, float& out_scale,
                       int32_t& out_zero_point) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    s = validate_calibration_config(config);
    if (!s.ok()) return s;
    const CodecTraits traits = codec_traits(spec);
    const bool symmetric = spec.symmetric || spec.codec == CodecId::BlockFp;
    float minv = stats.any ? stats.min : 0.0f;
    float maxv = stats.any ? stats.max : 0.0f;
    if (!std::isfinite(minv)) minv = 0.0f;
    if (!std::isfinite(maxv)) maxv = 0.0f;
    if (!stats.any) {
        minv = 0.0f;
        maxv = 0.0f;
    }
    const float* samples = stats.samples;
    const size_t sample_count = (stats.samples != nullptr) ? stats.sample_count : 0;

    if (config.method == CalibrationMethod::MinMax || sample_count == 0) {
        if (symmetric) {
            const float max_abs = std::max(std::fabs(minv), std::fabs(maxv));
            return derive_symmetric_scale(spec, traits, max_abs, out_scale,
                                          out_zero_point);
        }
        return derive_asymmetric_params(spec, traits, minv, maxv, out_scale,
                                        out_zero_point);
    }

    if (config.method == CalibrationMethod::Percentile) {
        std::vector<float> sorted(sample_count);
        for (size_t i = 0; i < sample_count; ++i) {
            float v = samples[i];
            if (!std::isfinite(v)) v = 0.0f;
            sorted[i] = v;
        }
        if (symmetric) {
            for (float& v : sorted) v = std::fabs(v);
            std::sort(sorted.begin(), sorted.end());
            const float max_abs = quantile_sorted(sorted, config.percentile);
            return derive_symmetric_scale(spec, traits, max_abs, out_scale,
                                          out_zero_point);
        }
        std::sort(sorted.begin(), sorted.end());
        const float lo_q = 0.5f * (1.0f - config.percentile);
        const float hi_q = 0.5f * (1.0f + config.percentile);
        const float lo = std::min(0.0f, quantile_sorted(sorted, lo_q));
        const float hi = std::max(0.0f, quantile_sorted(sorted, hi_q));
        return derive_asymmetric_params(spec, traits, lo, hi, out_scale,
                                        out_zero_point);
    }

    // MSE grid search.
    if (symmetric) {
        const float base_max = std::max(std::fabs(minv), std::fabs(maxv));
        if (!(base_max > 0.0f) || !std::isfinite(base_max)) {
            return derive_symmetric_scale(spec, traits, 0.0f, out_scale,
                                          out_zero_point);
        }
        const int candidates = std::max(1, config.mse_candidates);
        double best_score = std::numeric_limits<double>::infinity();
        float best_scale = 1.0f;
        int32_t best_zp = 0;
        bool found = false;
        for (int j = 0; j < candidates; ++j) {
            const float alpha = (candidates == 1)
                                    ? 1.0f
                                    : (1.0f - 0.75f * static_cast<float>(j) /
                                                  static_cast<float>(candidates - 1));
            const float cand_max = base_max * alpha;
            float scale = 1.0f;
            int32_t zp = 0;
            Status st = derive_symmetric_scale(spec, traits, cand_max, scale, zp);
            if (!st.ok()) continue;
            const double score =
                quantize_mse(traits, true, scale, 0, samples, sample_count);
            if (!found || score < best_score) {
                found = true;
                best_score = score;
                best_scale = scale;
                best_zp = zp;
            }
        }
        if (!found) {
            return derive_symmetric_scale(spec, traits, base_max, out_scale,
                                          out_zero_point);
        }
        out_scale = best_scale;
        out_zero_point = best_zp;
        return Status::success();
    }

    const float base_lo = std::min(0.0f, minv);
    const float base_hi = std::max(0.0f, maxv);
    if (base_lo == 0.0f && base_hi == 0.0f) {
        return derive_asymmetric_params(spec, traits, 0.0f, 0.0f, out_scale,
                                        out_zero_point);
    }
    int side = static_cast<int>(std::ceil(std::sqrt(
        static_cast<double>(std::max(1, config.mse_candidates)))));
    side = std::max(2, std::min(side, 16));
    const bool has_lo = base_lo < 0.0f;
    const bool has_hi = base_hi > 0.0f;
    const int lo_steps = has_lo ? side : 1;
    const int hi_steps = has_hi ? side : 1;
    double best_score = std::numeric_limits<double>::infinity();
    float best_scale = 1.0f;
    int32_t best_zp = 0;
    bool found = false;
    for (int i = 0; i < lo_steps; ++i) {
        const float fa = (lo_steps == 1)
                             ? 1.0f
                             : (1.0f - 0.75f * static_cast<float>(i) /
                                           static_cast<float>(lo_steps - 1));
        const float lo = base_lo * fa;
        for (int j = 0; j < hi_steps; ++j) {
            const float fb = (hi_steps == 1)
                                 ? 1.0f
                                 : (1.0f - 0.75f * static_cast<float>(j) /
                                               static_cast<float>(hi_steps - 1));
            const float hi = base_hi * fb;
            float scale = 1.0f;
            int32_t zp = 0;
            Status st = derive_asymmetric_params(spec, traits, lo, hi, scale, zp);
            if (!st.ok()) continue;
            const double score =
                quantize_mse(traits, false, scale, zp, samples, sample_count);
            if (!found || score < best_score) {
                found = true;
                best_score = score;
                best_scale = scale;
                best_zp = zp;
            }
        }
    }
    if (!found) {
        return derive_asymmetric_params(spec, traits, base_lo, base_hi,
                                        out_scale, out_zero_point);
    }
    out_scale = best_scale;
    out_zero_point = best_zp;
    return Status::success();
}

Status CalibrationObserver::reset(const CodecSpec& spec, int64_t rows,
                                  int64_t cols, CalibrationConfig config) {
    Status s = validate_calibration_config(config);
    if (!s.ok()) return s;
    TensorLayout layout;
    s = compute_tensor_layout(spec, rows, cols, layout);
    if (!s.ok()) return s;
    spec_ = spec;
    rows_ = rows;
    cols_ = cols;
    config_ = config;
    layout_ = layout;
    groups_.assign(static_cast<size_t>(layout.group_count), GroupStats{});
    initialized_ = true;
    return Status::success();
}

Status CalibrationObserver::observe(const float* data, int64_t rows, int64_t cols) {
    if (!initialized_) {
        return Status::error(StatusCode::InvalidArgument,
                             "calibration observer is not initialized");
    }
    if (rows != rows_ || cols != cols_) {
        return Status::error(StatusCode::ShapeMismatch,
                             "observe shape does not match observer shape");
    }
    if (rows <= 0 || cols <= 0) return Status::success();
    if (data == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null calibration data");
    }
    const int64_t gpr = layout_.groups_per_row;
    const size_t cap = config_.max_samples_per_group;
    for (int64_t r = 0; r < rows; ++r) {
        const float* rowp = data + r * cols;
        for (int64_t gslot = 0; gslot < gpr; ++gslot) {
            int64_t gidx = 0;
            int64_t cb = 0;
            int64_t ce = cols;
            if (spec_.granularity == Granularity::PerTensor) {
                gidx = 0;
                cb = 0;
                ce = cols;
            } else if (spec_.granularity == Granularity::PerChannel) {
                gidx = r;
                cb = 0;
                ce = cols;
            } else {
                gidx = r * gpr + gslot;
                cb = gslot * static_cast<int64_t>(spec_.group_size);
                ce = std::min<int64_t>(
                    cb + static_cast<int64_t>(spec_.group_size), cols);
            }
            GroupStats& gs = groups_[static_cast<size_t>(gidx)];
            for (int64_t c = cb; c < ce; ++c) {
                float v = rowp[c];
                if (!std::isfinite(v)) v = 0.0f;
                if (!gs.any) {
                    gs.min = v;
                    gs.max = v;
                    gs.any = true;
                } else {
                    if (v < gs.min) gs.min = v;
                    if (v > gs.max) gs.max = v;
                }
                if (cap > 0) {
                    if (gs.samples.size() < cap) {
                        gs.samples.push_back(v);
                    } else if (gs.seen > 0) {
                        const uint64_t z = mix64(gs.seen ^
                                                 (static_cast<uint64_t>(gidx) + 1ull) *
                                                     0xD1B54A32D192ED03ull);
                        const uint64_t slot = z % gs.seen;
                        if (slot < cap) gs.samples[static_cast<size_t>(slot)] = v;
                    }
                }
                gs.seen += 1;
            }
        }
    }
    return Status::success();
}

Status CalibrationObserver::finalize(QuantizationParams& out) const {
    if (!initialized_) {
        return Status::error(StatusCode::InvalidArgument,
                             "calibration observer is not initialized");
    }
    out = QuantizationParams{};
    const int64_t groups = layout_.group_count;
    out.scales.resize(static_cast<size_t>(groups), 1.0f);
    if (!spec_.symmetric) {
        out.zero_points.resize(static_cast<size_t>(groups), 0);
    }
    for (int64_t g = 0; g < groups; ++g) {
        const GroupStats& gs = groups_[static_cast<size_t>(g)];
        GroupCalibrationStats stats;
        stats.min = gs.min;
        stats.max = gs.max;
        stats.any = gs.any;
        stats.samples = gs.samples.empty() ? nullptr : gs.samples.data();
        stats.sample_count = gs.samples.size();
        float scale = 1.0f;
        int32_t zp = 0;
        Status s = calibrate_group(spec_, stats, config_, scale, zp);
        if (!s.ok()) return s;
        out.scales[static_cast<size_t>(g)] = scale;
        if (!spec_.symmetric) out.zero_points[static_cast<size_t>(g)] = zp;
    }
    return validate_quant_params(spec_, groups, out);
}

uint64_t CalibrationObserver::group_observations(int64_t group_index) const {
    if (!initialized_ || group_index < 0 || group_index >= layout_.group_count) {
        return 0;
    }
    return groups_[static_cast<size_t>(group_index)].seen;
}

Status calibrate_tensor(const float* src, int64_t rows, int64_t cols,
                        const CodecSpec& spec, CalibrationConfig config,
                        QuantizationParams& out) {
    CalibrationObserver observer;
    Status s = observer.reset(spec, rows, cols, config);
    if (!s.ok()) return s;
    s = observer.observe(src, rows, cols);
    if (!s.ok()) return s;
    return observer.finalize(out);
}

}  // namespace quant
}  // namespace qwan
