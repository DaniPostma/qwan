#ifndef QWAN_RUNTIME_KVCACHE_HPP
#define QWAN_RUNTIME_KVCACHE_HPP

// Umbrella header for the QWAN paged KV cache engine (Run 3 A04).
// Components:
//   types.hpp         configuration, status, sequence, stats
//   hash.hpp          chained prefix block hashing
//   compression.hpp   f32/f16/int8/int4 + per-head/group scales + low-rank
//   eviction.hpp      LRU/LFU/attention-aware victim selection
//   paged_cache.hpp   PagedKvCache engine (allocator, block tables, sharing)
//   serialization.hpp qbin v3 sections 110..113 snapshot codec

#include "compression.hpp"
#include "eviction.hpp"
#include "hash.hpp"
#include "paged_cache.hpp"
#include "serialization.hpp"
#include "types.hpp"

#endif  // QWAN_RUNTIME_KVCACHE_HPP
