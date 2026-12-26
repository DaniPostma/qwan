#include "precision.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>

namespace qwan::train::optim {

namespace {

uint32_t float_bits(float x) {
    uint32_t b = 0;
    std::memcpy(&b, &x, sizeof(b));
    return b;
}

float bits_float(uint32_t b) {
    float x = 0.0f;
    std::memcpy(&x, &b, sizeof(x));
    return x;
}

float round_low_precision(float value, LowPrecision precision, RoundMode mode,
                          SplitMix64* rng) {
    if (precision == LowPrecision::BF16) {
        return quantize_bf16(value, mode, rng);
    }
    return quantize_fp16(value, mode, rng);
}

}  // namespace

uint16_t float_to_bf16_bits(float value, RoundMode mode, SplitMix64* rng) {
    uint32_t bits = float_bits(value);
    const uint32_t exp = (bits >> 23) & 0xFFu;
    const uint32_t mant = bits & 0x7FFFFFu;
    if (exp == 0xFFu && mant != 0) {
        // NaN: preserve payload high bits, force quiet bit.
        uint16_t out = static_cast<uint16_t>(bits >> 16);
        out |= 0x0040u;
        return out;
    }
    if (mode == RoundMode::Truncate) {
        return static_cast<uint16_t>(bits >> 16);
    }
    if (mode == RoundMode::Stochastic) {
        const uint32_t r = rng ? static_cast<uint32_t>(rng->next_u64() & 0xFFFFu) : 0u;
        uint32_t rounded = bits + r;
        // Preserve NaN/Infinity behavior if addition overflows exponent.
        if ((rounded & 0x7F800000u) == 0x7F800000u && exp != 0xFFu) {
            return static_cast<uint16_t>((rounded & 0x80000000u) | 0x7F800000u) >> 16;
        }
        return static_cast<uint16_t>(rounded >> 16);
    }
    // Round to nearest even.
    const uint32_t lsb = (bits >> 16) & 1u;
    const uint32_t rounding_bias = 0x7FFFu + lsb;
    bits += rounding_bias;
    return static_cast<uint16_t>(bits >> 16);
}

float bf16_bits_to_float(uint16_t bits) {
    return bits_float(static_cast<uint32_t>(bits) << 16);
}

float quantize_bf16(float value, RoundMode mode, SplitMix64* rng) {
    if (!std::isfinite(static_cast<double>(value))) {
        return value;
    }
    return bf16_bits_to_float(float_to_bf16_bits(value, mode, rng));
}

void quantize_vector_bf16(std::vector<float>& values, RoundMode mode, SplitMix64* rng) {
    for (float& v : values) {
        v = quantize_bf16(v, mode, rng);
    }
}

uint16_t float_to_fp16_bits(float value, RoundMode mode, SplitMix64* rng) {
    const uint32_t bits = float_bits(value);
    const uint32_t sign = (bits >> 16) & 0x8000u;
    const uint32_t exp = (bits >> 23) & 0xFFu;
    uint32_t mant = bits & 0x7FFFFFu;

    if (exp == 0xFFu) {
        if (mant != 0) {
            uint16_t out = static_cast<uint16_t>(sign | 0x7E00u | (mant >> 13));
            if (out == (sign | 0x7E00u)) {
                out |= 1u;
            }
            return out;
        }
        return static_cast<uint16_t>(sign | 0x7C00u);
    }

    // Bias adjustment: float bias 127 -> half bias 15.
    const int32_t new_exp = static_cast<int32_t>(exp) - 127 + 15;
    if (exp == 0) {
        // Float subnormal is far below half minimum subnormal -> signed zero.
        return static_cast<uint16_t>(sign);
    }
    if (new_exp >= 31) {
        return static_cast<uint16_t>(sign | 0x7C00u);
    }

    if (new_exp <= 0) {
        // Subnormal half.
        const int32_t shift = 14 - new_exp;  // bits to shift mantissa (1..24)
        if (shift > 24) {
            return static_cast<uint16_t>(sign);
        }
        const uint32_t full_mant = mant | 0x800000u;  // implicit 1
        if (mode == RoundMode::Truncate) {
            const uint32_t m = full_mant >> shift;
            return static_cast<uint16_t>(sign | m);
        }
        if (mode == RoundMode::Stochastic) {
            const uint32_t r = rng ? static_cast<uint32_t>(rng->next_u64() & ((1u << shift) - 1u)) : 0u;
            const uint32_t m = (full_mant + r) >> shift;
            return static_cast<uint16_t>(sign | m);
        }
        // Nearest even.
        const uint32_t halved = full_mant >> shift;
        const uint32_t rem = full_mant & ((1u << shift) - 1u);
        const uint32_t halfway = 1u << (shift - 1);
        uint32_t m = halved;
        if (rem > halfway || (rem == halfway && (halved & 1u))) {
            ++m;
        }
        if (m >= 0x400u) {
            // Rounded up to smallest normal.
            return static_cast<uint16_t>(sign | 0x0400u);
        }
        return static_cast<uint16_t>(sign | m);
    }

    // Normal half: round mantissa from 23 to 10 bits.
    uint32_t half_mant = 0;
    if (mode == RoundMode::Truncate) {
        half_mant = mant >> 13;
    } else if (mode == RoundMode::Stochastic) {
        const uint32_t r = rng ? static_cast<uint32_t>(rng->next_u64() & 0x1FFFu) : 0u;
        half_mant = (mant + r) >> 13;
    } else {
        const uint32_t rem = mant & 0x1FFFu;
        half_mant = mant >> 13;
        if (rem > 0x1000u || (rem == 0x1000u && (half_mant & 1u))) {
            ++half_mant;
        }
    }
    uint32_t hexp = static_cast<uint32_t>(new_exp);
    if (half_mant >= 0x400u) {
        half_mant = 0;
        ++hexp;
        if (hexp >= 31) {
            // Round-to-nearest overflow boundary: values below 65520 round to
            // the maximum finite half (65504); larger values become infinity.
            if (mode != RoundMode::Stochastic && mode != RoundMode::Truncate &&
                std::fabs(value) < 65520.0f) {
                return static_cast<uint16_t>(sign | 0x7BFFu);
            }
            return static_cast<uint16_t>(sign | 0x7C00u);
        }
    }
    return static_cast<uint16_t>(sign | (hexp << 10) | (half_mant & 0x3FFu));
}

float fp16_bits_to_float(uint16_t bits) {
    const uint32_t sign = (static_cast<uint32_t>(bits) & 0x8000u) << 16;
    const uint32_t exp = (bits >> 10) & 0x1Fu;
    const uint32_t mant = bits & 0x3FFu;
    if (exp == 0) {
        if (mant == 0) {
            return bits_float(sign);
        }
        // Subnormal: normalize.
        uint32_t m = mant;
        int32_t e = -14;
        while ((m & 0x400u) == 0) {
            m <<= 1;
            --e;
        }
        m &= 0x3FFu;
        const uint32_t fexp = static_cast<uint32_t>(e + 127);
        return bits_float(sign | (fexp << 23) | (m << 13));
    }
    if (exp == 31) {
        if (mant == 0) {
            return bits_float(sign | 0x7F800000u);
        }
        return bits_float(sign | 0x7FC00000u | (mant << 13));
    }
    const uint32_t fexp = exp - 15 + 127;
    return bits_float(sign | (fexp << 23) | (mant << 13));
}

float quantize_fp16(float value, RoundMode mode, SplitMix64* rng) {
    if (!std::isfinite(static_cast<double>(value))) {
        return value;
    }
    return fp16_bits_to_float(float_to_fp16_bits(value, mode, rng));
}

void quantize_vector_fp16(std::vector<float>& values, RoundMode mode, SplitMix64* rng) {
    for (float& v : values) {
        v = quantize_fp16(v, mode, rng);
    }
}

void quantize_vector(std::vector<float>& values, LowPrecision precision, RoundMode mode,
                     SplitMix64* rng) {
    if (precision == LowPrecision::BF16) {
        quantize_vector_bf16(values, mode, rng);
    } else {
        quantize_vector_fp16(values, mode, rng);
    }
}

void pack_bf16(const std::vector<float>& in, std::vector<uint16_t>& out, RoundMode mode,
               SplitMix64* rng) {
    out.resize(in.size());
    for (std::size_t i = 0; i < in.size(); ++i) {
        out[i] = float_to_bf16_bits(in[i], mode, rng);
    }
}

void unpack_bf16(const std::vector<uint16_t>& in, std::vector<float>& out) {
    out.resize(in.size());
    for (std::size_t i = 0; i < in.size(); ++i) {
        out[i] = bf16_bits_to_float(in[i]);
    }
}

bool low_precision_matvec(const float* w, const float* x, float* y, std::size_t out_dim,
                          std::size_t in_dim, LowPrecision precision, RoundMode mode) {
    if (w == nullptr || x == nullptr || y == nullptr) {
        return false;
    }
    if (in_dim == 0 || out_dim == 0) {
        return true;
    }
    std::vector<float> xq(in_dim);
    for (std::size_t j = 0; j < in_dim; ++j) {
        xq[j] = round_low_precision(x[j], precision, mode, nullptr);
    }
    for (std::size_t i = 0; i < out_dim; ++i) {
        const float* row = w + i * in_dim;
        double acc = 0.0;
        for (std::size_t j = 0; j < in_dim; ++j) {
            const float wq = round_low_precision(row[j], precision, mode, nullptr);
            acc += static_cast<double>(wq) * static_cast<double>(xq[j]);
        }
        // FP32 accumulation semantics: final result stored as float32.
        const float yf = static_cast<float>(acc);
        if (!is_finite_f(yf)) {
            return false;
        }
        y[i] = yf;
    }
    return true;
}

bool validate_mixed_precision_config(const MixedPrecisionConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.compute != LowPrecision::BF16 && cfg.compute != LowPrecision::FP16) {
        return fail("mixed-precision: unknown compute precision");
    }
    if (cfg.round != RoundMode::NearestEven && cfg.round != RoundMode::Truncate &&
        cfg.round != RoundMode::Stochastic) {
        return fail("mixed-precision: unknown rounding mode");
    }
    if (!is_finite_f(cfg.initial_loss_scale) || cfg.initial_loss_scale <= 0.0f) {
        return fail("mixed-precision: initial_loss_scale must be finite and > 0");
    }
    if (!is_finite_f(cfg.min_loss_scale) || cfg.min_loss_scale <= 0.0f) {
        return fail("mixed-precision: min_loss_scale must be finite and > 0");
    }
    if (!is_finite_f(cfg.max_loss_scale) || cfg.max_loss_scale < cfg.min_loss_scale) {
        return fail("mixed-precision: max_loss_scale must be finite and >= min_loss_scale");
    }
    if (!is_finite_f(cfg.growth_factor) || cfg.growth_factor < 1.0f) {
        return fail("mixed-precision: growth_factor must be finite and >= 1");
    }
    if (!is_finite_f(cfg.backoff_factor) || cfg.backoff_factor <= 0.0f ||
        cfg.backoff_factor >= 1.0f) {
        return fail("mixed-precision: backoff_factor must be in (0, 1)");
    }
    if (cfg.growth_interval == 0) {
        return fail("mixed-precision: growth_interval must be >= 1");
    }
    if (error) {
        error->clear();
    }
    return true;
}

