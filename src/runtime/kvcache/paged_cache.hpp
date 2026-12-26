#ifndef QWAN_RUNTIME_KVCACHE_PAGED_CACHE_HPP
#define QWAN_RUNTIME_KVCACHE_PAGED_CACHE_HPP

// Paged KV cache engine with a physical page pool, per-sequence block tables,
// copy-on-write forked sequences, prefix sharing via chained token hashes,
// compressed pages (f32/f16/int8/int4 + optional low-rank), and configurable
// LRU/LFU/attention-aware eviction.

#include <cstddef>
#include <cstdint>
#include <functional>
#include <unordered_map>
#include <vector>

#include "compression.hpp"
#include "eviction.hpp"
#include "hash.hpp"
#include "types.hpp"

namespace qwan {
namespace runtime {
namespace kvcache {

struct KvQbinSections;  // defined in serialization.hpp

class PagedKvCache {
public:
    PagedKvCache() = default;

    Status initialize(const KvCacheConfig& cfg);
    bool initialized() const noexcept { return initialized_; }
    const KvCacheConfig& config() const noexcept { return cfg_; }
    const BlockLayout& layout() const noexcept { return codec_.layout(); }

    // Sequence lifecycle.  Sequence handles are owned by the cache; returned
    // pointers remain valid until release_sequence/reset.
    Status create_sequence(std::uint64_t sequence_id, Sequence& out);
    Status fork_sequence(std::uint64_t parent_id, std::uint64_t child_id,
                         Sequence& out);
    Status release_sequence(std::uint64_t sequence_id);
    const Sequence* find_sequence(std::uint64_t sequence_id) const noexcept;
    Sequence* find_sequence(std::uint64_t sequence_id) noexcept;
    std::vector<std::uint64_t> sequence_ids() const;

    // Matches the longest full-block prefix of `prompt_tokens` in the prefix
    // cache, appending shared blocks to an empty sequence.  On return
    // `matched_tokens` is a multiple of block_size.
    Status match_prefix(std::uint64_t sequence_id,
                        const std::vector<std::int32_t>& prompt_tokens,
                        std::uint64_t& matched_tokens);

    // Appends one token with its KV slices laid out [num_layers][kv_heads]
    // [head_dim].  Handles COW on forked/cached pages and registers completed
    // blocks in the prefix cache.
    Status append_token(std::uint64_t sequence_id, std::int32_t token_id,
                        const float* keys, const float* values);

    // Truncates logical token history to new_length (rollback/speculative
    // rejection).  Released blocks are decref'd; prefix cache entries survive
    // while unreferenced.
    Status truncate_sequence(std::uint64_t sequence_id,
                             std::uint32_t new_length);

    // Reads a token's KV back as [num_layers][kv_heads][head_dim] float32.
    Status read_token(std::uint64_t sequence_id, std::uint32_t position,
                      float* keys_out, float* values_out) const;

    // Page metadata helpers.
    BlockId block_for_token(const Sequence& seq,
                            std::uint32_t position) const noexcept;
    std::uint32_t block_filled(BlockId block) const noexcept;
    std::uint32_t block_ref_count(BlockId block) const noexcept;
    bool block_is_cached(BlockId block) const noexcept;

    // Attention-aware eviction hooks.  record_attention updates the page's EMA
    // and invokes the optional hook callback (block id, observed score).
    Status record_attention(BlockId block, float score);
    Status record_attention(const std::vector<BlockId>& blocks,
                            const float* scores, std::size_t count);
    void set_attention_hook(std::function<void(BlockId, float)> hook);

    KvCacheStats stats() const;
    Status reset();

private:
    struct PhysicalBlock {
        bool in_use = false;
        bool cached = false;
        bool has_prefix = false;
        PrefixKey prefix_key;
        std::uint32_t ref_count = 0;
        std::uint32_t filled = 0;
        std::uint64_t last_access = 0;
        std::uint64_t frequency = 0;
        float attention_score = 0.0f;
        std::vector<std::uint8_t> encoded;  // size == layout.block_bytes
        std::vector<float> staging;         // low-rank in-progress raw tokens
    };

    bool valid_block(BlockId id) const noexcept;
    void touch(PhysicalBlock& pb) noexcept;
    Status allocate_block(BlockId& out);
    bool evict_one(BlockId& out);
    void free_block(BlockId id);
    void decrement_ref(BlockId id);
    void reset_block(PhysicalBlock& pb, bool zero_storage);
    Status copy_block_for_append(const PhysicalBlock& src, BlockId src_id,
                                 std::uint32_t keep_tokens, BlockId& out);
    Status register_full_block(Sequence& seq, std::uint32_t block_idx);

    bool initialized_ = false;
    KvCacheConfig cfg_;
    BlockCodec codec_;
    std::vector<PhysicalBlock> blocks_;
    std::vector<BlockId> free_list_;
    std::unordered_map<PrefixKey, BlockId, PrefixKeyHash> prefix_cache_;
    std::unordered_map<std::uint64_t, Sequence> sequences_;
    std::uint64_t access_clock_ = 0;
    std::uint64_t allocations_ = 0;
    std::uint64_t evictions_ = 0;
    std::uint64_t prefix_hits_ = 0;
    std::uint64_t prefix_misses_ = 0;
    std::uint64_t prefix_hit_tokens_ = 0;
    std::function<void(BlockId, float)> attention_hook_;

    friend Status serialize_qbin_v3(const PagedKvCache& cache,
                                    KvQbinSections& out);
    friend Status deserialize_qbin_v3(const KvQbinSections& sections,
                                      PagedKvCache& out);
};

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_KVCACHE_PAGED_CACHE_HPP
