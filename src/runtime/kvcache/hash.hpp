#ifndef QWAN_RUNTIME_KVCACHE_HASH_HPP
#define QWAN_RUNTIME_KVCACHE_HASH_HPP

// Deterministic prefix-cache hashing.  Each logical block hash chains the
// parent block hash, block depth and exact token ids so two different token
// streams cannot alias at the same depth without colliding the 64-bit hash.

#include <cstddef>
#include <cstdint>

#include "types.hpp"

namespace qwan {
namespace runtime {
namespace kvcache {

std::uint64_t hash_prefix_block(std::uint64_t parent_hash,
                                std::uint32_t depth,
                                const std::int32_t* tokens,
                                std::size_t count,
                                std::uint64_t seed) noexcept;

std::uint64_t hash_prompt_chain(const std::int32_t* tokens,
                                std::size_t token_count,
                                std::uint32_t block_size,
                                std::uint64_t seed,
                                std::uint64_t* block_hashes_out,
                                std::size_t block_hash_capacity) noexcept;

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_KVCACHE_HASH_HPP
