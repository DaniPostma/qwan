#pragma once

#include "types.hpp"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace qwan::train::distill {

// Deterministic sampling utilities. All randomness uses SplitMix64 (no
// std::random distributions) so selections are reproducible per seed.

// Fisher-Yates permutation of [0, n).
std::vector<uint32_t> deterministic_permutation(std::size_t n, uint64_t seed);

// Samples min(count, total) distinct indices in [0, total), returned sorted
// ascending. Uses a partial deterministic Fisher-Yates over a sparse map so
// memory is O(count), independent of total.
std::vector<uint32_t> deterministic_select(std::size_t total, std::size_t count,
                                           uint64_t seed);

// Sorted descending top-k indices by value; ties broken by smaller index.
// k == 0 returns all indices sorted; k > n is clamped to n.
std::vector<uint32_t> top_k_indices(const float* values, std::size_t n,
                                    std::size_t k);

// Hash-based independent Bernoulli gate in [0, 1) for streaming trace sampling.
bool deterministic_gate(uint64_t key_a, uint64_t key_b, uint64_t seed,
                        double probability);

// Estimated serialized trace record size for budget accounting.
uint64_t estimate_trace_record_bytes(const TraceRecord& record);

}  // namespace qwan::train::distill
