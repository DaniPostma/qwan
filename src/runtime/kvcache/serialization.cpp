#include "serialization.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <new>
#include <utility>

namespace qwan {
namespace runtime {
namespace kvcache {

namespace {

inline void put_u16(std::uint8_t* p, std::uint16_t v) noexcept {
    p[0] = static_cast<std::uint8_t>(v & 0xFFu);
    p[1] = static_cast<std::uint8_t>((v >> 8) & 0xFFu);
}
inline void put_u32(std::uint8_t* p, std::uint32_t v) noexcept {
    p[0] = static_cast<std::uint8_t>(v & 0xFFu);
    p[1] = static_cast<std::uint8_t>((v >> 8) & 0xFFu);
    p[2] = static_cast<std::uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<std::uint8_t>((v >> 24) & 0xFFu);
}
inline void put_u64(std::uint8_t* p, std::uint64_t v) noexcept {
    for (int i = 0; i < 8; ++i)
        p[i] = static_cast<std::uint8_t>((v >> (8 * i)) & 0xFFu);
}
inline std::uint16_t get_u16(const std::uint8_t* p) noexcept {
    return static_cast<std::uint16_t>(p[0]) |
           (static_cast<std::uint16_t>(p[1]) << 8);
}
inline std::uint32_t get_u32(const std::uint8_t* p) noexcept {
    return static_cast<std::uint32_t>(p[0]) |
           (static_cast<std::uint32_t>(p[1]) << 8) |
           (static_cast<std::uint32_t>(p[2]) << 16) |
           (static_cast<std::uint32_t>(p[3]) << 24);
}
inline std::uint64_t get_u64(const std::uint8_t* p) noexcept {
    std::uint64_t v = 0;
    for (int i = 0; i < 8; ++i)
        v |= static_cast<std::uint64_t>(p[i]) << (8 * i);
    return v;
}

inline std::uint32_t crc_update(std::uint32_t state, const std::uint8_t* data,
                                std::size_t n) noexcept {
    for (std::size_t i = 0; i < n; ++i) {
        state ^= static_cast<std::uint32_t>(data[i]);
        for (int b = 0; b < 8; ++b) {
            const std::uint32_t mask =
                static_cast<std::uint32_t>(-(static_cast<int>(state & 1u)));
            state = (state >> 1) ^ (0x82F63B78u & mask);
        }
    }
    return state;
}

inline std::uint32_t crc32c_bytes(const std::uint8_t* data,
                                  std::size_t n) noexcept {
    return crc_update(0xFFFFFFFFu, data, n) ^ 0xFFFFFFFFu;
}

bool checked_align64(std::size_t x, std::size_t& out) noexcept {
    if (x > std::numeric_limits<std::size_t>::max() - 63u) return false;
    out = (x + 63u) & ~static_cast<std::size_t>(63u);
    return true;
}

bool is_quant_format(StorageFormat f) noexcept {
    return f == StorageFormat::Int8 || f == StorageFormat::Int4;
}

constexpr std::uint16_t kConfigFlagLowRank = 1u << 0;
constexpr std::uint16_t kConfigFlagQuant = 1u << 1;

}  // namespace

Status serialize_qbin_v3(const PagedKvCache& cache, KvQbinSections& out) {
    if (!cache.initialized_) return Status::InvalidState;
    const KvCacheConfig& cfg = cache.cfg_;
    const BlockLayout& lay = cache.codec_.layout();
    const std::size_t block_bytes = lay.block_bytes;
    if (block_bytes == 0) return Status::InvalidState;

    std::vector<BlockId> page_blocks;
    try {
        for (std::size_t i = 0; i < cache.blocks_.size(); ++i) {
            const auto& pb = cache.blocks_[i];
            if (pb.in_use && pb.has_prefix) {
                page_blocks.push_back(static_cast<BlockId>(i));
            }
        }
    } catch (const std::bad_alloc&) {
        return Status::OutOfMemory;
    }
    const std::size_t page_count = page_blocks.size();

    // Compute aligned page offsets.
    std::vector<std::size_t> page_offsets(page_count);
    std::size_t cursor = qbin_kv::kDataHeaderSize;
    for (std::size_t i = 0; i < page_count; ++i) {
        std::size_t aligned = 0;
        if (!checked_align64(cursor, aligned)) return Status::OutOfMemory;
        page_offsets[i] = aligned;
        if (block_bytes > std::numeric_limits<std::size_t>::max() - aligned)
            return Status::OutOfMemory;
        cursor = aligned + block_bytes;
    }
    std::size_t prefix_off = 0;
    if (!checked_align64(cursor, prefix_off)) return Status::OutOfMemory;
    if (page_count > std::numeric_limits<std::size_t>::max() /
                          qbin_kv::kPrefixEntrySize)
        return Status::OutOfMemory;
    const std::size_t prefix_bytes =
        page_count * qbin_kv::kPrefixEntrySize;
    if (prefix_bytes > std::numeric_limits<std::size_t>::max() - prefix_off)
        return Status::OutOfMemory;
    std::size_t total_bytes = 0;
    if (!checked_align64(prefix_off + prefix_bytes, total_bytes))
        return Status::OutOfMemory;

    try {
        std::vector<std::uint8_t> data(total_bytes, 0u);
        std::vector<std::uint32_t> page_crcs(page_count, 0u);
        std::vector<std::uint8_t> tmp_encoded;

        // Pages.
        for (std::size_t i = 0; i < page_count; ++i) {
            const BlockId bid = page_blocks[i];
            const auto& pb = cache.blocks_[bid];
            const std::uint8_t* src = pb.encoded.data();
            if (cache.codec_.low_rank() && !pb.staging.empty()) {
                tmp_encoded.assign(block_bytes, 0u);
                cache.codec_.compress_staging(pb.staging.data(),
                                              tmp_encoded.data());
                src = tmp_encoded.data();
            } else if (pb.encoded.size() != block_bytes) {
                return Status::InvalidState;
            }
            std::memcpy(data.data() + page_offsets[i], src, block_bytes);
            page_crcs[i] = crc32c_bytes(src, block_bytes);
        }

        // Page records (section 112).
        std::vector<std::uint8_t> index(page_count * qbin_kv::kPageRecordSize,
                                        0u);
        for (std::size_t i = 0; i < page_count; ++i) {
            const auto& pb = cache.blocks_[page_blocks[i]];
            std::uint8_t* rec = index.data() + i * qbin_kv::kPageRecordSize;
            put_u32(rec + 0, static_cast<std::uint32_t>(i));
            put_u32(rec + 4, pb.filled);
            put_u64(rec + 8, static_cast<std::uint64_t>(page_offsets[i]));
            put_u32(rec + 16, page_crcs[i]);
            put_u32(rec + 20,
                    static_cast<std::uint32_t>(pb.prefix_key.hash &
                                               0xFFFFFFFFull));
        }

        // Layer records (section 111).
        std::vector<std::uint8_t> directory(
            static_cast<std::size_t>(cfg.num_layers) *
                qbin_kv::kLayerRecordSize,
            0u);
        for (std::uint32_t l = 0; l < cfg.num_layers; ++l) {
            std::uint32_t crc_state = 0xFFFFFFFFu;
            const std::size_t layer_off = l * lay.layer_stride;
            for (std::size_t i = 0; i < page_count; ++i) {
                crc_state = crc_update(
                    crc_state, data.data() + page_offsets[i] + layer_off,
                    lay.layer_stride);
            }
            const std::uint32_t layer_crc = crc_state ^ 0xFFFFFFFFu;
            std::uint8_t* rec =
                directory.data() +
                static_cast<std::size_t>(l) * qbin_kv::kLayerRecordSize;
            put_u32(rec + 0, l);
            put_u32(rec + 4, 0u);  // flags
            put_u64(rec + 8, static_cast<std::uint64_t>(layer_off));
            put_u64(rec + 16, static_cast<std::uint64_t>(lay.layer_stride));
            put_u32(rec + 24, cfg.num_kv_heads);
            put_u32(rec + 28, cfg.head_dim);
            put_u32(rec + 32, cfg.block_size);
            put_u32(rec + 36,
                    static_cast<std::uint32_t>(cfg.compression.format));
            put_u32(rec + 40, layer_crc);
            // bytes 44..95 remain zero
        }

        // Prefix table sorted deterministically by (depth, hash, page_id).
        struct PrefixEntry {
            std::uint64_t hash;
            std::uint32_t page_id;
            std::uint32_t depth;
        };
        std::vector<PrefixEntry> entries;
        entries.reserve(page_count);
        for (std::size_t i = 0; i < page_count; ++i) {
            const auto& pb = cache.blocks_[page_blocks[i]];
            PrefixEntry e;
            e.hash = pb.prefix_key.hash;
            e.page_id = static_cast<std::uint32_t>(i);
            e.depth = pb.prefix_key.depth;
            entries.push_back(e);
        }
        std::sort(entries.begin(), entries.end(),
                  [](const PrefixEntry& a, const PrefixEntry& b) {
                      if (a.depth != b.depth) return a.depth < b.depth;
                      if (a.hash != b.hash) return a.hash < b.hash;
                      return a.page_id < b.page_id;
                  });
        for (std::size_t i = 0; i < entries.size(); ++i) {
            std::uint8_t* rec =
                data.data() + prefix_off +
                i * qbin_kv::kPrefixEntrySize;
            put_u64(rec + 0, entries[i].hash);
            put_u32(rec + 8, entries[i].page_id);
            put_u32(rec + 12, entries[i].depth);
        }

        // Blob header.
        std::uint32_t decay_bits = 0;
        {
            const float d = cfg.attention_decay;
            std::memcpy(&decay_bits, &d, sizeof(decay_bits));
        }
        const std::uint64_t aux =
            (static_cast<std::uint64_t>(decay_bits) << 32) |
            static_cast<std::uint64_t>(cfg.prefix_cache_capacity);
        std::uint8_t* hdr = data.data();
        put_u32(hdr + 0, qbin_kv::kDataMagic);
        put_u16(hdr + 4, 1u);
        put_u16(hdr + 6, 0u);
        put_u64(hdr + 8, static_cast<std::uint64_t>(total_bytes));
        put_u64(hdr + 16, static_cast<std::uint64_t>(prefix_off));
        put_u64(hdr + 24, static_cast<std::uint64_t>(prefix_bytes));
        put_u32(hdr + 32, static_cast<std::uint32_t>(cache.blocks_.size()));
        put_u32(hdr + 36, static_cast<std::uint32_t>(page_count));
        put_u64(hdr + 40, cfg.hash_seed);
        put_u32(hdr + 48, static_cast<std::uint32_t>(cfg.eviction));
        put_u32(hdr + 52, 0u);
        put_u64(hdr + 56, aux);

        // Config record (section 110).
        std::vector<std::uint8_t> config(qbin_kv::kConfigRecordSize, 0u);
        std::uint16_t cflags = 0;
        if (cfg.compression.low_rank > 0) cflags |= kConfigFlagLowRank;
        if (is_quant_format(cfg.compression.format))
            cflags |= kConfigFlagQuant;
        put_u32(config.data() + 0, qbin_kv::kConfigMagic);
        put_u16(config.data() + 4, 1u);
        put_u16(config.data() + 6, cflags);
        put_u32(config.data() + 8,
                static_cast<std::uint32_t>(cfg.compression.format));
        put_u32(config.data() + 12,
                static_cast<std::uint32_t>(cfg.compression.granularity));
        put_u32(config.data() + 16, cfg.compression.group_size);
        put_u32(config.data() + 20, cfg.compression.low_rank);
        put_u32(config.data() + 24, cfg.num_layers);
        put_u32(config.data() + 28, cfg.num_kv_heads);
        put_u32(config.data() + 32, cfg.head_dim);
        put_u32(config.data() + 36, cfg.block_size);
        put_u32(config.data() + 40, static_cast<std::uint32_t>(page_count));
        put_u32(config.data() + 44, cfg.num_layers);
        put_u64(config.data() + 48, static_cast<std::uint64_t>(block_bytes));
        put_u64(config.data() + 56, static_cast<std::uint64_t>(total_bytes));

        out = KvQbinSections();
        out.config.payload = std::move(config);
        out.config.count = 1;
        out.directory.payload = std::move(directory);
        out.directory.count = cfg.num_layers;
        out.index.payload = std::move(index);
        out.index.count = page_count;
        out.data.payload = std::move(data);
        out.data.count = 0;
        out.data.flags = qbin_kv::kFlagBlob;
    } catch (const std::bad_alloc&) {
        return Status::OutOfMemory;
    }
    return Status::Ok;
}

Status deserialize_qbin_v3(const KvQbinSections& sections,
                           PagedKvCache& out) {
    const auto& cfg_payload = sections.config.payload;
    const auto& dir_payload = sections.directory.payload;
    const auto& idx_payload = sections.index.payload;
    const auto& data = sections.data.payload;
    if (sections.config.id != qbin_kv::kConfigId ||
        sections.directory.id != qbin_kv::kDirectoryId ||
        sections.index.id != qbin_kv::kIndexId ||
        sections.data.id != qbin_kv::kDataId)
        return Status::CorruptData;
    if (sections.config.kind != qbin_kv::kKind ||
        sections.directory.kind != qbin_kv::kKind ||
        sections.index.kind != qbin_kv::kKind ||
        sections.data.kind != qbin_kv::kKind)
        return Status::CorruptData;
    if (sections.config.payload_version != qbin_kv::kPayloadVersion ||
        sections.directory.payload_version != qbin_kv::kPayloadVersion ||
        sections.index.payload_version != qbin_kv::kPayloadVersion ||
        sections.data.payload_version != qbin_kv::kPayloadVersion)
        return Status::Unsupported;
    if (cfg_payload.size() != qbin_kv::kConfigRecordSize ||
        dir_payload.size() % qbin_kv::kLayerRecordSize != 0 ||
        idx_payload.size() % qbin_kv::kPageRecordSize != 0 ||
        data.size() < qbin_kv::kDataHeaderSize)
        return Status::CorruptData;

    if (get_u32(cfg_payload.data() + 0) != qbin_kv::kConfigMagic)
        return Status::CorruptData;
    if (get_u16(cfg_payload.data() + 4) != 1u) return Status::Unsupported;
    const std::uint16_t cflags = get_u16(cfg_payload.data() + 6);
    if ((cflags & ~(kConfigFlagLowRank | kConfigFlagQuant)) != 0)
        return Status::CorruptData;

    KvCacheConfig cfg;
    const std::uint32_t format = get_u32(cfg_payload.data() + 8);
    const std::uint32_t granularity = get_u32(cfg_payload.data() + 12);
    if (format > static_cast<std::uint32_t>(StorageFormat::Int4) ||
        granularity > static_cast<std::uint32_t>(QuantGranularity::PerGroup))
        return Status::CorruptData;
    cfg.compression.format = static_cast<StorageFormat>(format);
    cfg.compression.granularity =
        static_cast<QuantGranularity>(granularity);
    cfg.compression.group_size = get_u32(cfg_payload.data() + 16);
    cfg.compression.low_rank = get_u32(cfg_payload.data() + 20);
    cfg.num_layers = get_u32(cfg_payload.data() + 24);
    cfg.num_kv_heads = get_u32(cfg_payload.data() + 28);
    cfg.head_dim = get_u32(cfg_payload.data() + 32);
    cfg.block_size = get_u32(cfg_payload.data() + 36);
    const std::uint32_t page_count = get_u32(cfg_payload.data() + 40);
    const std::uint32_t layer_count = get_u32(cfg_payload.data() + 44);
    const std::uint64_t block_bytes = get_u64(cfg_payload.data() + 48);
    const std::uint64_t data_bytes = get_u64(cfg_payload.data() + 56);

    if (layer_count != cfg.num_layers ||
        dir_payload.size() !=
            static_cast<std::size_t>(layer_count) * qbin_kv::kLayerRecordSize)
        return Status::CorruptData;
    if (page_count * qbin_kv::kPageRecordSize != idx_payload.size())
        return Status::CorruptData;
    if (data_bytes != data.size()) return Status::CorruptData;
    if (((cflags & kConfigFlagLowRank) != 0) !=
        (cfg.compression.low_rank > 0))
        return Status::CorruptData;
    if (((cflags & kConfigFlagQuant) != 0) !=
        is_quant_format(cfg.compression.format))
        return Status::CorruptData;

    // Data blob header.
    if (get_u32(data.data() + 0) != qbin_kv::kDataMagic)
        return Status::CorruptData;
    if (get_u16(data.data() + 4) != 1u) return Status::Unsupported;
    if (get_u16(data.data() + 6) != 0u) return Status::CorruptData;
    const std::uint64_t total_bytes = get_u64(data.data() + 8);
    const std::uint64_t prefix_off = get_u64(data.data() + 16);
    const std::uint64_t prefix_bytes = get_u64(data.data() + 24);
    const std::uint32_t orig_max_blocks = get_u32(data.data() + 32);
    const std::uint32_t prefix_count = get_u32(data.data() + 36);
    cfg.hash_seed = get_u64(data.data() + 40);
    const std::uint32_t eviction = get_u32(data.data() + 48);
    if (get_u32(data.data() + 52) != 0u) return Status::CorruptData;
    if (eviction > static_cast<std::uint32_t>(EvictionPolicy::AttentionAware))
        return Status::CorruptData;
    cfg.eviction = static_cast<EvictionPolicy>(eviction);
    const std::uint64_t aux = get_u64(data.data() + 56);
    cfg.prefix_cache_capacity = static_cast<std::uint32_t>(aux & 0xFFFFFFFFull);
    const std::uint32_t decay_bits = static_cast<std::uint32_t>(aux >> 32);
    float decay = 0.0f;
    std::memcpy(&decay, &decay_bits, sizeof(decay));
    cfg.attention_decay = decay;
    cfg.max_blocks = orig_max_blocks;
    if (total_bytes != data.size() || orig_max_blocks == 0 ||
        orig_max_blocks < page_count || prefix_count != page_count)
        return Status::CorruptData;
    if (prefix_bytes !=
            static_cast<std::uint64_t>(prefix_count) *
                qbin_kv::kPrefixEntrySize)
        return Status::CorruptData;
    if (prefix_off < qbin_kv::kDataHeaderSize || (prefix_off % 64u) != 0 ||
        prefix_off > data.size() ||
        prefix_bytes > data.size() - prefix_off ||
        total_bytes % 64u != 0)
        return Status::CorruptData;

    BlockCodec codec;
    Status st = codec.initialize(cfg);
    if (st != Status::Ok) return st;
    const BlockLayout& lay = codec.layout();
    if (block_bytes != lay.block_bytes) return Status::CorruptData;

    // Page records and block CRCs.
    std::vector<std::size_t> offsets(page_count);
    std::vector<std::uint32_t> filled_tokens(page_count);
    std::vector<std::uint32_t> prefix_hash32(page_count);
    std::size_t expected_off = qbin_kv::kDataHeaderSize;
    for (std::size_t i = 0; i < page_count; ++i) {
        const std::uint8_t* rec =
            idx_payload.data() + i * qbin_kv::kPageRecordSize;
        const std::uint32_t pid = get_u32(rec + 0);
        const std::uint32_t filled = get_u32(rec + 4);
        const std::uint64_t off = get_u64(rec + 8);
        const std::uint32_t crc = get_u32(rec + 16);
        const std::uint32_t ph32 = get_u32(rec + 20);
        if (pid != i || filled > cfg.block_size)
            return Status::CorruptData;
        if (off != expected_off || off < qbin_kv::kDataHeaderSize ||
            (off % 64u) != 0 || block_bytes > prefix_off ||
            off > prefix_off - block_bytes)
            return Status::CorruptData;
        const std::uint8_t* block_ptr = data.data() + off;
        if (crc32c_bytes(block_ptr, static_cast<std::size_t>(block_bytes)) !=
            crc)
            return Status::CorruptData;
        offsets[i] = static_cast<std::size_t>(off);
        filled_tokens[i] = filled;
        prefix_hash32[i] = ph32;
        std::size_t next = 0;
        if (!checked_align64(static_cast<std::size_t>(off) +
                                 static_cast<std::size_t>(block_bytes),
                             next))
            return Status::CorruptData;
        expected_off = next;
    }
    if (expected_off != prefix_off) return Status::CorruptData;

    // Layer records and their cross-page CRCs.
    for (std::uint32_t l = 0; l < layer_count; ++l) {
        const std::uint8_t* rec =
            dir_payload.data() +
            static_cast<std::size_t>(l) * qbin_kv::kLayerRecordSize;
        if (get_u32(rec + 0) != l) return Status::CorruptData;
        if (get_u32(rec + 4) != 0u) return Status::CorruptData;
        const std::uint64_t loff = get_u64(rec + 8);
        const std::uint64_t lbytes = get_u64(rec + 16);
        if (loff != static_cast<std::uint64_t>(l) * lay.layer_stride ||
            lbytes != lay.layer_stride)
            return Status::CorruptData;
        if (get_u32(rec + 24) != cfg.num_kv_heads ||
            get_u32(rec + 28) != cfg.head_dim ||
            get_u32(rec + 32) != cfg.block_size ||
            get_u32(rec + 36) != format)
            return Status::CorruptData;
        std::uint32_t crc_state = 0xFFFFFFFFu;
        for (std::size_t i = 0; i < page_count; ++i) {
            crc_state = crc_update(
                crc_state,
                data.data() + offsets[i] +
                    static_cast<std::size_t>(loff),
                static_cast<std::size_t>(lbytes));
        }
        if ((crc_state ^ 0xFFFFFFFFu) != get_u32(rec + 40))
            return Status::CorruptData;
        for (std::size_t z = 44; z < qbin_kv::kLayerRecordSize; ++z) {
            if (rec[z] != 0u) return Status::CorruptData;
        }
    }

    // Prefix table.
    struct PrefixEntry {
        std::uint64_t hash;
        std::uint32_t page_id;
        std::uint32_t depth;
    };
    std::vector<PrefixEntry> entries;
    entries.reserve(prefix_count);
    std::vector<bool> page_matched(page_count, false);
    bool have_prev = false;
    PrefixEntry prev{};
    for (std::size_t i = 0; i < prefix_count; ++i) {
        const std::uint8_t* rec =
            data.data() + static_cast<std::size_t>(prefix_off) +
            i * qbin_kv::kPrefixEntrySize;
        PrefixEntry e;
        e.hash = get_u64(rec + 0);
        e.page_id = get_u32(rec + 8);
        e.depth = get_u32(rec + 12);
        if (e.page_id >= page_count || page_matched[e.page_id])
            return Status::CorruptData;
        if (static_cast<std::uint32_t>(e.hash & 0xFFFFFFFFull) !=
            prefix_hash32[e.page_id])
            return Status::CorruptData;
        if (have_prev) {
            bool ordered = false;
            if (prev.depth != e.depth)
                ordered = prev.depth < e.depth;
            else if (prev.hash != e.hash)
                ordered = prev.hash < e.hash;
            else
                ordered = prev.page_id < e.page_id;
            if (!ordered) return Status::CorruptData;
        }
        have_prev = true;
        prev = e;
        page_matched[e.page_id] = true;
        entries.push_back(e);
    }
    for (std::size_t i = 0; i < page_count; ++i) {
        if (!page_matched[i]) return Status::CorruptData;
    }

    try {
        PagedKvCache tmp;
        st = tmp.initialize(cfg);
        if (st != Status::Ok) return st;
        tmp.prefix_cache_.clear();
        tmp.sequences_.clear();
        for (std::size_t i = 0; i < page_count; ++i) {
            auto& pb = tmp.blocks_[i];
            tmp.reset_block(pb, false);
            pb.encoded.assign(
                data.begin() + static_cast<std::ptrdiff_t>(offsets[i]),
                data.begin() + static_cast<std::ptrdiff_t>(
                                   offsets[i] +
                                   static_cast<std::size_t>(block_bytes)));
            pb.in_use = true;
            pb.cached = true;
            pb.has_prefix = false;
            pb.filled = filled_tokens[i];
            pb.ref_count = 0;
            pb.last_access = 0;
            pb.frequency = 0;
            pb.attention_score = 0.0f;
        }
        for (const PrefixEntry& e : entries) {
            auto& pb = tmp.blocks_[e.page_id];
            pb.has_prefix = true;
            pb.cached = true;
            pb.prefix_key = PrefixKey{e.hash, e.depth};
            if (!tmp.prefix_cache_
                     .emplace(pb.prefix_key, e.page_id)
                     .second)
                return Status::CorruptData;
        }
        tmp.free_list_.clear();
        for (std::size_t i = page_count; i < tmp.blocks_.size(); ++i)
            tmp.free_list_.push_back(static_cast<BlockId>(i));
        tmp.access_clock_ = 0;
        tmp.allocations_ = page_count;
        tmp.evictions_ = 0;
        tmp.prefix_hits_ = 0;
        tmp.prefix_misses_ = 0;
        tmp.prefix_hit_tokens_ = 0;
        tmp.attention_hook_ = nullptr;
        out = std::move(tmp);
    } catch (const std::bad_alloc&) {
        return Status::OutOfMemory;
    }
    return Status::Ok;
}

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan
