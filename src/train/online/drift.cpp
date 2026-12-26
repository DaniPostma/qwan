#include "drift.hpp"

#include <algorithm>
#include <cmath>
#include <set>

namespace qwan::train::online {

namespace {

constexpr uint32_t kDriftSerializeVersion = 1;
constexpr uint32_t kConflictSerializeVersion = 1;

bool fail(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
    return false;
}

double clamp_feature(double v, double limit) {
    if (!std::isfinite(v)) {
        return 0.0;
    }
    if (v > limit) {
        return limit;
    }
    if (v < -limit) {
        return -limit;
    }
    return v;
}

}  // namespace

bool validate_drift_config(const DriftConfig& cfg, std::string* error) {
    if (cfg.min_samples < 2) {
        return fail(error, "drift: min_samples must be >= 2");
    }
    if (cfg.window < cfg.min_samples) {
        return fail(error, "drift: window must be >= min_samples");
    }
    if (!std::isfinite(cfg.loss_rel_threshold) || cfg.loss_rel_threshold <= 0.0) {
        return fail(error, "drift: loss_rel_threshold must be finite and > 0");
    }
    if (!std::isfinite(cfg.loss_z_threshold) || cfg.loss_z_threshold <= 0.0) {
        return fail(error, "drift: loss_z_threshold must be finite and > 0");
    }
    if (!std::isfinite(cfg.feature_threshold) || cfg.feature_threshold <= 0.0) {
        return fail(error, "drift: feature_threshold must be finite and > 0");
    }
    if (!std::isfinite(cfg.feature_l2_threshold) || cfg.feature_l2_threshold <= 0.0) {
        return fail(error, "drift: feature_l2_threshold must be finite and > 0");
    }
    if (!std::isfinite(cfg.feature_max_norm) || cfg.feature_max_norm <= 0.0) {
        return fail(error, "drift: feature_max_norm must be finite and > 0");
    }
    if (!std::isfinite(cfg.conflict_cosine_threshold) ||
        cfg.conflict_cosine_threshold < -1.0 || cfg.conflict_cosine_threshold > 1.0) {
        return fail(error, "drift: conflict_cosine_threshold must be in [-1, 1]");
    }
    if (!std::isfinite(cfg.conflict_loss_ratio) || cfg.conflict_loss_ratio <= 1.0) {
        return fail(error, "drift: conflict_loss_ratio must be > 1");
    }
    return true;
}

DriftMonitor::DriftMonitor(DriftConfig config) : cfg_(config) {}

void DriftMonitor::reset() {
    loss_window_.clear();
    feature_ready_ = false;
    feature_dim_ = 0;
    feature_mean_.clear();
    feature_m2_.clear();
    feature_count_ = 0;
    observations_ = 0;
    loss_observations_ = 0;
    feature_observations_ = 0;
    cooldown_until_ = 0;
}

void DriftMonitor::reset_baseline() {
    loss_window_.clear();
    feature_ready_ = false;
    feature_dim_ = 0;
    feature_mean_.clear();
    feature_m2_.clear();
    feature_count_ = 0;
}

void DriftMonitor::start_cooldown(uint64_t step) {
    cooldown_until_ = step + static_cast<uint64_t>(cfg_.cooldown_steps);
    reset_baseline();
}

void DriftMonitor::observe_features(const std::vector<float>& input) {
    if (input.empty()) {
        return;
    }
    if (!feature_ready_) {
        if (feature_dim_ == 0) {
            feature_dim_ = input.size();
            feature_mean_.assign(feature_dim_, 0.0);
            feature_m2_.assign(feature_dim_, 0.0);
        } else if (input.size() != feature_dim_) {
            // Dimension changes are treated as an immediate feature shift by
            // the caller; restart the baseline for the new dimension.
            feature_dim_ = input.size();
            feature_mean_.assign(feature_dim_, 0.0);
            feature_m2_.assign(feature_dim_, 0.0);
            feature_count_ = 0;
        }
        ++feature_count_;
        const double n = static_cast<double>(feature_count_);
        for (std::size_t d = 0; d < feature_dim_; ++d) {
            const double x = clamp_feature(input[d], cfg_.feature_max_norm);
            const double delta = x - feature_mean_[d];
            feature_mean_[d] += delta / n;
            feature_m2_[d] += delta * (x - feature_mean_[d]);
        }
        if (feature_count_ >= static_cast<uint64_t>(cfg_.window)) {
            feature_ready_ = true;
        }
        ++feature_observations_;
        return;
    }
    ++feature_observations_;
    // Count post-baseline observations for diagnostics only.
}

bool DriftMonitor::feature_shift_score(const std::vector<float>& input,
                                       double* max_z_out, double* l2_out) const {
    if (!feature_ready_ || feature_dim_ == 0 || input.size() != feature_dim_) {
        return false;
    }
    double sum_sq = 0.0;
    double max_z = 0.0;
    for (std::size_t d = 0; d < feature_dim_; ++d) {
        const double x = clamp_feature(input[d], cfg_.feature_max_norm);
        const double var = feature_count_ > 1
                               ? feature_m2_[d] / static_cast<double>(feature_count_ - 1)
                               : 0.0;
        const double diff = x - feature_mean_[d];
        const double z = std::abs(diff) / std::sqrt(std::max(var, 0.0) + 1.0e-6);
        if (z > max_z) {
            max_z = z;
        }
        sum_sq += diff * diff;
    }
    if (max_z_out) {
        *max_z_out = max_z;
    }
    if (l2_out) {
        *l2_out = std::sqrt(sum_sq / static_cast<double>(feature_dim_));
    }
    return true;
}

double DriftMonitor::loss_drift_score(uint64_t step, double* ref_out,
                                      double* recent_out, double* z_out,
                                      double* rel_out) const {
    (void)step;
    const std::size_t n = loss_window_.size();
    if (n < static_cast<std::size_t>(cfg_.min_samples) || n < 4) {
        return 0.0;
    }
    const std::size_t half = n / 2;
    const std::size_t split = n - half;
    double sum_a = 0.0;
    double sum_b = 0.0;
    for (std::size_t i = 0; i < split; ++i) {
        sum_a += loss_window_[i];
    }
    for (std::size_t i = split; i < n; ++i) {
        sum_b += loss_window_[i];
    }
    const double mean_a = sum_a / static_cast<double>(split);
    const double mean_b = sum_b / static_cast<double>(half);
    double var_a = 0.0;
    double var_b = 0.0;
    for (std::size_t i = 0; i < split; ++i) {
        const double d = loss_window_[i] - mean_a;
        var_a += d * d;
    }
    for (std::size_t i = split; i < n; ++i) {
        const double d = loss_window_[i] - mean_b;
        var_b += d * d;
    }
    var_a /= static_cast<double>(split > 1 ? split - 1 : 1);
    var_b /= static_cast<double>(half > 1 ? half - 1 : 1);
    const double se = std::sqrt(std::max(var_a / static_cast<double>(split), 0.0) +
                                std::max(var_b / static_cast<double>(half), 0.0) +
                                1.0e-12);
    const double z = std::abs(mean_b - mean_a) / std::max(se, 1.0e-12);
    const double rel = std::abs(mean_b - mean_a) / std::max(std::abs(mean_a), 1.0e-6);
    if (ref_out) {
        *ref_out = mean_a;
    }
    if (recent_out) {
        *recent_out = mean_b;
    }
    if (z_out) {
        *z_out = z;
    }
    if (rel_out) {
        *rel_out = rel;
    }
    return (rel > cfg_.loss_rel_threshold && z > cfg_.loss_z_threshold) ? rel : 0.0;
}

DriftSignal DriftMonitor::evaluate(const std::vector<float>& input, double loss,
                                   uint64_t step) {
    if (!std::isfinite(loss)) {
        loss = 0.0;
    }
    if (in_cooldown(step)) {
        return DriftSignal{};
    }
    const bool feature_ready_before = feature_ready_;
    const bool dim_mismatch =
        !input.empty() && feature_ready_before && feature_dim_ != 0 &&
        input.size() != feature_dim_;

    // Feature check happens before ingesting this input.
    double f_max_z = 0.0;
    double f_l2 = 0.0;
    bool feature_drift = false;
    if (dim_mismatch) {
        feature_drift = true;
        f_max_z = 1.0e9;
        f_l2 = 1.0e9;
    } else if (feature_ready_before && !input.empty()) {
        if (feature_shift_score(input, &f_max_z, &f_l2)) {
            feature_drift = f_max_z > cfg_.feature_threshold ||
                            f_l2 > cfg_.feature_l2_threshold;
        }
    }

    // Loss check uses the previous window before ingesting this loss.
    double ref = 0.0;
    double recent = 0.0;
    double z = 0.0;
    double rel = 0.0;
    const double loss_score =
        loss_drift_score(step, &ref, &recent, &z, &rel);
    const bool loss_drift = loss_score > 0.0;

    ++observations_;
    ++loss_observations_;
    loss_window_.push_back(loss);
    if (loss_window_.size() > static_cast<std::size_t>(cfg_.window)) {
        loss_window_.erase(loss_window_.begin());
    }
    if (feature_dim_ == 0 || input.size() == feature_dim_) {
        if (!feature_ready_) {
            observe_features(input);
        } else {
            ++feature_observations_;
        }
    } else if (!feature_ready_) {
        observe_features(input);
    }

    DriftSignal sig;
    sig.step = step;
    sig.loss_reference = ref;
    sig.loss_recent = recent;
    sig.loss_z = z;
    sig.feature_score = f_max_z;
    sig.feature_l2 = f_l2;
    if (loss_drift && feature_drift) {
        sig.drifted = true;
        sig.kind = DriftKind::LossAndFeature;
        sig.score = std::max(rel, f_max_z);
        sig.reason = "loss and feature distribution shift";
    } else if (loss_drift) {
        sig.drifted = true;
        sig.kind = DriftKind::LossShift;
        sig.score = rel;
        sig.reason = "loss distribution shift";
    } else if (feature_drift) {
        sig.drifted = true;
        sig.kind = DriftKind::FeatureShift;
        sig.score = f_max_z;
        sig.reason = dim_mismatch ? "input dimension changed"
                                  : "feature distribution shift";
    }
    if (sig.drifted) {
        start_cooldown(step);
    }
    return sig;
}

DriftSignal DriftMonitor::loss_only(double loss, uint64_t step) {
    if (!std::isfinite(loss)) {
        loss = 0.0;
    }
    if (in_cooldown(step)) {
        return DriftSignal{};
    }
    double ref = 0.0;
    double recent = 0.0;
    double z = 0.0;
    double rel = 0.0;
    const double score = loss_drift_score(step, &ref, &recent, &z, &rel);
    ++observations_;
    ++loss_observations_;
    loss_window_.push_back(loss);
    if (loss_window_.size() > static_cast<std::size_t>(cfg_.window)) {
        loss_window_.erase(loss_window_.begin());
    }
    DriftSignal sig;
    sig.step = step;
    sig.loss_reference = ref;
    sig.loss_recent = recent;
    sig.loss_z = z;
    if (score > 0.0) {
        sig.drifted = true;
        sig.kind = DriftKind::LossShift;
        sig.score = rel;
        sig.reason = "loss distribution shift";
        start_cooldown(step);
    }
    return sig;
}

DriftSignal DriftMonitor::feature_only(const std::vector<float>& input, uint64_t step) {
    if (in_cooldown(step)) {
        return DriftSignal{};
    }
    const bool feature_ready_before = feature_ready_;
    const bool dim_mismatch =
        !input.empty() && feature_ready_before && feature_dim_ != 0 &&
        input.size() != feature_dim_;
    double f_max_z = 0.0;
    double f_l2 = 0.0;
    bool feature_drift = false;
    if (dim_mismatch) {
        feature_drift = true;
        f_max_z = 1.0e9;
        f_l2 = 1.0e9;
    } else if (feature_ready_before && !input.empty()) {
        if (feature_shift_score(input, &f_max_z, &f_l2)) {
            feature_drift = f_max_z > cfg_.feature_threshold ||
                            f_l2 > cfg_.feature_l2_threshold;
        }
    }
    ++observations_;
    if (!feature_ready_) {
        observe_features(input);
    } else if (!input.empty() && input.size() == feature_dim_) {
        ++feature_observations_;
    }
    DriftSignal sig;
    sig.step = step;
    sig.feature_score = f_max_z;
    sig.feature_l2 = f_l2;
    if (feature_drift) {
        sig.drifted = true;
        sig.kind = DriftKind::FeatureShift;
        sig.score = f_max_z;
        sig.reason = dim_mismatch ? "input dimension changed"
                                  : "feature distribution shift";
        start_cooldown(step);
    }
    return sig;
}

void DriftMonitor::write(ByteWriter& out) const {
    out.u32(kDriftSerializeVersion);
    out.u64(static_cast<uint64_t>(cfg_.min_samples));
    out.u64(static_cast<uint64_t>(cfg_.window));
    out.f64(cfg_.loss_rel_threshold);
    out.f64(cfg_.loss_z_threshold);
    out.f64(cfg_.feature_threshold);
    out.f64(cfg_.feature_l2_threshold);
    out.f64(cfg_.feature_max_norm);
    out.u32(cfg_.cooldown_steps);
    out.f64(cfg_.conflict_cosine_threshold);
    out.f64(cfg_.conflict_loss_ratio);
    out.vec_f64(loss_window_);
    out.u8(feature_ready_ ? 1 : 0);
    out.u64(static_cast<uint64_t>(feature_dim_));
    out.vec_f64(feature_mean_);
    out.vec_f64(feature_m2_);
    out.u64(feature_count_);
    out.u64(observations_);
    out.u64(loss_observations_);
    out.u64(feature_observations_);
    out.u64(cooldown_until_);
}

bool DriftMonitor::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kDriftSerializeVersion) {
        return false;
    }
    DriftConfig cfg;
    const uint64_t min_samples = in.u64();
    const uint64_t window = in.u64();
    if (min_samples > (1ULL << 20) || window > (1ULL << 24)) {
        return false;
    }
    cfg.min_samples = static_cast<std::size_t>(min_samples);
    cfg.window = static_cast<std::size_t>(window);
    cfg.loss_rel_threshold = in.f64();
    cfg.loss_z_threshold = in.f64();
    cfg.feature_threshold = in.f64();
    cfg.feature_l2_threshold = in.f64();
    cfg.feature_max_norm = in.f64();
    cfg.cooldown_steps = in.u32();
    cfg.conflict_cosine_threshold = in.f64();
    cfg.conflict_loss_ratio = in.f64();
    if (!in.ok() || !validate_drift_config(cfg, nullptr)) {
        return false;
    }
    std::vector<double> loss_window;
    if (!in.vec_f64(loss_window)) {
        return false;
    }
    const bool ready = in.u8() != 0;
    const uint64_t dim = in.u64();
    if (!in.ok() || dim > (1ULL << 20)) {
        return false;
    }
    std::vector<double> mean;
    std::vector<double> m2;
    if (!in.vec_f64(mean) || !in.vec_f64(m2)) {
        return false;
    }
    if (mean.size() != dim || m2.size() != dim) {
        return false;
    }
    for (double v : loss_window) {
        if (!std::isfinite(v)) {
            return false;
        }
    }
    for (double v : mean) {
        if (!std::isfinite(v)) {
            return false;
        }
    }
    for (double v : m2) {
        if (!std::isfinite(v) || v < 0.0) {
            return false;
        }
    }
    const uint64_t fcount = in.u64();
    const uint64_t obs = in.u64();
    const uint64_t lobs = in.u64();
    const uint64_t fobs = in.u64();
    const uint64_t cooldown = in.u64();
    if (!in.ok()) {
        return false;
    }
    cfg_ = cfg;
    loss_window_ = std::move(loss_window);
    feature_ready_ = ready;
    feature_dim_ = static_cast<std::size_t>(dim);
    feature_mean_ = std::move(mean);
    feature_m2_ = std::move(m2);
    feature_count_ = fcount;
    observations_ = obs;
    loss_observations_ = lobs;
    feature_observations_ = fobs;
    cooldown_until_ = cooldown;
    return true;
}

