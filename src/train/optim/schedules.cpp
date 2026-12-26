#include "schedules.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace qwan::train::optim {

namespace {

constexpr double kPi = 3.14159265358979323846;

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

double cosine_decay(double start, double end, double t) {
    if (t < 0.0) {
        t = 0.0;
    }
    if (t > 1.0) {
        t = 1.0;
    }
    return end + (start - end) * 0.5 * (1.0 + std::cos(kPi * t));
}

double warmup_ramp(double from, double to, uint64_t step, uint64_t warmup) {
    if (warmup == 0) {
        return to;
    }
    if (step >= warmup) {
        return to;
    }
    const double frac = static_cast<double>(step + 1) / static_cast<double>(warmup);
    return from + (to - from) * frac;
}

}  // namespace

bool validate_lr_schedule_spec(const LRScheduleSpec& spec, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    switch (spec.kind) {
        case ScheduleKind::Constant:
        case ScheduleKind::WarmupCosine:
        case ScheduleKind::WarmupLinear:
        case ScheduleKind::OneCycle:
        case ScheduleKind::WarmupInverseSqrt:
        case ScheduleKind::WarmupPolynomial:
            break;
        default:
            return fail("lr-schedule: unknown schedule kind");
    }
    if (!finite_f(spec.peak_lr) || spec.peak_lr < 0.0f) {
        return fail("lr-schedule: peak_lr must be finite and >= 0");
    }
    if (!finite_f(spec.min_lr) || spec.min_lr < 0.0f) {
        return fail("lr-schedule: min_lr must be finite and >= 0");
    }
    if (spec.min_lr > spec.peak_lr) {
        return fail("lr-schedule: min_lr must be <= peak_lr");
    }
    if (!finite_f(spec.warmup_start_lr) || spec.warmup_start_lr < 0.0f) {
        return fail("lr-schedule: warmup_start_lr must be finite and >= 0");
    }
    if (spec.warmup_start_lr > spec.peak_lr) {
        return fail("lr-schedule: warmup_start_lr must be <= peak_lr");
    }
    if (spec.total_steps == 0) {
        return fail("lr-schedule: total_steps must be >= 1");
    }
    if (!finite_f(spec.warmup_ratio) || spec.warmup_ratio < 0.0f || spec.warmup_ratio >= 1.0f) {
        return fail("lr-schedule: warmup_ratio must be in [0, 1)");
    }
    if (spec.kind != ScheduleKind::Constant && spec.warmup_steps > spec.total_steps) {
        return fail("lr-schedule: warmup_steps must be <= total_steps");
    }
    if (!finite_f(spec.power) || spec.power <= 0.0f) {
        return fail("lr-schedule: power must be finite and > 0");
    }
    if (!finite_f(spec.inverse_sqrt_scale) || spec.inverse_sqrt_scale <= 0.0f) {
        return fail("lr-schedule: inverse_sqrt_scale must be finite and > 0");
    }
    if (spec.kind == ScheduleKind::OneCycle) {
        if (!finite_f(spec.one_cycle_pct_start) || spec.one_cycle_pct_start <= 0.0f ||
            spec.one_cycle_pct_start >= 1.0f) {
            return fail("lr-schedule: one_cycle_pct_start must be in (0, 1)");
        }
        if (!finite_f(spec.one_cycle_div_factor) || spec.one_cycle_div_factor < 1.0f) {
            return fail("lr-schedule: one_cycle_div_factor must be finite and >= 1");
        }
        if (!finite_f(spec.one_cycle_final_div_factor) ||
            spec.one_cycle_final_div_factor < 1.0f) {
            return fail("lr-schedule: one_cycle_final_div_factor must be finite and >= 1");
        }
    }
    if (spec.one_cycle_momentum) {
        if (!finite_f(spec.one_cycle_base_momentum) || spec.one_cycle_base_momentum < 0.0f ||
            spec.one_cycle_base_momentum >= 1.0f ||
            !finite_f(spec.one_cycle_max_momentum) || spec.one_cycle_max_momentum < 0.0f ||
            spec.one_cycle_max_momentum >= 1.0f ||
            !finite_f(spec.one_cycle_min_momentum) || spec.one_cycle_min_momentum < 0.0f ||
            spec.one_cycle_min_momentum >= 1.0f) {
            return fail("lr-schedule: momentum values must be in [0, 1)");
        }
    }
    if (error) {
        error->clear();
    }
    return true;
}

uint64_t steps_for_seconds(double seconds, double steps_per_second, uint64_t min_steps,
                           uint64_t max_steps) {
    if (!(seconds > 0.0) || !(steps_per_second > 0.0) || !std::isfinite(seconds) ||
        !std::isfinite(steps_per_second)) {
        return 0;
    }
    const double steps = seconds * steps_per_second;
    if (!std::isfinite(steps) || steps <= 0.0) {
        return 0;
    }
    uint64_t out = 0;
    if (steps >= static_cast<double>(max_steps)) {
        out = max_steps;
    } else {
        out = static_cast<uint64_t>(std::llround(steps));
    }
    if (out < min_steps) {
        out = min_steps;
    }
    if (out > max_steps) {
        out = max_steps;
    }
    if (out == 0) {
        out = 1;
    }
    return out;
}

