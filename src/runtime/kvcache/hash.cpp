#include "hash.hpp"

namespace qwan {
namespace runtime {
namespace kvcache {

namespace {

inline std::uint64_t mix64(std::uint64_t x) noexcept {
    x ^= x >> 30;
    x *= 0xBF58476D1CE4E5B9ull;
    x ^= x >> 27;
    x *= 0x94D049BB133111EBull;
    x ^= x >> 31;
    return x;
}

}  // namespace

std::uint64_t hash_prefix_block(std::uint64_t parent_hash,
                                std::uint32_t depth,
                                const std::int32_t* tokens,
                                std::size_t count,
                                std::uint64_t seed) noexcept {
    // FNV-1a 64 over structured fields, then a final avalanche.
    std::uint64_t h = 1469598103934665603ull;
    const auto feed_u64 = [&h](std::uint64_t v) {
        for (int i = 0; i < 8; ++i) {
            h ^= (v >> (8 * i)) & 0xFFull;
            h *= 1099511628211ull;
        }
    };
    const auto feed_u32 = [&h](std::uint32_t v) {
        for (int i = 0; i < 4; ++i) {
            h ^= (v >> (8 * i)) & 0xFFull;
            h *= 1099511628211ull;
        }
    };
    feed_u64(seed);
    feed_u64(parent_hash);
    feed_u32(depth);
    feed_u32(static_cast<std::uint32_t>(count));
    for (std::size_t i = 0; i < count; ++i) {
        feed_u32(static_cast<std::uint32_t>(tokens[i]));
    }
    return mix64(h);
}

std::uint64_t hash_prompt_chain(const std::int32_t* tokens,
                                std::size_t token_count,
                                std::uint32_t block_size,
                                std::uint64_t seed,
                                std::uint64_t* block_hashes_out,
                                std::size_t block_hash_capacity) noexcept {
    if (tokens == nullptr || block_size == 0 || token_count == 0) {
        return 0;
    }
    const std::size_t full_blocks = token_count / block_size;
    std::uint64_t parent = seed;
    std::uint64_t last = parent;
    const std::size_t n = full_blocks < block_hash_capacity
                              ? full_blocks
                              : block_hash_capacity;
    for (std::size_t b = 0; b < n; ++b) {
        last = hash_prefix_block(parent, static_cast<std::uint32_t>(b),
                                 tokens + b * block_size, block_size, seed);
        if (block_hashes_out != nullptr) block_hashes_out[b] = last;
        parent = last;
    }
    return last;
}

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan
