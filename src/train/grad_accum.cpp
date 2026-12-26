#include "grad_accum.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace qwan::train {

namespace {
bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }
}  // namespace

bool validate_grad_accum_config(const GradAccumConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.accumulation_steps == 0) {
        return fail("grad_accum: accumulation_steps must be >= 1");
    }
    if (!finite_f(cfg.loss_scale) || cfg.loss_scale < 0.0f) {
        return fail("grad_accum: loss_scale must be finite and >= 0");
    }
    if (!finite_f(cfg.grad_noise_std) || cfg.grad_noise_std < 0.0f) {
        return fail("grad_accum: grad_noise_std must be finite and >= 0");
    }
    if (error) {
        error->clear();
    }
    return true;
}

GradAccumulator::GradAccumulator(GradAccumConfig config)
    : cfg_(config), rng_(config.seed) {
    std::string err;
    if (!validate_grad_accum_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
}

void GradAccumulator::set_config(const GradAccumConfig& cfg) {
    std::string err;
    if (!validate_grad_accum_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    const bool seed_changed = (cfg.seed != cfg_.seed);
    cfg_ = cfg;
    if (seed_changed) {
        rng_.reseed(cfg_.seed);
        noise_draws_ = 0;
    }
}

void GradAccumulator::bind(const std::vector<Parameter>& params) {
    std::vector<std::string> names;
    std::vector<uint64_t> sizes;
    names.reserve(params.size());
    sizes.reserve(params.size());
    for (const Parameter& p : params) {
        names.push_back(p.name);
        sizes.push_back(static_cast<uint64_t>(p.values.size()));
    }
    bind(names, sizes);
}

void GradAccumulator::bind(const std::vector<std::string>& names,
                           const std::vector<uint64_t>& sizes) {
    if (names.size() != sizes.size()) {
        throw std::invalid_argument("grad_accum: names/sizes mismatch on bind");
    }
    book_.clear();
    buffers_.clear();
    book_.reserve(names.size());
    buffers_.reserve(names.size());
    for (std::size_t i = 0; i < names.size(); ++i) {
        TensorGradBookkeeping b;
        b.name = names[i];
        b.size = sizes[i];
        book_.push_back(b);
        buffers_.emplace_back(static_cast<std::size_t>(sizes[i]), 0.0f);
    }
    micro_steps_ = 0;
    total_micro_steps_ = 0;
}

const TensorGradBookkeeping& GradAccumulator::bookkeeping(std::size_t index) const {
    if (index >= book_.size()) {
        throw std::out_of_range("grad_accum: tensor index out of range");
    }
    return book_[index];
}

const std::vector<float>& GradAccumulator::buffer(std::size_t index) const {
    if (index >= buffers_.size()) {
        throw std::out_of_range("grad_accum: tensor index out of range");
    }
    return buffers_[index];
}

void GradAccumulator::zero() {
    for (auto& buf : buffers_) {
        std::fill(buf.begin(), buf.end(), 0.0f);
    }
    for (TensorGradBookkeeping& b : book_) {
        b.accumulate_calls = 0;
        b.last_step_calls = 0;
        b.last_l2_norm = 0.0;
        b.last_max_abs = 0.0;
        b.touched = false;
    }
    micro_steps_ = 0;
}

void GradAccumulator::reset() {
    zero();
    total_micro_steps_ = 0;
    noise_draws_ = 0;
    rng_.reseed(cfg_.seed);
}

void GradAccumulator::accumulate(std::size_t tensor_index, const float* grad,
                                 std::size_t count, float scale) {
    if (tensor_index >= buffers_.size()) {
        throw std::out_of_range("grad_accum: tensor index out of range");
    }
    if (count != book_[tensor_index].size) {
        throw std::invalid_argument("grad_accum: gradient size mismatch");
    }
    if (count > 0 && grad == nullptr) {
        throw std::invalid_argument("grad_accum: null gradient pointer");
    }
    if (!finite_f(scale)) {
        throw std::invalid_argument("grad_accum: non-finite accumulation scale");
    }
    const float mult = scale * cfg_.loss_scale;
    std::vector<float>& buf = buffers_[tensor_index];
    for (std::size_t j = 0; j < count; ++j) {
        buf[j] += grad[j] * mult;
    }
    TensorGradBookkeeping& b = book_[tensor_index];
    b.accumulate_calls += 1;
    b.total_accumulate_calls += 1;
    b.touched = true;
}

void GradAccumulator::accumulate(std::size_t tensor_index, const std::vector<float>& grad,
                                 float scale) {
    accumulate(tensor_index, grad.data(), grad.size(), scale);
}

void GradAccumulator::ensure_bound(const std::vector<Parameter>& params) {
    if (buffers_.empty() && !params.empty()) {
        bind(params);
    }
}

void GradAccumulator::validate_params(const std::vector<Parameter>& params) const {
    if (params.size() != buffers_.size()) {
        throw std::invalid_argument("grad_accum: parameter count does not match bound tensors");
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        if (params[i].values.size() != book_[i].size) {
            throw std::invalid_argument("grad_accum: parameter size does not match bound tensor");
        }
        if (!book_[i].name.empty() && !params[i].name.empty() &&
            book_[i].name != params[i].name) {
            throw std::invalid_argument("grad_accum: parameter name does not match bound tensor");
        }
        if (params[i].grad.size() != params[i].values.size()) {
            throw std::invalid_argument("grad_accum: parameter gradient size mismatch");
        }
    }
}

void GradAccumulator::accumulate_all(const std::vector<Parameter>& params, float scale) {
    ensure_bound(params);
    validate_params(params);
    for (std::size_t i = 0; i < params.size(); ++i) {
        accumulate(i, params[i].grad.data(), params[i].grad.size(), scale);
    }
    end_microbatch();
}

void GradAccumulator::end_microbatch() {
    ++micro_steps_;
    ++total_micro_steps_;
}

bool GradAccumulator::finalize(std::vector<Parameter>& params, bool force) {
    ensure_bound(params);
    validate_params(params);
    if (micro_steps_ == 0) {
        return false;
    }
    const bool boundary = micro_steps_ >= cfg_.accumulation_steps;
    if (!boundary && !force) {
        return false;
    }
    const double denom = cfg_.average ? (1.0 / static_cast<double>(micro_steps_)) : 1.0;
    const double noise = static_cast<double>(cfg_.grad_noise_std);
    for (std::size_t i = 0; i < params.size(); ++i) {
        Parameter& p = params[i];
        std::vector<float>& buf = buffers_[i];
        double sum_sq = 0.0;
        double max_abs = 0.0;
        for (std::size_t j = 0; j < buf.size(); ++j) {
            double v = static_cast<double>(buf[j]) * denom;
            if (noise > 0.0) {
                v += static_cast<double>(rng_.next_gaussian()) * noise;
                ++noise_draws_;
            }
            const float gf = static_cast<float>(v);
            p.grad[j] = gf;
            const double gd = static_cast<double>(gf);
            sum_sq += gd * gd;
            const double ad = (gd < 0.0) ? -gd : gd;
            if (ad > max_abs) {
                max_abs = ad;
            }
            buf[j] = 0.0f;
        }
        TensorGradBookkeeping& b = book_[i];
        b.last_step_calls = b.accumulate_calls;
        b.accumulate_calls = 0;
        b.last_l2_norm = std::sqrt(sum_sq);
        b.last_max_abs = max_abs;
        b.touched = false;
    }
    micro_steps_ = 0;
    return true;
}

}  // namespace qwan::train