SecondsBudgetSchedule::SecondsBudgetSchedule(LRScheduleSpec spec) : spec_(spec) {
    std::string err;
    if (!validate_lr_schedule_spec(spec_, &err)) {
        throw std::invalid_argument(err);
    }
}

void SecondsBudgetSchedule::set_spec(const LRScheduleSpec& spec) {
    std::string err;
    if (!validate_lr_schedule_spec(spec, &err)) {
        throw std::invalid_argument(err);
    }
    spec_ = spec;
}

void SecondsBudgetSchedule::set_peak_lr(float lr) {
    if (!finite_f(lr) || lr < 0.0f) {
        throw std::invalid_argument("lr-schedule: peak_lr must be finite and >= 0");
    }
    spec_.peak_lr = lr;
    if (spec_.min_lr > spec_.peak_lr) {
        spec_.min_lr = spec_.peak_lr;
    }
    if (spec_.warmup_start_lr > spec_.peak_lr) {
        spec_.warmup_start_lr = spec_.peak_lr;
    }
}

bool SecondsBudgetSchedule::configure_time_budget(double seconds, double steps_per_second,
                                                 uint64_t min_steps, uint64_t max_steps) {
    const uint64_t steps = steps_for_seconds(seconds, steps_per_second, min_steps, max_steps);
    if (steps == 0) {
        return false;
    }
    if (spec_.warmup_steps > steps) {
        spec_.warmup_steps = steps > 0 ? steps / 10 : 0;
    }
    spec_.total_steps = steps;
    return true;
}

bool SecondsBudgetSchedule::replan_remaining_time(uint64_t current_step,
                                                  double remaining_seconds,
                                                  double steps_per_second) {
    if (!(remaining_seconds > 0.0) || !(steps_per_second > 0.0) ||
        !std::isfinite(remaining_seconds) || !std::isfinite(steps_per_second)) {
        return false;
    }
    double remaining = remaining_seconds * steps_per_second;
    if (!std::isfinite(remaining)) {
        return false;
    }
    uint64_t rem_steps = static_cast<uint64_t>(std::llround(remaining));
    if (rem_steps < 1) {
        rem_steps = 1;
    }
    const uint64_t new_total = current_step + rem_steps;
    if (new_total < current_step) {
        return false;
    }
    spec_.total_steps = new_total;
    if (spec_.warmup_steps > spec_.total_steps) {
        spec_.warmup_steps = spec_.total_steps / 10;
    }
    return true;
}

uint64_t SecondsBudgetSchedule::effective_warmup_steps() const {
    if (spec_.kind == ScheduleKind::Constant) {
        return 0;
    }
    if (spec_.warmup_steps > 0) {
        return std::min<uint64_t>(spec_.warmup_steps, spec_.total_steps);
    }
    if (spec_.warmup_ratio > 0.0f) {
        const double w = static_cast<double>(spec_.total_steps) *
                         static_cast<double>(spec_.warmup_ratio);
        uint64_t out = static_cast<uint64_t>(std::llround(w));
        if (out > spec_.total_steps) {
            out = spec_.total_steps;
        }
        return out;
    }
    return 0;
}

double SecondsBudgetSchedule::progress_clamp(double p) const {
    if (p < 0.0) {
        return 0.0;
    }
    if (p > 1.0) {
        return 1.0;
    }
    return p;
}