LossScaler::LossScaler(MixedPrecisionConfig config) : cfg_(config) {
    std::string err;
    if (!validate_mixed_precision_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    if (cfg_.initial_loss_scale < cfg_.min_loss_scale) {
        cfg_.initial_loss_scale = cfg_.min_loss_scale;
    }
    if (cfg_.initial_loss_scale > cfg_.max_loss_scale) {
        cfg_.initial_loss_scale = cfg_.max_loss_scale;
    }
    scale_ = cfg_.initial_loss_scale;
}

void LossScaler::reset(float scale) {
    if (scale < 0.0f) {
        scale_ = cfg_.initial_loss_scale;
    } else {
        scale_ = clamp_f(scale, cfg_.min_loss_scale, cfg_.max_loss_scale);
    }
    good_steps_ = 0;
    skipped_steps_ = 0;
    overflow_events_ = 0;
}

bool LossScaler::scale_loss(float loss, float* scaled_loss) const {
    if (scaled_loss == nullptr) {
        return false;
    }
    const double s = static_cast<double>(loss) * static_cast<double>(scale_);
    if (!is_finite_d(s)) {
        *scaled_loss = 0.0f;
        return false;
    }
    *scaled_loss = static_cast<float>(s);
    return true;
}

bool LossScaler::unscale_buffer(std::vector<float>& grads) const {
    const double inv = 1.0 / static_cast<double>(scale_);
    bool ok = true;
    for (float& g : grads) {
        if (!is_finite_f(g)) {
            ok = false;
            continue;
        }
        const double u = static_cast<double>(g) * inv;
        if (!is_finite_d(u)) {
            ok = false;
            g = g < 0.0f ? -std::numeric_limits<float>::max()
                         : std::numeric_limits<float>::max();
        } else {
            g = static_cast<float>(u);
        }
    }
    return ok;
}

uint64_t LossScaler::nonfinite_grads(const std::vector<Parameter>& params) const {
    uint64_t bad = 0;
    for (const Parameter& p : params) {
        for (float g : p.grad) {
            if (!is_finite_f(g)) {
                ++bad;
            }
        }
    }
    return bad;
}

bool LossScaler::unscale_grads(std::vector<Parameter>& params, bool* found_nonfinite) const {
    const double inv = 1.0 / static_cast<double>(scale_);
    bool ok = true;
    for (Parameter& p : params) {
        for (float& g : p.grad) {
            if (!is_finite_f(g)) {
                ok = false;
                continue;
            }
            const double u = static_cast<double>(g) * inv;
            if (!is_finite_d(u)) {
                ok = false;
                g = g < 0.0f ? -std::numeric_limits<float>::max()
                             : std::numeric_limits<float>::max();
            } else {
                g = static_cast<float>(u);
            }
        }
    }
    if (found_nonfinite) {
        *found_nonfinite = !ok;
    }
    return ok;
}

void LossScaler::update(bool found_nonfinite) {
    if (!cfg_.dynamic_loss_scaling) {
        if (found_nonfinite) {
            ++skipped_steps_;
        }
        return;
    }
    if (found_nonfinite) {
        ++overflow_events_;
        ++skipped_steps_;
        scale_ = static_cast<float>(
            std::max<double>(static_cast<double>(cfg_.min_loss_scale),
                             static_cast<double>(scale_) * cfg_.backoff_factor));
        good_steps_ = 0;
        return;
    }
    ++good_steps_;
    if (good_steps_ >= cfg_.growth_interval) {
        const double grown = static_cast<double>(scale_) * cfg_.growth_factor;
        if (is_finite_d(grown)) {
            scale_ = static_cast<float>(
                std::min<double>(static_cast<double>(cfg_.max_loss_scale), grown));
        } else {
            scale_ = cfg_.max_loss_scale;
        }
        good_steps_ = 0;
    }
}

MasterWeights::MasterWeights(const std::vector<Parameter>& params) { init_from(params); }

void MasterWeights::init_from(const std::vector<Parameter>& params) {
    master_.clear();
    master_.reserve(params.size());
    total_elements_ = 0;
    for (const Parameter& p : params) {
        Parameter m;
        m.name = p.name;
        m.values = p.values;
        m.grad.assign(p.values.size(), 0.0f);
        total_elements_ += static_cast<uint64_t>(p.values.size());
        master_.push_back(std::move(m));
    }
    initialized_ = true;
}

bool MasterWeights::sync_compute_from_master(std::vector<Parameter>& compute,
                                             LowPrecision precision, RoundMode mode,
                                             SplitMix64* rng) const {
    if (!initialized_ || compute.size() != master_.size()) {
        return false;
    }
    for (std::size_t i = 0; i < master_.size(); ++i) {
        const Parameter& m = master_[i];
        Parameter& c = compute[i];
        if (c.values.size() != m.values.size()) {
            return false;
        }
        for (std::size_t j = 0; j < m.values.size(); ++j) {
            const float v = m.values[j];
            if (!is_finite_f(v)) {
                return false;
            }
            c.values[j] = round_low_precision(v, precision, mode, rng);
        }
    }
    return true;
}

bool MasterWeights::sync_master_grads_from_compute(const std::vector<Parameter>& compute) {
    if (!initialized_ || compute.size() != master_.size()) {
        return false;
    }
    for (std::size_t i = 0; i < master_.size(); ++i) {
        const Parameter& c = compute[i];
        Parameter& m = master_[i];
        if (c.grad.size() != m.grad.size()) {
            return false;
        }
        m.grad = c.grad;
    }
    return true;
}

MixedPrecisionMemory estimate_mixed_precision_memory(uint64_t num_params,
                                                     bool compute_stored_low_precision,
                                                     uint32_t optimizer_state_tensors) {
    MixedPrecisionMemory m;
    m.master_bytes = num_params * sizeof(float);
    m.compute_bytes = num_params * (compute_stored_low_precision ? sizeof(uint16_t) : sizeof(float));
    // One gradient buffer plus optimizer state tensors, all float32.
    m.fp32_optimizer_state_bytes =
        num_params * sizeof(float) * (1ULL + static_cast<uint64_t>(optimizer_state_tensors));
    m.total_bytes = m.master_bytes + m.compute_bytes + m.fp32_optimizer_state_bytes;
    return m;
}

}  // namespace qwan::train::optim
