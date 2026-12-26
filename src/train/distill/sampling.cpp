#include "sampling.hpp"

#include <algorithm>
#include <cmath>
#include <unordered_map>

namespace qwan::train::distill {

std::vector<uint32_t> deterministic_permutation(std::size_t n, uint64_t seed) {
    std::vector<uint32_t> out(n);
    for (std::size_t i = 0; i < n; ++i) out[i] = static_cast<uint32_t>(i);
    SplitMix64 rng(seed);
    for (std::size_t i = n; i > 1; --i) {
        std::size_t j = static_cast<std::size_t>(rng.uniform_below(i));
        std::swap(out[i - 1], out[j]);
    }
    return out;
}

std::vector<uint32_t> deterministic_select(std::size_t total, std::size_t count,
                                           uint64_t seed) {
    std::vector<uint32_t> out;
    if (total == 0 || count == 0) return out;
    if (count >= total) {
        out.reserve(total);
        for (std::size_t i = 0; i < total; ++i) out.push_back(static_cast<uint32_t>(i));
        return out;
    }
    // Sparse partial Fisher-Yates. `swaps` maps positions that were altered to
    // their current value; untouched positions map to themselves.
    std::unordered_map<uint64_t, uint64_t> swaps;
    swaps.reserve(count * 2 + 1);
    SplitMix64 rng(seed);
    for (std::size_t i = 0; i < count; ++i) {
        std::size_t pos = i;
        std::size_t j = i + static_cast<std::size_t>(rng.uniform_below(total - i));
        auto it_i = swaps.find(pos);
        uint64_t vi = it_i == swaps.end() ? pos : it_i->second;
        auto it_j = swaps.find(j);
        uint64_t vj = it_j == swaps.end() ? j : it_j->second;
        swaps[pos] = vj;
        swaps[j] = vi;
        out.push_back(static_cast<uint32_t>(vj));
    }
    std::sort(out.begin(), out.end());
    return out;
}

std::vector<uint32_t> top_k_indices(const float* values, std::size_t n,
                                    std::size_t k) {
    std::vector<uint32_t> idx(n);
    for (std::size_t i = 0; i < n; ++i) idx[i] = static_cast<uint32_t>(i);
    std::size_t take = (k == 0 || k > n) ? n : k;
    auto cmp = [&](uint32_t a, uint32_t b) {
        float va = values[a];
        float vb = values[b];
        if (va != vb) return va > vb;
        return a < b;
    };
    std::partial_sort(idx.begin(), idx.begin() + static_cast<std::ptrdiff_t>(take),
                      idx.end(), cmp);
    idx.resize(take);
    return idx;
}

bool deterministic_gate(uint64_t key_a, uint64_t key_b, uint64_t seed,
                        double probability) {
    if (probability >= 1.0) return true;
    if (probability <= 0.0) return false;
    uint64_t h = SplitMix64::mix(key_a, SplitMix64::mix(key_b, seed));
    double u = static_cast<double>(h >> 11) * (1.0 / 9007199254740992.0);
    return u < probability;
}

uint64_t estimate_trace_record_bytes(const TraceRecord& record) {
    // uint64 sample_id, uint64 step, uint32 rows, uint32 vocab, counts and
    // flags (24 bytes) + arrays.
    uint64_t bytes = 40;
    bytes += static_cast<uint64_t>(record.input_ids.size()) * 4;
    bytes += static_cast<uint64_t>(record.labels.size()) * 4;
    bytes += static_cast<uint64_t>(record.valid_rows.size());
    bytes += static_cast<uint64_t>(record.teacher_logits.size()) * 4;
    for (const auto& f : record.teacher_features) {
        bytes += 12 + static_cast<uint64_t>(f.values.size()) * 4;
    }
    for (const auto& a : record.teacher_attentions) {
        bytes += 16 + static_cast<uint64_t>(a.values.size()) * 4;
    }
    return bytes;
}

}  // namespace qwan::train::distill