std::vector<uint8_t> DriftMonitor::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool DriftMonitor::deserialize(const std::vector<uint8_t>& bytes, std::string* error) {
    ByteReader r(bytes);
    DriftMonitor tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        return fail(error, "drift: failed to decode serialized state");
    }
    *this = std::move(tmp);
    return true;
}

ConflictDetector::ConflictDetector(DriftConfig config) : cfg_(config) {}

void ConflictDetector::reset() {
    tasks_.clear();
    observations_ = 0;
}

ConflictSignal ConflictDetector::observe(uint32_t task_id,
                                         const std::vector<float>& grad,
                                         double loss, uint64_t step) {
    ConflictSignal sig;
    sig.task_id = task_id;
    sig.step = step;
    if (!std::isfinite(loss)) {
        loss = 0.0;
    }
    double norm_sq = 0.0;
    double max_abs = 0.0;
    for (float g : grad) {
        if (!std::isfinite(g)) {
            continue;
        }
        const double gd = static_cast<double>(g);
        norm_sq += gd * gd;
        if (std::abs(gd) > max_abs) {
            max_abs = std::abs(gd);
        }
    }
    const double norm = std::sqrt(norm_sq);
    sig.grad_norm = norm;
    std::vector<float> unit;
    if (norm > 1.0e-12 && std::isfinite(norm)) {
        unit.resize(grad.size(), 0.0f);
        for (std::size_t i = 0; i < grad.size(); ++i) {
            const float g = std::isfinite(grad[i]) ? grad[i] : 0.0f;
            unit[i] = static_cast<float>(static_cast<double>(g) / norm);
        }
    }

    double worst_cos = 1.0;
    uint32_t other = 0;
    bool has_other = false;
    if (!unit.empty()) {
        for (const auto& kv : tasks_) {
            if (kv.first == task_id || kv.second.direction.size() != unit.size() ||
                kv.second.direction.empty()) {
                continue;
            }
            double dot = 0.0;
            for (std::size_t i = 0; i < unit.size(); ++i) {
                dot += static_cast<double>(unit[i]) *
                       static_cast<double>(kv.second.direction[i]);
            }
            if (!has_other || dot < worst_cos) {
                worst_cos = dot;
                other = kv.first;
                has_other = true;
            }
        }
    }
    double loss_ratio = 0.0;
    const auto self_it = tasks_.find(task_id);
    if (self_it != tasks_.end() && self_it->second.observations > 0 &&
        self_it->second.loss_ema > 1.0e-12) {
        loss_ratio = loss / self_it->second.loss_ema;
    }
    bool conflict = false;
    std::string reason;
    if (has_other && worst_cos < cfg_.conflict_cosine_threshold) {
        conflict = true;
        reason = "gradient opposes task " + std::to_string(other);
    }
    if (loss_ratio > cfg_.conflict_loss_ratio) {
        conflict = true;
        if (!reason.empty()) {
            reason += "; ";
        }
        reason += "loss spike relative to task EMA";
    }
    if (conflict) {
        sig.conflict = true;
        sig.other_task = has_other ? other : task_id;
        sig.cosine = has_other ? worst_cos : 1.0;
        sig.loss_ratio = loss_ratio;
        sig.reason = reason;
    } else {
        sig.other_task = has_other ? other : task_id;
        sig.cosine = has_other ? worst_cos : 1.0;
        sig.loss_ratio = loss_ratio;
    }

    ConflictTaskState& state = tasks_[task_id];
    if (!unit.empty()) {
        if (state.direction.size() != unit.size() || state.observations == 0) {
            state.direction = unit;
        } else {
            // EMA of unit direction (momentum 0.5), renormalized.
            double n2 = 0.0;
            for (std::size_t i = 0; i < state.direction.size(); ++i) {
                const double v = 0.5 * static_cast<double>(state.direction[i]) +
                                 0.5 * static_cast<double>(unit[i]);
                state.direction[i] = static_cast<float>(v);
                n2 += v * v;
            }
            if (n2 > 1.0e-12) {
                const double n = std::sqrt(n2);
                for (auto& v : state.direction) {
                    v = static_cast<float>(static_cast<double>(v) / n);
                }
            }
        }
    }
    if (state.observations == 0) {
        state.loss_ema = loss;
    } else {
        state.loss_ema = 0.9 * state.loss_ema + 0.1 * loss;
    }
    state.observations += 1;
    state.last_step = step;
    ++observations_;
    return sig;
}

