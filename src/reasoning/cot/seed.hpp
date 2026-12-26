// Deterministic PRNG for chain-of-thought branch/step seeds.
//
// The implementation is SplitMix64, matching src/train/types.hpp and requiring
// no standard-library distribution state, so a run replayed with the same
// request seed and mode produces the same branch seeds on every platform.
#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::cot {

uint64_t derive_seed(uint64_t base_seed, uint64_t stream_id);
uint64_t derive_request_seed(uint64_t base_seed, std::string_view prompt,
                             uint32_t mode_value, uint64_t request_seed = 0);

class DeterministicRng {
public:
    explicit DeterministicRng(uint64_t seed = 0) : state_(seed) {}

    void reseed(uint64_t seed) { state_ = seed; }
    uint64_t seed() const { return state_; }
    uint64_t state() const { return state_; }
    void set_state(uint64_t state) { state_ = state; }

    uint64_t next_u64();
    double next_double();
    uint64_t uniform_below(uint64_t bound);
    uint32_t uniform_u32(uint32_t bound);
    bool chance(double probability);
    uint64_t fork(uint64_t stream_id);

    // Deterministic choice from a non-empty vector.
    template <typename T>
    const T& pick(const std::vector<T>& values) {
        return values[static_cast<std::size_t>(uniform_below(values.size()))];
    }

private:
    uint64_t state_ = 0;
};

// Deterministic temperature + nucleus sampling over non-negative logits/weights.
// Returns an index into `scores`; ties resolve to the lowest index. `rng` is
// consumed exactly once. If all scores are zero the first index is returned.
uint32_t sample_deterministic(const std::vector<double>& scores, double temperature,
                              double top_p, DeterministicRng& rng);

}  // namespace qwan::reasoning::cot
