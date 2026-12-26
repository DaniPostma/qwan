#ifndef QWAN_RUNTIME_KVCACHE_SERIALIZATION_HPP
#define QWAN_RUNTIME_KVCACHE_SERIALIZATION_HPP

// Snapshot serialization for the paged KV cache as qbin v3 sections:
//   110 KVCacheConfig   (KVCacheConfigRec, 64 B, count 1)
//   111 KVCacheDirectory(KVLayerRec[count], 96 B, count = num_layers)
//   112 KVCacheIndex    (KVPageRec[count], 24 B, count = page_count)
//   113 KVCacheData     (64-byte blob header + aligned page blocks +
//                        prefix-cache index table)
// All four sections have kind 15 (runtime caches), payload_version 1 and
// 64-byte alignment.  Records are little-endian and fixed-size with reserved
// fields zero.  See docs/swarm/A04-report.md for the field tables.

#include <cstddef>
#include <cstdint>
#include <vector>

#include "paged_cache.hpp"
#include "types.hpp"

namespace qwan {
namespace runtime {
namespace kvcache {

namespace qbin_kv {
constexpr std::uint32_t kConfigId = 110;
constexpr std::uint32_t kDirectoryId = 111;
constexpr std::uint32_t kIndexId = 112;
constexpr std::uint32_t kDataId = 113;
constexpr std::uint16_t kKind = 15;  // Runtime caches
constexpr std::uint32_t kPayloadVersion = 1;
constexpr std::uint32_t kAlignment = 64;
constexpr std::uint16_t kFlagRequired = 1u << 0;
constexpr std::uint16_t kFlagBlob = 1u << 1;
constexpr std::size_t kConfigRecordSize = 64;
constexpr std::size_t kLayerRecordSize = 96;
constexpr std::size_t kPageRecordSize = 24;
constexpr std::size_t kDataHeaderSize = 64;
constexpr std::size_t kPrefixEntrySize = 16;
constexpr std::uint32_t kConfigMagic = 0x3143564Bu;  // "KVC1"
constexpr std::uint32_t kDataMagic = 0x3144564Bu;    // "KVD1"
}  // namespace qbin_kv

struct KvQbinSection {
    std::uint32_t id = 0;
    std::uint16_t kind = qbin_kv::kKind;
    std::uint16_t flags = 0;
    std::uint32_t alignment = qbin_kv::kAlignment;
    std::uint32_t payload_version = qbin_kv::kPayloadVersion;
    std::uint64_t count = 0;
    std::vector<std::uint8_t> payload;
};

struct KvQbinSections {
    KvQbinSection config;
    KvQbinSection directory;
    KvQbinSection index;
    KvQbinSection data;

    KvQbinSections() {
        config.id = qbin_kv::kConfigId;
        config.count = 1;
        directory.id = qbin_kv::kDirectoryId;
        index.id = qbin_kv::kIndexId;
        data.id = qbin_kv::kDataId;
        data.flags = qbin_kv::kFlagBlob;
    }
};

// Serializes reusable prefix-cached physical pages plus the prefix-cache key
// table (live Sequence block tables are not persisted).  The output payloads
// can be handed directly to a qbin v3 writer using the section metadata in
// each KvQbinSection (id/kind/flags/alignment/payload_version/count).
Status serialize_qbin_v3(const PagedKvCache& cache, KvQbinSections& out);

// Validates checksums, layout, record fields and prefix index, then rebuilds
// the cache with all serialized pages registered as evictable prefix entries.
Status deserialize_qbin_v3(const KvQbinSections& sections,
                           PagedKvCache& out);

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_KVCACHE_SERIALIZATION_HPP
