#ifndef QWAN_RUNTIME_KVCACHE_TYPES_HPP
#define QWAN_RUNTIME_KVCACHE_TYPES_HPP

// Shared configuration, status, sequence and accounting types for the QWAN
// paged KV cache engine (Run 3 A04).  C++17 standard library only.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace kvcache {

enum class Status : int {
    Ok = 0,
    InvalidArgument,
    InvalidState,
    OutOfMemory,
    NotFound,
    ShapeMismatch,
    CorruptData,
    Unsupported
};

inline const char* status_string(Status s) noexcept {
    switch (s) {
        case Status::Ok: return "ok";
        case Status::InvalidArgument: return "invalid argument";
        case Status::InvalidState: return "invalid state";
        case Status::OutOfMemory: return "out of memory";
        case Status::NotFound: return "not found";
        case Status::ShapeMismatch: return "shape mismatch";
        case Status::CorruptData: return "corrupt data";
        case Status::Unsupported: return "unsupported";
    }
    return "unknown";
}

inline bool is_ok(Status s) noexcept { return s == Status::Ok; }

using BlockId = std::uint32_t;
constexpr BlockId kInvalidBlock = 0xFFFFFFFFu;

// Storage / compression format of a physical KV page.
enum class StorageFormat : std::uint32_t {
    F32 = 0,
    F16 = 1,
    Int8 = 2,
    Int4 = 3
};

// Scale granularity for quantized values (Int8/Int4).  PerHead stores one
// scale per token/head vector; PerGroup stores one scale per contiguous
// group_size elements inside that vector.
enum class QuantGranularity : std::uint32_t {
    PerHead = 0,
    PerGroup = 1
};

enum class EvictionPolicy : std::uint32_t {
    LRU = 0,
    LFU = 1,
    AttentionAware = 2
};

struct CompressionConfig {
    StorageFormat format = StorageFormat::F32;
    QuantGranularity granularity = QuantGranularity::PerHead;
    // Required and > 0 when granularity == PerGroup.
    std::uint32_t group_size = 0;
    // 0 disables low-rank compression.  Otherwise rank r in [1, min(B, D)].
    // Basis vectors are stored f32; coefficients use `format`.
    std::uint32_t low_rank = 0;
};

struct KvCacheConfig {
    std::uint32_t num_layers = 0;
    std::uint32_t num_kv_heads = 0;
    std::uint32_t head_dim = 0;
    std::uint32_t block_size = 16;
    // Physical page pool capacity.  Must be > 0.
    std::uint32_t max_blocks = 0;
    CompressionConfig compression;
    EvictionPolicy eviction = EvictionPolicy::LRU;
    // Maximum number of prefix-cache entries; 0 means bounded only by the
    // physical page pool.
    std::uint32_t prefix_cache_capacity = 0;
    // EMA decay used by EvictionPolicy::AttentionAware (0 <= decay < 1).
    float attention_decay = 0.90f;
    // Seed mixed into the prefix block hash chain.
    std::uint64_t hash_seed = 0;
};

Status validate_config(const KvCacheConfig& cfg) noexcept;

struct PrefixKey {
    std::uint64_t hash = 0;
    std::uint32_t depth = 0;  // logical block index in the sequence

    bool operator==(const PrefixKey& o) const noexcept {
        return hash == o.hash && depth == o.depth;
    }
};

struct PrefixKeyHash {
    std::size_t operator()(const PrefixKey& k) const noexcept {
        std::uint64_t x = k.hash ^
                          (static_cast<std::uint64_t>(k.depth) *
                           0x9E3779B97F4A7C15ull);
        x ^= x >> 33;
        x *= 0xFF51AFD7ED558CCDull;
        x ^= x >> 33;
        x *= 0xC4CEB9FE1A85EC53ull;
        x ^= x >> 33;
        return static_cast<std::size_t>(x);
    }
};

// A logical sequence: token history, block table (logical block -> physical
// block id), and chained prefix hashes for completed blocks.
struct Sequence {
    std::uint64_t id = 0;
    std::vector<std::int32_t> tokens;
    std::vector<BlockId> blocks;
    std::vector<std::uint64_t> block_hashes;

    std::uint32_t length() const noexcept {
        return static_cast<std::uint32_t>(tokens.size());
    }
    std::size_t num_blocks() const noexcept { return blocks.size(); }
};

struct KvCacheStats {
    std::uint64_t total_blocks = 0;
    std::uint64_t free_blocks = 0;
    std::uint64_t active_blocks = 0;   // blocks referenced by >= 1 sequence
    std::uint64_t cached_blocks = 0;   // unreferenced blocks held by prefix cache
    std::uint64_t shared_blocks = 0;   // blocks with ref_count > 1
    std::uint64_t used_tokens = 0;     // sum of logical sequence lengths
    std::uint64_t sequence_count = 0;
    std::uint64_t prefix_entries = 0;
    std::uint64_t prefix_hits = 0;
    std::uint64_t prefix_misses = 0;
    std::uint64_t prefix_hit_tokens = 0;
    std::uint64_t allocations = 0;
    std::uint64_t evictions = 0;
    std::uint64_t block_bytes = 0;      // compressed size of one physical block
    std::uint64_t raw_block_bytes = 0;  // f32 uncompressed equivalent
    std::uint64_t pool_bytes = 0;       // total_blocks * block_bytes
    std::uint64_t raw_pool_bytes = 0;   // total_blocks * raw_block_bytes
    std::uint64_t in_use_bytes = 0;     // (active + cached blocks) * block_bytes

    double memory_savings_ratio() const noexcept {
        if (raw_block_bytes == 0) return 0.0;
        if (block_bytes >= raw_block_bytes) return 0.0;
        return 1.0 - static_cast<double>(block_bytes) /
                         static_cast<double>(raw_block_bytes);
    }
    double bandwidth_savings_ratio() const noexcept {
        return memory_savings_ratio();
    }
    double prefix_hit_rate() const noexcept {
        const std::uint64_t total = prefix_hits + prefix_misses;
        if (total == 0) return 0.0;
        return static_cast<double>(prefix_hits) /
               static_cast<double>(total);
    }
};

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_KVCACHE_TYPES_HPP
