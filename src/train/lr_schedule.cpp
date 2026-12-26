#include "lr_schedule.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace qwan::train {

namespace {

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

constexpr double kPi = 3.14159265358979323846;

double clamp01(double v) {
    if (v < 0.0) {
        return 0.0;
    }
    if (v > 1.0) {
        return 1.0;
    }
    return v;
}

double clamp_to_range(double lr, const LRScheduleConfig& cfg) {
    if (lr < static_cast<double>(cfg.min_lr)) {
        lr = static_cast<double>(cfg.min_lr);
    }
    if (lr > static_cast<double>(cfg.base_lr)) {
        lr = static_cast<double>(cfg.base_lr);
    }
    return lr;
}

double warmup_value(const LRScheduleConfig& cfg, uint64_t step) {
    return static_cast<double>(cfg.base_lr) *
           (static_cast<double>(step + 1) / static_cast<double>(cfg.warmup_steps));
}

}  // namespace

bool validate_lr_schedule(const LRScheduleConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };

    if (cfg.type != LRScheduleType::Constant && cfg.type != LRScheduleType::LinearWarmupDecay &&
        cfg.type != LRScheduleType::Cosine && cfg.type != LRScheduleType::CosineWarmRestarts &&
        cfg.type != LRScheduleType::StepDecay && cfg.type != LRScheduleType::InverseSqrt) {
        return fail("schedule: unknown schedule type");
    }
    if (!finite_f(cfg.base_lr) || cfg.base_lr < 0.0f) {
        return fail("schedule: base_lr must be finite and >= 0");
    }
    if (!finite_f(cfg.min_lr) || cfg.min_lr < 0.0f) {
        return fail("schedule: min_lr must be finite and >= 0");
    }
    if (cfg.min_lr > cfg.base_lr) {
        return fail("schedule: min_lr must be <= base_lr");
    }

    switch (cfg.type) {
        case LRScheduleType::Constant:
            break;
        case LRScheduleType::LinearWarmupDecay:
        case LRScheduleType::Cosine:
            if (cfg.total_steps == 0) {
                return fail("schedule: total_steps must be >= 1");
            }
            break;
        case LRScheduleType::CosineWarmRestarts:
            if (!finite_f(cfg.restart_period) || cfg.restart_period < 1.0f) {
                return fail("schedule: restart_period must be finite and >= 1");
            }
            if (!finite_f(cfg.restart_mult) || cfg.restart_mult < 1.0f) {
                return fail("schedule: restart_mult must be finite and >= 1");
            }
            if (!finite_f(cfg.cycle_min_lr) || cfg.cycle_min_lr < 0.0f) {
                return fail("schedule: cycle_min_lr must be finite and >= 0");
            }
            if (cfg.cycle_min_lr > cfg.base_lr) {
                return fail("schedule: cycle_min_lr must be <= base_lr");
            }
            break;
        case LRScheduleType::StepDecay:
            if (cfg.decay_steps == 0) {
                return fail("schedule: decay_steps must be >= 1");
            }
            if (!finite_f(cfg.decay_rate) || cfg.decay_rate <= 0.0f || cfg.decay_rate > 1.0f) {
                return fail("schedule: decay_rate must be in (0, 1]");
            }
            break;
        case LRScheduleType::InverseSqrt:
            if (!finite_f(cfg.power) || cfg.power <= 0.0f) {
                return fail("schedule: power must be finite and > 0");
            }
            break;
    }
    if (error) {
        error->clear();
    }
    return true;
}

