#include "seed.hpp"
#include "types.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan::reasoning::cot {

uint64_t derive_seed(uint64_t base_seed, uint64_t stream_id) {
    uint64_t z = base_seed ^ (stream_id * 0x9E3779B97F4A7C15ULL);
    z += 0x9E3779B97F4A7C15ULL;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

uint64_t derive_request_seed(uint64_t base_seed, std::string_view prompt,
                             uint32_t mode_value, uint64_t request_seed) {
    uint64_t h = fnv1a64(prompt);
    uint64_t seed = derive_seed(base_seed ^ request_seed, h);
    seed = derive_seed(seed, static_cast<uint64_t>(mode_value) + 0x51ULL);
    return seed;
}

uint64_t DeterministicRng::next_u64() {
    uint64_t z = (state_ += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

double DeterministicRng::next_double() {
    return static_cast<double>(next_u64() >> 11) * (1.0 / 9007199254740992.0);
}

uint64_t DeterministicRng::uniform_below(uint64_t bound) {
    if (bound <= 1) {
        return 0;
    }
    const uint64_t threshold = (0ULL - bound) % bound;
    for (;;) {
        uint64_t r = next_u64();
        if (r >= threshold) {
            return r % bound;
        }
    }
}

uint32_t DeterministicRng::uniform_u32(uint32_t bound) {
    if (bound <= 1) {
        return 0;
    }
    return static_cast<uint32_t>(uniform_below(static_cast<uint64_t>(bound)));
}

bool DeterministicRng::chance(double probability) {
    if (probability <= 0.0) {
        return false;
    }
    if (probability >= 1.0) {
        return true;
    }
    return next_double() < probability;
}

uint64_t DeterministicRng::fork(uint64_t stream_id) {
    return derive_seed(state_, stream_id);
}

uint32_t sample_deterministic(const std::vector<double>& scores, double temperature,
                              double top_p, DeterministicRng& rng) {
    if (scores.empty()) {
        return 0;
    }
    if (temperature <= 1.0e-9) {
        uint32_t best = 0;
        for (uint32_t i = 1; i < scores.size(); ++i) {
            if (scores[i] > scores[best]) {
                best = i;
            }
        }
        return best;
    }
    const double inv_temp = 1.0 / temperature;
    std::vector<double> scaled(scores.size(), 0.0);
    double max_score = -std::numeric_limits<double>::infinity();
    for (std::size_t i = 0; i < scores.size(); ++i) {
        double s = scores[i];
        if (!std::isfinite(s)) {
            s = std::isnan(s) ? 0.0 : (s > 0.0 ? 1.0e6 : -1.0e6);
        }
        scaled[i] = s;
        if (s > max_score) {
            max_score = s;
        }
    }
    std::vector<double> probs(scores.size(), 0.0);
    double total = 0.0;
    for (std::size_t i = 0; i < scores.size(); ++i) {
        double e = std::exp((scaled[i] - max_score) * inv_temp);
        if (!std::isfinite(e) || e < 0.0) {
            e = 0.0;
        }
        probs[i] = e;
        total += e;
    }
    if (!(total > 0.0) || !std::isfinite(total)) {
        return 0;
    }
    for (double& p : probs) {
        p /= total;
    }
    if (top_p < 1.0 && top_p > 0.0) {
        std::vector<uint32_t> order(scores.size());
        for (uint32_t i = 0; i < scores.size(); ++i) {
            order[i] = i;
        }
        std::stable_sort(order.begin(), order.end(), [&](uint32_t a, uint32_t b) {
            if (probs[a] != probs[b]) {
                return probs[a] > probs[b];
            }
            return a < b;
        });
        double cumulative = 0.0;
        std::vector<bool> keep(scores.size(), false);
        for (uint32_t idx : order) {
            keep[idx] = true;
            cumulative += probs[idx];
            if (cumulative >= top_p) {
                break;
            }
        }
        double kept_total = 0.0;
        for (std::size_t i = 0; i < probs.size(); ++i) {
            if (!keep[i]) {
                probs[i] = 0.0;
            } else {
                kept_total += probs[i];
            }
        }
        if (kept_total > 0.0) {
            for (double& p : probs) {
                p /= kept_total;
            }
        } else {
            return order.front();
        }
    }
    const double draw = rng.next_double();
    double acc = 0.0;
    for (uint32_t i = 0; i < probs.size(); ++i) {
        acc += probs[i];
        if (draw < acc || i + 1 == probs.size()) {
            return i;
        }
    }
    return 0;
}

}  // namespace qwan::reasoning::cot
