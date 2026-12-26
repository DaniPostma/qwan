#include "plasticity.hpp"

#include <algorithm>
#include <cmath>

namespace qwan::train::online {

namespace {

constexpr uint32_t kPlasticitySerializeVersion = 1;

bool fail(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
    return false;
}

}  // namespace

PlasticityController::PlasticityController(PlasticityConfig config,
                                           LRScheduleConfig schedule,
                                           uint64_t initial_step)
    : cfg_(config), sched_(schedule) {
    reset(initial_step);
}

void PlasticityController::reset(uint64_t step) {
    state_ = PlasticityState{};
    const float base = sched_.value_at(step);
    state_.last_base_lr = base;
    state_.last_lr = base;
}

void PlasticityController::clamp_factor() {
    if (!std::isfinite(state_.lr_factor) || state_.lr_factor <= 0.0) {
        state_.lr_factor = 1.0;
    }
    if (state_.lr_factor < cfg_.min_lr_factor) {
        state_.lr_factor = cfg_.min_lr_factor;
    }
    if (state_.lr_factor > cfg_.max_lr_factor) {
        state_.lr_factor = cfg_.max_lr_factor;
    }
}

float PlasticityController::base_lr(uint64_t step) const {
    return sched_.value_at(step);
}

float PlasticityController::current_lr(uint64_t step) const {
    const double base = static_cast<double>(sched_.value_at(step));
    if (!cfg_.enabled) {
        return static_cast<float>(base);
    }
    double factor = state_.lr_factor;
    if (!std::isfinite(factor) || factor <= 0.0) {
        factor = 1.0;
    }
    factor = std::max(cfg_.min_lr_factor, std::min(cfg_.max_lr_factor, factor));
    double lr = base * factor;
    if (base > 0.0) {
        const double lo = base * cfg_.min_lr_factor;
        const double hi = base * cfg_.max_lr_factor;
        lr = std::max(lo, std::min(hi, lr));
    }
    if (!std::isfinite(lr) || lr < 0.0) {
        return 0.0f;
    }
    return static_cast<float>(lr);
}

void PlasticityController::on_drift(uint64_t step) {
    (void)step;
    state_.drift_events += 1;
    if (cfg_.enabled) {
        state_.lr_factor *= cfg_.drift_boost;
        clamp_factor();
    }
}

void PlasticityController::on_conflict(uint64_t step) {
    (void)step;
    state_.conflict_events += 1;
    if (cfg_.enabled) {
        state_.lr_factor *= cfg_.conflict_damp;
        clamp_factor();
    }
}

void PlasticityController::on_rollback(uint64_t step) {
    (void)step;
    state_.rollbacks += 1;
    // After a rollback the current weights are known-good; keep a healthy
    // learning rate so the learner can adapt again without overshooting.
    if (cfg_.enabled) {
        const double boosted = std::max(state_.lr_factor, 1.0) * 1.25;
        state_.lr_factor = boosted;
        clamp_factor();
        // Do not let a stale loss EMA trigger an immediate damp.
        state_.has_loss_ema = false;
        state_.loss_ema = 0.0;
    }
}

void PlasticityController::update(const PlasticityFeedback& feedback, uint64_t step) {
    state_.steps += 1;
    const double base = static_cast<double>(sched_.value_at(step));
    state_.last_base_lr = base;
    if (std::isfinite(feedback.ewc_penalty) && feedback.ewc_penalty >= 0.0) {
        state_.last_ewc_penalty = feedback.ewc_penalty;
    }

    if (!cfg_.enabled) {
        state_.last_lr = base;
        // Still track loss EMA and event counts for diagnostics.
        if (feedback.has_loss && std::isfinite(feedback.loss)) {
            state_.last_loss = feedback.loss;
            if (!state_.has_loss_ema) {
                state_.loss_ema = feedback.loss;
                state_.has_loss_ema = true;
            } else {
                state_.loss_ema = cfg_.loss_ema_decay * state_.loss_ema +
                                  (1.0 - cfg_.loss_ema_decay) * feedback.loss;
            }
        }
        if (feedback.drift) {
            state_.drift_events += 1;
        }
        if (feedback.conflict) {
            state_.conflict_events += 1;
        }
        return;
    }

    double factor = state_.lr_factor;
    if (!std::isfinite(factor) || factor <= 0.0) {
        factor = 1.0;
    }

    if (feedback.has_loss && std::isfinite(feedback.loss)) {
        const double loss = feedback.loss;
        state_.last_loss = loss;
        bool damped_for_spike = false;
        if (feedback.drift) {
            state_.drift_events += 1;
            factor *= cfg_.drift_boost;
        }
        if (feedback.conflict) {
            state_.conflict_events += 1;
            factor *= cfg_.conflict_damp;
        }
        if (state_.has_loss_ema) {
            const double denom = std::max(std::abs(state_.loss_ema), 1.0e-6);
            const double rel = (loss - state_.loss_ema) / denom;
            if (rel > 0.25) {
                factor *= cfg_.loss_spike_damp;
                damped_for_spike = true;
            }
            if (rel < -cfg_.improvement_target) {
                factor *= cfg_.improvement_boost;
            }
            state_.loss_ema = cfg_.loss_ema_decay * state_.loss_ema +
                              (1.0 - cfg_.loss_ema_decay) * loss;
        } else {
            state_.loss_ema = loss;
            state_.has_loss_ema = true;
        }
        (void)damped_for_spike;

        // Exponential return toward 1.0.
        factor += (1.0 - factor) * cfg_.return_rate;
    } else {
        if (feedback.drift) {
            state_.drift_events += 1;
            factor *= cfg_.drift_boost;
        }
        if (feedback.conflict) {
            state_.conflict_events += 1;
            factor *= cfg_.conflict_damp;
        }
    }

    factor = std::max(cfg_.min_lr_factor, std::min(cfg_.max_lr_factor, factor));
    if (!std::isfinite(factor)) {
        factor = 1.0;
    }
    state_.lr_factor = factor;
    state_.last_lr = current_lr(step);
}

double PlasticityController::plasticity_score() const {
    if (!cfg_.enabled || cfg_.max_lr_factor <= cfg_.min_lr_factor) {
        return 1.0;
    }
    const double span = cfg_.max_lr_factor - cfg_.min_lr_factor;
    const double norm = (state_.lr_factor - cfg_.min_lr_factor) / span;
    if (!std::isfinite(norm)) {
        return 0.5;
    }
    return std::max(0.0, std::min(1.0, norm));
}

void PlasticityController::write_schedule(ByteWriter& out,
                                          const LRScheduleConfig& cfg) const {
    out.u32(static_cast<uint32_t>(cfg.type));
    out.f32(cfg.base_lr);
    out.f32(cfg.min_lr);
    out.u64(cfg.warmup_steps);
    out.u64(cfg.total_steps);
    out.u64(cfg.decay_steps);
    out.f32(cfg.decay_rate);
    out.f32(cfg.power);
    out.f32(cfg.restart_period);
    out.f32(cfg.restart_mult);
    out.f32(cfg.cycle_min_lr);
}

bool PlasticityController::read_schedule(ByteReader& in, LRScheduleConfig& cfg) const {
    cfg = LRScheduleConfig{};
    const uint32_t type = in.u32();
    if (!in.ok() || type > static_cast<uint32_t>(LRScheduleType::InverseSqrt)) {
        return false;
    }
    cfg.type = static_cast<LRScheduleType>(type);
    cfg.base_lr = in.f32();
    cfg.min_lr = in.f32();
    cfg.warmup_steps = in.u64();
    cfg.total_steps = in.u64();
    cfg.decay_steps = in.u64();
    cfg.decay_rate = in.f32();
    cfg.power = in.f32();
    cfg.restart_period = in.f32();
    cfg.restart_mult = in.f32();
    cfg.cycle_min_lr = in.f32();
    return in.ok() && validate_lr_schedule(cfg, nullptr);
}

void PlasticityController::write(ByteWriter& out) const {
    out.u32(kPlasticitySerializeVersion);
    out.u8(cfg_.enabled ? 1 : 0);
    out.f64(cfg_.min_lr_factor);
    out.f64(cfg_.max_lr_factor);
    out.f64(cfg_.drift_boost);
    out.f64(cfg_.conflict_damp);
    out.f64(cfg_.loss_spike_damp);
    out.f64(cfg_.improvement_boost);
    out.f64(cfg_.improvement_target);
    out.f64(cfg_.return_rate);
    out.f64(cfg_.loss_ema_decay);
    write_schedule(out, sched_.config());

    out.f64(state_.lr_factor);
    out.f64(state_.loss_ema);
    out.u8(state_.has_loss_ema ? 1 : 0);
    out.f64(state_.last_loss);
    out.f64(state_.last_base_lr);
    out.f64(state_.last_lr);
    out.f64(state_.last_ewc_penalty);
    out.u64(state_.steps);
    out.u64(state_.drift_events);
    out.u64(state_.conflict_events);
    out.u64(state_.rollbacks);
}

bool PlasticityController::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kPlasticitySerializeVersion) {
        return false;
    }
    PlasticityConfig cfg;
    cfg.enabled = in.u8() != 0;
    cfg.min_lr_factor = in.f64();
    cfg.max_lr_factor = in.f64();
    cfg.drift_boost = in.f64();
    cfg.conflict_damp = in.f64();
    cfg.loss_spike_damp = in.f64();
    cfg.improvement_boost = in.f64();
    cfg.improvement_target = in.f64();
    cfg.return_rate = in.f64();
    cfg.loss_ema_decay = in.f64();
    if (!in.ok() || !validate_plasticity_config(cfg, nullptr)) {
        return false;
    }
    LRScheduleConfig sched;
    if (!read_schedule(in, sched)) {
        return false;
    }
    PlasticityState st;
    st.lr_factor = in.f64();
    st.loss_ema = in.f64();
    st.has_loss_ema = in.u8() != 0;
    st.last_loss = in.f64();
    st.last_base_lr = in.f64();
    st.last_lr = in.f64();
    st.last_ewc_penalty = in.f64();
    st.steps = in.u64();
    st.drift_events = in.u64();
    st.conflict_events = in.u64();
    st.rollbacks = in.u64();
    if (!in.ok() || !std::isfinite(st.lr_factor) || st.lr_factor <= 0.0) {
        return false;
    }
    if (!std::isfinite(st.loss_ema) || !std::isfinite(st.last_loss) ||
        !std::isfinite(st.last_base_lr) || !std::isfinite(st.last_lr) ||
        !std::isfinite(st.last_ewc_penalty)) {
        return false;
    }
    if (st.lr_factor < cfg.min_lr_factor || st.lr_factor > cfg.max_lr_factor) {
        return false;
    }
    cfg_ = cfg;
    sched_.set_config(sched);
    state_ = st;
    return true;
}

std::vector<uint8_t> PlasticityController::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool PlasticityController::deserialize(const std::vector<uint8_t>& bytes,
                                       std::string* error) {
    ByteReader r(bytes);
    PlasticityController tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        return fail(error, "plasticity: failed to decode serialized state");
    }
    *this = std::move(tmp);
    return true;
}

}  // namespace qwan::train::online