float SecondsBudgetSchedule::lr_at(uint64_t step) const {
    const double peak = static_cast<double>(spec_.peak_lr);
    const double min_lr = static_cast<double>(spec_.min_lr);
    const uint64_t total = spec_.total_steps;

    switch (spec_.kind) {
        case ScheduleKind::Constant:
            return spec_.peak_lr;
        case ScheduleKind::WarmupCosine: {
            const uint64_t warmup = effective_warmup_steps();
            if (step < warmup) {
                return static_cast<float>(
                    warmup_ramp(static_cast<double>(spec_.warmup_start_lr), peak, step, warmup));
            }
            if (total <= warmup) {
                return spec_.peak_lr;
            }
            const double denom = static_cast<double>(total - warmup);
            const double t = progress_clamp(static_cast<double>(step - warmup) / denom);
            return static_cast<float>(cosine_decay(peak, min_lr, t));
        }
        case ScheduleKind::WarmupLinear: {
            const uint64_t warmup = effective_warmup_steps();
            if (step < warmup) {
                return static_cast<float>(
                    warmup_ramp(static_cast<double>(spec_.warmup_start_lr), peak, step, warmup));
            }
            if (total <= warmup) {
                return spec_.peak_lr;
            }
            const double denom = static_cast<double>(total - warmup);
            const double t = progress_clamp(static_cast<double>(step - warmup) / denom);
            return static_cast<float>(peak + (min_lr - peak) * t);
        }
        case ScheduleKind::WarmupPolynomial: {
            const uint64_t warmup = effective_warmup_steps();
            if (step < warmup) {
                return static_cast<float>(
                    warmup_ramp(static_cast<double>(spec_.warmup_start_lr), peak, step, warmup));
            }
            if (total <= warmup) {
                return spec_.peak_lr;
            }
            const double denom = static_cast<double>(total - warmup);
            const double t = progress_clamp(static_cast<double>(step - warmup) / denom);
            const double decay = std::pow(1.0 - t, static_cast<double>(spec_.power));
            return static_cast<float>(min_lr + (peak - min_lr) * decay);
        }
        case ScheduleKind::WarmupInverseSqrt: {
            const uint64_t warmup = effective_warmup_steps();
            if (step < warmup) {
                return static_cast<float>(
                    warmup_ramp(static_cast<double>(spec_.warmup_start_lr), peak, step, warmup));
            }
            const double t = static_cast<double>(step - warmup);
            const double scale = static_cast<double>(spec_.inverse_sqrt_scale);
            const double factor = std::sqrt(scale / (scale + t));
            const double lr = min_lr + (peak - min_lr) * factor;
            return static_cast<float>(lr);
        }
        case ScheduleKind::OneCycle: {
            const double init_lr =
                peak / static_cast<double>(spec_.one_cycle_div_factor);
            const double final_lr = init_lr / static_cast<double>(spec_.one_cycle_final_div_factor);
            const double pct = static_cast<double>(spec_.one_cycle_pct_start);
            const double total_d = static_cast<double>(total);
            const double step_d = static_cast<double>(step);
            const double t = progress_clamp(step_d / total_d);
            const double split = pct;
            if (t < split) {
                const double local = progress_clamp(t / split);
                // Linear rise from initial lr to peak over warmup phase.
                const double lr = init_lr + (peak - init_lr) * local;
                return static_cast<float>(std::max(min_lr, lr));
            }
            const double local = progress_clamp((t - split) / (1.0 - split));
            // Cosine decay from peak down to final lr; honor min_lr floor if set
            // above the one-cycle-derived final lr.
            const double floor_lr = std::max(final_lr, min_lr);
            return static_cast<float>(cosine_decay(peak, floor_lr, local));
        }
    }
    return spec_.peak_lr;
}

float SecondsBudgetSchedule::momentum_at(uint64_t step) const {
    if (spec_.kind != ScheduleKind::OneCycle || !spec_.one_cycle_momentum) {
        return spec_.one_cycle_base_momentum;
    }
    const double pct = static_cast<double>(spec_.one_cycle_pct_start);
    const double t = progress_clamp(static_cast<double>(step) /
                                    static_cast<double>(spec_.total_steps));
    const double base = static_cast<double>(spec_.one_cycle_base_momentum);
    const double up = static_cast<double>(spec_.one_cycle_max_momentum);
    const double down = static_cast<double>(spec_.one_cycle_min_momentum);
    if (t < pct) {
        const double local = progress_clamp(t / pct);
        return static_cast<float>(base + (up - base) * local);
    }
    const double local = progress_clamp((t - pct) / (1.0 - pct));
    return static_cast<float>(up + (down - up) * local);
}

uint64_t SecondsBudgetSchedule::step_for_elapsed(double elapsed_seconds,
                                                double steps_per_second) const {
    if (!(elapsed_seconds > 0.0) || !(steps_per_second > 0.0) ||
        !std::isfinite(elapsed_seconds) || !std::isfinite(steps_per_second)) {
        return 0;
    }
    const double steps = elapsed_seconds * steps_per_second;
    if (!(steps > 0.0) || !std::isfinite(steps)) {
        return 0;
    }
    uint64_t s = static_cast<uint64_t>(std::floor(steps));
    if (s > spec_.total_steps) {
        s = spec_.total_steps;
    }
    return s;
}

float SecondsBudgetSchedule::lr_at_elapsed(double elapsed_seconds, double steps_per_second) const {
    return lr_at(step_for_elapsed(elapsed_seconds, steps_per_second));
}

double SecondsBudgetSchedule::estimated_total_seconds(double steps_per_second) const {
    if (!(steps_per_second > 0.0) || !std::isfinite(steps_per_second)) {
        return 0.0;
    }
    return static_cast<double>(spec_.total_steps) / steps_per_second;
}

double SecondsBudgetSchedule::progress_at(uint64_t step) const {
    return progress_clamp(static_cast<double>(step) /
                          static_cast<double>(spec_.total_steps));
}

}  // namespace qwan::train::optim
