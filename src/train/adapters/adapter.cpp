#include "adapter.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <utility>

namespace qwan {
namespace train {
namespace adapters {

namespace {

bool set_err(std::string* error, const std::string& msg) {
    if (error) *error = msg;
    return false;
}

bool checked_mul_u64(uint64_t a, uint64_t b, uint64_t& out) {
    if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) return false;
    out = a * b;
    return true;
}

bool finite_f(float v) {
    return std::isfinite(static_cast<double>(v)) != 0;
}

uint64_t hash_name(const std::string& s) {
    uint64_t h = 1469598103934665603ULL;
    for (unsigned char c : s) {
        h ^= static_cast<uint64_t>(c);
        h *= 1099511628211ULL;
    }
    return h;
}

}  // namespace

Adapter::Adapter(AdapterMetadata metadata, uint32_t rank, float alpha,
                 float dropout) {
    std::string err;
    configure(std::move(metadata), rank, alpha, dropout, &err);
}

bool Adapter::configure(AdapterMetadata metadata, uint32_t rank, float alpha,
                        float dropout, std::string* error) {
    if (!validate_metadata(metadata, error)) return false;
    if (rank == 0) return set_err(error, "adapter: rank must be >= 1");
    if (!finite_f(alpha) || alpha <= 0.0f) {
        return set_err(error, "adapter: alpha must be finite and > 0");
    }
    if (!finite_f(dropout) || dropout < 0.0f || dropout >= 1.0f) {
        return set_err(error, "adapter: dropout must be in [0, 1)");
    }
    const float scale = alpha / static_cast<float>(rank);
    if (!finite_f(scale)) {
        return set_err(error, "adapter: alpha/rank is not finite");
    }
    metadata_ = std::move(metadata);
    kind_ = AdapterKind::LoRA;
    rank_ = rank;
    alpha_ = alpha;
    scale_ = scale;
    dropout_ = dropout;
    enabled_ = true;
    adapter_id_ = 0;
    targets_.clear();
    if (error) error->clear();
    return true;
}

int Adapter::find_target(const std::string& module) const {
    for (std::size_t i = 0; i < targets_.size(); ++i) {
        if (targets_[i].module == module) return static_cast<int>(i);
    }
    return -1;
}

const AdapterTarget* Adapter::find_target_ptr(const std::string& module) const {
    const int idx = find_target(module);
    return idx < 0 ? nullptr : &targets_[static_cast<std::size_t>(idx)];
}

AdapterTarget* Adapter::find_target_ptr(const std::string& module) {
    const int idx = find_target(module);
    return idx < 0 ? nullptr : &targets_[static_cast<std::size_t>(idx)];
}

bool Adapter::init_one_target(AdapterTarget& t, const AdapterInitConfig& cfg,
                              uint64_t seed, std::string* error) {
    if (!finite_f(cfg.gain) || cfg.gain <= 0.0f) {
        return set_err(error, "adapter: init gain must be finite and > 0");
    }
    uint64_t a_elems = 0, b_elems = 0;
    if (!checked_mul_u64(rank_, t.in_features, a_elems) ||
        !checked_mul_u64(rank_, t.out_features, b_elems)) {
        return set_err(error, "adapter: target parameter count overflow");
    }
    if (a_elems > (1ULL << 31) || b_elems > (1ULL << 31)) {
        return set_err(error, "adapter: target parameter count exceeds limit");
    }
    t.a.assign(static_cast<std::size_t>(a_elems), 0.0f);
    t.b.assign(static_cast<std::size_t>(b_elems), 0.0f);
    t.grad_a.assign(static_cast<std::size_t>(a_elems), 0.0f);
    t.grad_b.assign(static_cast<std::size_t>(b_elems), 0.0f);

    SplitMix64 rng(SplitMix64::mix(seed, hash_name(t.module)));
    const double fan_in_a = static_cast<double>(t.in_features);
    const double std_a =
        static_cast<double>(cfg.gain) / std::sqrt(fan_in_a > 0.0 ? fan_in_a : 1.0);
    if (cfg.scheme == AdapterInitScheme::KaimingNormal) {
        for (float& v : t.a) {
            v = static_cast<float>(std_a * static_cast<double>(rng.next_gaussian()));
        }
    } else {
        const double bound = std::sqrt(3.0) * std_a;
        for (float& v : t.a) {
            const double u = 2.0 * rng.next_double() - 1.0;
            v = static_cast<float>(u * bound);
        }
    }

    if (cfg.zero_b) {
        // B stays at zero so the initial adapter delta is exactly zero.
    } else {
        const double fan_in_b = static_cast<double>(rank_);
        const double std_b =
            static_cast<double>(cfg.gain) /
            std::sqrt(fan_in_b > 0.0 ? fan_in_b : 1.0);
        for (float& v : t.b) {
            v = static_cast<float>(std_b * static_cast<double>(rng.next_gaussian()));
        }
    }
    return true;
}

bool Adapter::add_target(const AdapterTargetSpec& spec, const AdapterInitConfig& cfg,
                         std::string* error) {
    if (spec.module.empty()) {
        return set_err(error, "adapter: target module name must be non-empty");
    }
    if (spec.in_features == 0 || spec.out_features == 0) {
        return set_err(error, "adapter: target dimensions must be >= 1");
    }
    if (find_target(spec.module) >= 0) {
        return set_err(error, "adapter: duplicate target module '" + spec.module + "'");
    }
    if (rank_ == 0) {
        return set_err(error, "adapter: configure() must be called before add_target");
    }
    AdapterTarget t;
    t.module = spec.module;
    t.in_features = spec.in_features;
    t.out_features = spec.out_features;
    if (!init_one_target(t, cfg, cfg.seed, error)) return false;
    targets_.push_back(std::move(t));
    if (error) error->clear();
    return true;
}

bool Adapter::initialize_parameters(const AdapterInitConfig& cfg,
                                    std::string* error) {
    if (rank_ == 0) {
        return set_err(error, "adapter: rank must be configured before init");
    }
    for (AdapterTarget& t : targets_) {
        if (!init_one_target(t, cfg, cfg.seed, error)) return false;
    }
    if (error) error->clear();
    return true;
}

bool Adapter::validate(std::string* error) const {
    if (!validate_metadata(metadata_, error)) return false;
    if (kind_ != AdapterKind::LoRA) {
        return set_err(error, "adapter: unsupported adapter kind");
    }
    if (rank_ == 0) return set_err(error, "adapter: rank must be >= 1");
    if (!finite_f(alpha_) || alpha_ <= 0.0f) {
        return set_err(error, "adapter: alpha must be finite and > 0");
    }
    if (!finite_f(scale_) || scale_ <= 0.0f) {
        return set_err(error, "adapter: scale must be finite and > 0");
    }
    if (!finite_f(dropout_) || dropout_ < 0.0f || dropout_ >= 1.0f) {
        return set_err(error, "adapter: dropout must be in [0, 1)");
    }
    for (std::size_t ti = 0; ti < targets_.size(); ++ti) {
        const AdapterTarget& t = targets_[ti];
        if (t.module.empty()) return set_err(error, "adapter: empty target module");
        if (t.in_features == 0 || t.out_features == 0) {
            return set_err(error, "adapter: target dimensions must be >= 1");
        }
        for (std::size_t j = 0; j < ti; ++j) {
            if (targets_[j].module == t.module) {
                return set_err(error, "adapter: duplicate target module '" +
                                          t.module + "'");
            }
        }
        uint64_t a_elems = 0, b_elems = 0;
        if (!checked_mul_u64(rank_, t.in_features, a_elems) ||
            !checked_mul_u64(rank_, t.out_features, b_elems)) {
            return set_err(error, "adapter: target parameter count overflow");
        }
        if (t.a.size() != a_elems || t.b.size() != b_elems ||
            t.grad_a.size() != a_elems || t.grad_b.size() != b_elems) {
            return set_err(error, "adapter: target parameter buffer size mismatch");
        }
        for (float v : t.a) {
            if (!finite_f(v)) {
                return set_err(error, "adapter: non-finite value in A of '" +
                                          t.module + "'");
            }
        }
        for (float v : t.b) {
            if (!finite_f(v)) {
                return set_err(error, "adapter: non-finite value in B of '" +
                                          t.module + "'");
            }
        }
    }
    if (error) error->clear();
    return true;
}

bool Adapter::set_metadata(const AdapterMetadata& meta, std::string* error) {
    if (!validate_metadata(meta, error)) return false;
    metadata_ = meta;
    if (error) error->clear();
    return true;
}

void Adapter::zero_grad() {
    for (AdapterTarget& t : targets_) {
        std::fill(t.grad_a.begin(), t.grad_a.end(), 0.0f);
        std::fill(t.grad_b.begin(), t.grad_b.end(), 0.0f);
    }
}

bool Adapter::check_target_index(std::size_t index, std::string* error) const {
    if (index >= targets_.size()) {
        return set_err(error, "adapter: target index out of range");
    }
    const AdapterTarget& t = targets_[index];
    uint64_t a_elems = 0, b_elems = 0;
    if (!checked_mul_u64(rank_, t.in_features, a_elems) ||
        !checked_mul_u64(rank_, t.out_features, b_elems) ||
        t.a.size() != a_elems || t.b.size() != b_elems ||
        t.grad_a.size() != a_elems || t.grad_b.size() != b_elems) {
        return set_err(error, "adapter: target buffer size mismatch");
    }
    return true;
}

bool Adapter::forward_delta(std::size_t target_index, const float* x, uint64_t rows,
                            float* out, bool accumulate, std::string* error) const {
    if (!check_target_index(target_index, error)) return false;
    const AdapterTarget& t = targets_[target_index];
    const uint64_t r = rank_;
    const uint64_t in = t.in_features;
    const uint64_t outdim = t.out_features;
    if (rows == 0) return true;
    if (x == nullptr || out == nullptr) {
        return set_err(error, "adapter: null x/out in forward_delta");
    }
    if (rows > std::numeric_limits<uint64_t>::max() / outdim ||
        rows > std::numeric_limits<uint64_t>::max() / in) {
        return set_err(error, "adapter: forward_delta size overflow");
    }
    std::vector<float> z(static_cast<std::size_t>(rows * r), 0.0f);
    for (uint64_t m = 0; m < rows; ++m) {
        for (uint64_t k = 0; k < r; ++k) {
            double acc = 0.0;
            for (uint64_t i = 0; i < in; ++i) {
                acc += static_cast<double>(x[m * in + i]) *
                       static_cast<double>(t.a[k * in + i]);
            }
            z[m * r + k] = static_cast<float>(acc);
        }
    }
    for (uint64_t m = 0; m < rows; ++m) {
        for (uint64_t o = 0; o < outdim; ++o) {
            double acc = 0.0;
            for (uint64_t k = 0; k < r; ++k) {
                acc += static_cast<double>(z[m * r + k]) *
                       static_cast<double>(t.b[o * r + k]);
            }
            const float val = static_cast<float>(static_cast<double>(scale_) * acc);
            if (accumulate) {
                out[m * outdim + o] += val;
            } else {
                out[m * outdim + o] = val;
            }
        }
    }
    if (error) error->clear();
    return true;
}

bool Adapter::forward_delta(const std::string& module, const float* x, uint64_t rows,
                            float* out, bool accumulate,
                            std::string* error) const {
    const int idx = find_target(module);
    if (idx < 0) {
        return set_err(error, "adapter: module '" + module + "' not found");
    }
    return forward_delta(static_cast<std::size_t>(idx), x, rows, out, accumulate,
                         error);
}

bool Adapter::backward_target(std::size_t target_index, const float* x, uint64_t rows,
                              const float* grad_y, float* grad_x,
                              float output_weight, std::string* error) {
    if (!check_target_index(target_index, error)) return false;
    AdapterTarget& t = targets_[target_index];
    const uint64_t r = rank_;
    const uint64_t in = t.in_features;
    const uint64_t outdim = t.out_features;
    if (rows == 0) return true;
    if (x == nullptr || grad_y == nullptr) {
        return set_err(error, "adapter: null x/grad_y in backward_target");
    }
    if (!finite_f(output_weight)) {
        return set_err(error, "adapter: non-finite output_weight in backward");
    }
    if (rows > std::numeric_limits<uint64_t>::max() / in ||
        rows > std::numeric_limits<uint64_t>::max() / outdim ||
        rows > std::numeric_limits<uint64_t>::max() / r) {
        return set_err(error, "adapter: backward_target size overflow");
    }
    std::vector<float> z(static_cast<std::size_t>(rows * r), 0.0f);
    for (uint64_t m = 0; m < rows; ++m) {
        for (uint64_t k = 0; k < r; ++k) {
            double acc = 0.0;
            for (uint64_t i = 0; i < in; ++i) {
                acc += static_cast<double>(x[m * in + i]) *
                       static_cast<double>(t.a[k * in + i]);
            }
            z[m * r + k] = static_cast<float>(acc);
        }
    }
    const double c = static_cast<double>(output_weight) * static_cast<double>(scale_);
    // dB[o,k] += c * sum_m grad_y[m,o] * z[m,k]
    for (uint64_t o = 0; o < outdim; ++o) {
        for (uint64_t k = 0; k < r; ++k) {
            double acc = 0.0;
            for (uint64_t m = 0; m < rows; ++m) {
                acc += static_cast<double>(grad_y[m * outdim + o]) *
                       static_cast<double>(z[m * r + k]);
            }
            t.grad_b[o * r + k] += static_cast<float>(c * acc);
        }
    }
    // dz[m,k] = c * sum_o grad_y[m,o] * B[o,k]
    std::vector<float> dz(static_cast<std::size_t>(rows * r), 0.0f);
    for (uint64_t m = 0; m < rows; ++m) {
        for (uint64_t k = 0; k < r; ++k) {
            double acc = 0.0;
            for (uint64_t o = 0; o < outdim; ++o) {
                acc += static_cast<double>(grad_y[m * outdim + o]) *
                       static_cast<double>(t.b[o * r + k]);
            }
            dz[m * r + k] = static_cast<float>(c * acc);
        }
    }
    // dA[k,i] += sum_m dz[m,k] * x[m,i]
    for (uint64_t k = 0; k < r; ++k) {
        for (uint64_t i = 0; i < in; ++i) {
            double acc = 0.0;
            for (uint64_t m = 0; m < rows; ++m) {
                acc += static_cast<double>(dz[m * r + k]) *
                       static_cast<double>(x[m * in + i]);
            }
            t.grad_a[k * in + i] += static_cast<float>(acc);
        }
    }
    if (grad_x != nullptr) {
        // grad_x[m,i] += sum_k dz[m,k] * A[k,i]
        for (uint64_t m = 0; m < rows; ++m) {
            for (uint64_t i = 0; i < in; ++i) {
                double acc = 0.0;
                for (uint64_t k = 0; k < r; ++k) {
                    acc += static_cast<double>(dz[m * r + k]) *
                           static_cast<double>(t.a[k * in + i]);
                }
                grad_x[m * in + i] += static_cast<float>(acc);
            }
        }
    }
    if (error) error->clear();
    return true;
}

uint64_t Adapter::parameter_count() const {
    uint64_t total = 0;
    for (const AdapterTarget& t : targets_) {
        total += static_cast<uint64_t>(t.a.size()) +
                 static_cast<uint64_t>(t.b.size());
    }
    return total;
}

AdapterMemoryUsage Adapter::memory_usage(uint64_t extra_scratch) const {
    AdapterMemoryUsage m;
    const uint64_t params = parameter_count();
    m.parameter_bytes = params * sizeof(float);
    m.gradient_bytes = params * sizeof(float);
    m.metadata_bytes = metadata_.name.size() + metadata_.description.size() +
                       metadata_.base_model.size() + metadata_.dataset.size();
    for (const std::string& tag : metadata_.tags) m.metadata_bytes += tag.size();
    for (const AdapterTarget& t : targets_) m.metadata_bytes += t.module.size();
    m.descriptor_bytes =
        kAdapterDescBytes +
        static_cast<uint64_t>(targets_.size()) * kTargetDescBytes;
    m.scratch_bytes = extra_scratch;
    return m;
}

std::vector<Parameter> Adapter::export_parameters() const {
    std::vector<Parameter> out;
    out.reserve(targets_.size() * 2);
    for (const AdapterTarget& t : targets_) {
        const std::string prefix =
            "adapter." + metadata_.name + "." + t.module + ".";
        out.emplace_back(prefix + "A", t.a);
        out.emplace_back(prefix + "B", t.b);
    }
    return out;
}

bool Adapter::import_parameters(const std::vector<Parameter>& params,
                                std::string* error) {
    if (params.size() != targets_.size() * 2) {
        return set_err(error, "adapter: parameter list size mismatch");
    }
    std::map<std::string, const Parameter*> by_name;
    for (const Parameter& p : params) {
        if (!by_name.emplace(p.name, &p).second) {
            return set_err(error, "adapter: duplicate parameter name '" + p.name + "'");
        }
    }
    for (AdapterTarget& t : targets_) {
        const std::string prefix =
            "adapter." + metadata_.name + "." + t.module + ".";
        auto ita = by_name.find(prefix + "A");
        auto itb = by_name.find(prefix + "B");
        if (ita == by_name.end() || itb == by_name.end()) {
            return set_err(error, "adapter: missing parameters for target '" +
                                      t.module + "'");
        }
        if (ita->second->values.size() != t.a.size() ||
            itb->second->values.size() != t.b.size()) {
            return set_err(error, "adapter: parameter size mismatch for target '" +
                                      t.module + "'");
        }
        for (float v : ita->second->values) {
            if (!finite_f(v)) {
                return set_err(error, "adapter: non-finite value in imported A");
            }
        }
        for (float v : itb->second->values) {
            if (!finite_f(v)) {
                return set_err(error, "adapter: non-finite value in imported B");
            }
        }
        t.a = ita->second->values;
        t.b = itb->second->values;
        t.grad_a.assign(t.a.size(), 0.0f);
        t.grad_b.assign(t.b.size(), 0.0f);
    }
    if (error) error->clear();
    return true;
}

}  // namespace adapters
}  // namespace train
}  // namespace qwan