LRScheduler::LRScheduler(LRScheduleConfig config) : cfg_(config) {
    std::string err;
    if (!validate_lr_schedule(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
}

void LRScheduler::set_config(const LRScheduleConfig& cfg) {
    std::string err;
    if (!validate_lr_schedule(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    cfg_ = cfg;
}

bool LRScheduler::valid(std::string* error) const {
    return validate_lr_schedule(cfg_, error);
}

float LRScheduler::value_at(uint64_t step) const {
    std::string err;
    if (!validate_lr_schedule(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    const double base = static_cast<double>(cfg_.base_lr);
    const double min_lr = static_cast<double>(cfg_.min_lr);

    switch (cfg_.type) {
        case LRScheduleType::Constant:
            return cfg_.base_lr;

        case LRScheduleType::LinearWarmupDecay: {
            if (cfg_.warmup_steps > 0 && step < cfg_.warmup_steps) {
                return static_cast<float>(warmup_value(cfg_, step));
            }
            if (cfg_.total_steps <= cfg_.warmup_steps) {
                return cfg_.base_lr;
            }
            const double denom =
                static_cast<double>(cfg_.total_steps - cfg_.warmup_steps);
            const double elapsed = static_cast<double>(step - cfg_.warmup_steps);
            const double progress = clamp01(elapsed / denom);
            const double lr = min_lr + (base - min_lr) * (1.0 - progress);
            return static_cast<float>(clamp_to_range(lr, cfg_));
        }

        case LRScheduleType::Cosine: {
            if (cfg_.warmup_steps > 0 && step < cfg_.warmup_steps) {
                return static_cast<float>(warmup_value(cfg_, step));
            }
            if (cfg_.total_steps <= cfg_.warmup_steps) {
                return cfg_.base_lr;
            }
            const double denom =
                static_cast<double>(cfg_.total_steps - cfg_.warmup_steps);
            const double elapsed = static_cast<double>(step - cfg_.warmup_steps);
            const double progress = clamp01(elapsed / denom);
            const double lr = min_lr + 0.5 * (base - min_lr) * (1.0 + std::cos(kPi * progress));
            return static_cast<float>(clamp_to_range(lr, cfg_));
        }

        case LRScheduleType::CosineWarmRestarts: {
            if (cfg_.warmup_steps > 0 && step < cfg_.warmup_steps) {
                return static_cast<float>(warmup_value(cfg_, step));
            }
            const double td = static_cast<double>(step - cfg_.warmup_steps);
            const double p0 = static_cast<double>(cfg_.restart_period);
            const double mult = static_cast<double>(cfg_.restart_mult);
            double cycle_start = 0.0;
            double period = p0;
            if (mult <= 1.0 + 1.0e-12) {
                const double cycle = std::floor(td / p0);
                cycle_start = cycle * p0;
                period = p0;
            } else {
                uint32_t guard = 0;
                while (td >= cycle_start + period) {
                    cycle_start += period;
                    period *= mult;
                    if (!std::isfinite(period) || period <= 0.0) {
                        period = td - cycle_start + 1.0;
                        break;
                    }
                    if (++guard > 4096) {
                        break;
                    }
                }
            }
            double progress = 0.0;
            if (period > 0.0 && std::isfinite(period)) {
                progress = clamp01((td - cycle_start) / period);
            } else {
                progress = 1.0;
            }
            const double cmin = static_cast<double>(cfg_.cycle_min_lr);
            const double lr = cmin + 0.5 * (base - cmin) * (1.0 + std::cos(kPi * progress));
            return static_cast<float>(clamp_to_range(lr, cfg_));
        }

        case LRScheduleType::StepDecay: {
            if (cfg_.warmup_steps > 0 && step < cfg_.warmup_steps) {
                return static_cast<float>(warmup_value(cfg_, step));
            }
            const uint64_t elapsed = step - cfg_.warmup_steps;
            const uint64_t cycles = elapsed / cfg_.decay_steps;
            if (cfg_.decay_rate >= 1.0f) {
                return cfg_.base_lr;
            }
            if (cycles > 1000000ULL) {
                return static_cast<float>(clamp_to_range(min_lr, cfg_));
            }
            const double lr = base * std::pow(static_cast<double>(cfg_.decay_rate),
                                              static_cast<double>(cycles));
            return static_cast<float>(clamp_to_range(lr, cfg_));
        }

        case LRScheduleType::InverseSqrt: {
            if (cfg_.warmup_steps > 0 && step < cfg_.warmup_steps) {
                return static_cast<float>(warmup_value(cfg_, step));
            }
            const uint64_t elapsed = step - cfg_.warmup_steps;
            const double t = static_cast<double>(elapsed) + 1.0;
            const double lr = base * std::pow(t, -static_cast<double>(cfg_.power));
            return static_cast<float>(clamp_to_range(lr, cfg_));
        }
    }
    throw std::invalid_argument("schedule: unknown schedule type");
}

}  // namespace qwan::train
