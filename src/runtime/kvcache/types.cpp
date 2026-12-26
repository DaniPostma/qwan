#include "types.hpp"

#include <cmath>

namespace qwan {
namespace runtime {
namespace kvcache {

Status validate_config(const KvCacheConfig& cfg) noexcept {
    if (cfg.num_layers == 0 || cfg.num_kv_heads == 0 || cfg.head_dim == 0 ||
        cfg.block_size == 0 || cfg.max_blocks == 0)
        return Status::InvalidArgument;
    const auto fmt = static_cast<std::uint32_t>(cfg.compression.format);
    const auto gran = static_cast<std::uint32_t>(cfg.compression.granularity);
    const auto policy = static_cast<std::uint32_t>(cfg.eviction);
    if (fmt > static_cast<std::uint32_t>(StorageFormat::Int4))
        return Status::InvalidArgument;
    if (gran > static_cast<std::uint32_t>(QuantGranularity::PerGroup))
        return Status::InvalidArgument;
    if (policy > static_cast<std::uint32_t>(EvictionPolicy::AttentionAware))
        return Status::InvalidArgument;
    if (cfg.compression.granularity == QuantGranularity::PerGroup &&
        cfg.compression.group_size == 0)
        return Status::InvalidArgument;
    if (cfg.compression.low_rank != 0 &&
        (cfg.compression.low_rank > cfg.block_size ||
         cfg.compression.low_rank > cfg.head_dim))
        return Status::InvalidArgument;
    if (!(cfg.attention_decay >= 0.0f && cfg.attention_decay < 1.0f) ||
        !std::isfinite(cfg.attention_decay))
        return Status::InvalidArgument;
    // Conservative bound against size_t overflow in block layout products.
    if (cfg.num_layers > (1u << 20) || cfg.num_kv_heads > (1u << 20) ||
        cfg.head_dim > (1u << 20) || cfg.block_size > (1u << 24) ||
        cfg.max_blocks > (1u << 28))
        return Status::OutOfMemory;
    return Status::Ok;
}

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan
