#pragma once

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train {

// Self-contained flat float parameter. The training stack deliberately does
// not depend on a runtime tensor type so it can be used before A14 lands (and
// adapted to A14 tensors with a thin copy-view shim).
struct Parameter {
    std::string name;
    std::vector<float> values;
    std::vector<float> grad;

    Parameter() = default;

    Parameter(std::string param_name, std::size_t count)
        : name(std::move(param_name)), values(count, 0.0f), grad(count, 0.0f) {}

    Parameter(std::string param_name, std::vector<float> data)
        : name(std::move(param_name)), values(std::move(data)), grad(values.size(), 0.0f) {}

    std::size_t size() const { return values.size(); }
    bool empty() const { return values.empty(); }

    void zero_grad() { grad.assign(values.size(), 0.0f); }

    // Ensures grad has exactly values.size() elements. If grad is empty it is
    // resized to zeros; a non-empty mismatched gradient is an error.
    bool ensure_grad_sized() {
        if (grad.size() == values.size()) {
            return true;
        }
        if (!grad.empty()) {
            return false;
        }
        grad.assign(values.size(), 0.0f);
        return true;
    }
};

struct SparseGradient {
    std::vector<uint32_t> indices;
    std::vector<float> values;

    SparseGradient() = default;
    SparseGradient(std::vector<uint32_t> idx, std::vector<float> val)
        : indices(std::move(idx)), values(std::move(val)) {}

    bool empty() const { return indices.empty(); }
    std::size_t size() const { return indices.size(); }

    void clear() {
        indices.clear();
        values.clear();
    }
};

// Deterministic SplitMix64 generator plus distribution helpers. All training
// randomness (masking, shuffling, gradient noise) is driven from this so
// results do not depend on standard-library distribution implementations.
class SplitMix64 {
public:
    explicit SplitMix64(uint64_t seed = 0) : state_(seed) {}

    uint64_t next_u64() {
        uint64_t z = (state_ += 0x9E3779B97F4A7C15ULL);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }

    void reseed(uint64_t seed) { state_ = seed; }
    uint64_t state() const { return state_; }
    void set_state(uint64_t state) { state_ = state; }

    // Uniform in [0, 1).
    double next_double() {
        return static_cast<double>(next_u64() >> 11) *
               (1.0 / 9007199254740992.0);
    }

    // Unbiased uniform integer in [0, bound).
    uint64_t uniform_below(uint64_t bound) {
        if (bound <= 1) {
            return 0;
        }
        uint64_t threshold = (0ULL - bound) % bound;
        for (;;) {
            uint64_t r = next_u64();
            if (r >= threshold) {
                return r % bound;
            }
        }
    }

    uint32_t uniform_u32(uint32_t bound) {
        if (bound <= 1) {
            return 0;
        }
        return static_cast<uint32_t>(uniform_below(static_cast<uint64_t>(bound)));
    }

    // Standard normal draw via Box-Muller (one value per call; deterministic
    // consumption of two u64 draws, no cached spare).
    float next_gaussian() {
        const double pi = 3.14159265358979323846;
        double u1 = next_double();
        if (u1 < 1.0e-300) {
            u1 = 1.0e-300;
        }
        double u2 = next_double();
        double r = std::sqrt(-2.0 * std::log(u1));
        return static_cast<float>(r * std::cos(2.0 * pi * u2));
    }

    // Big-endian-free integer mixing helper for deriving sub-seeds.
    static uint64_t mix(uint64_t x) {
        x += 0x9E3779B97F4A7C15ULL;
        x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
        x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
        return x ^ (x >> 31);
    }

    static uint64_t mix(uint64_t a, uint64_t b) {
        return mix(a ^ mix(b + 0x9E3779B97F4A7C15ULL));
    }
};

}  // namespace qwan::train