ConflictSignal ConflictDetector::observe_params(uint32_t task_id,
                                                const std::vector<Parameter>& params,
                                                double loss, uint64_t step) {
    std::size_t total = 0;
    for (const auto& p : params) {
        total += p.grad.size();
    }
    std::vector<float> flat;
    flat.reserve(total);
    for (const auto& p : params) {
        flat.insert(flat.end(), p.grad.begin(), p.grad.end());
    }
    return observe(task_id, flat, loss, step);
}

void ConflictDetector::write(ByteWriter& out) const {
    out.u32(kConflictSerializeVersion);
    out.f64(cfg_.conflict_cosine_threshold);
    out.f64(cfg_.conflict_loss_ratio);
    out.u64(observations_);
    out.u64(static_cast<uint64_t>(tasks_.size()));
    for (const auto& kv : tasks_) {
        out.u32(kv.first);
        out.vec_f32(kv.second.direction);
        out.f64(kv.second.loss_ema);
        out.u64(kv.second.observations);
        out.u64(kv.second.last_step);
    }
}

bool ConflictDetector::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kConflictSerializeVersion) {
        return false;
    }
    DriftConfig cfg;
    cfg.conflict_cosine_threshold = in.f64();
    cfg.conflict_loss_ratio = in.f64();
    observations_ = in.u64();
    const uint64_t count = in.u64();
    if (!in.ok() || count > in.remaining() / 24 + 1 || count > (1ULL << 20)) {
        return false;
    }
    std::map<uint32_t, ConflictTaskState> tasks;
    std::set<uint32_t> seen_tasks;
    for (uint64_t i = 0; i < count; ++i) {
        const uint32_t task_id = in.u32();
        if (!in.ok() || !seen_tasks.insert(task_id).second) {
            return false;
        }
        ConflictTaskState st;
        if (!in.vec_f32(st.direction)) {
            return false;
        }
        st.loss_ema = in.f64();
        st.observations = in.u64();
        st.last_step = in.u64();
        if (!in.ok() || !std::isfinite(st.loss_ema)) {
            return false;
        }
        for (float v : st.direction) {
            if (!std::isfinite(static_cast<double>(v))) {
                return false;
            }
        }
        tasks[task_id] = std::move(st);
    }
    if (!std::isfinite(cfg.conflict_cosine_threshold) ||
        cfg.conflict_cosine_threshold < -1.0 || cfg.conflict_cosine_threshold > 1.0 ||
        !std::isfinite(cfg.conflict_loss_ratio) || cfg.conflict_loss_ratio <= 1.0) {
        return false;
    }
    cfg_.conflict_cosine_threshold = cfg.conflict_cosine_threshold;
    cfg_.conflict_loss_ratio = cfg.conflict_loss_ratio;
    tasks_ = std::move(tasks);
    return true;
}

std::vector<uint8_t> ConflictDetector::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool ConflictDetector::deserialize(const std::vector<uint8_t>& bytes, std::string* error) {
    ByteReader r(bytes);
    ConflictDetector tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        return fail(error, "drift: failed to decode serialized conflict state");
    }
    *this = std::move(tmp);
    return true;
}

}  // namespace qwan::train::online
