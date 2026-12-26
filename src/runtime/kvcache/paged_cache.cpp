#include "paged_cache.hpp"

#include <algorithm>
#include <new>

namespace qwan {
namespace runtime {
namespace kvcache {

Status PagedKvCache::initialize(const KvCacheConfig& cfg) {
    BlockCodec codec;
    Status st = codec.initialize(cfg);
    if (st != Status::Ok) return st;
    try {
        cfg_ = cfg;
        codec_ = codec;
        blocks_.clear();
        blocks_.resize(cfg.max_blocks);
        free_list_.clear();
        free_list_.reserve(cfg.max_blocks);
        for (std::uint32_t i = 0; i < cfg.max_blocks; ++i) {
            PhysicalBlock& pb = blocks_[i];
            reset_block(pb, false);
            pb.in_use = false;
            free_list_.push_back(static_cast<BlockId>(cfg.max_blocks - 1u - i));
        }
        prefix_cache_.clear();
        sequences_.clear();
        access_clock_ = 0;
        allocations_ = 0;
        evictions_ = 0;
        prefix_hits_ = 0;
        prefix_misses_ = 0;
        prefix_hit_tokens_ = 0;
        attention_hook_ = nullptr;
    } catch (const std::bad_alloc&) {
        initialized_ = false;
        return Status::OutOfMemory;
    }
    initialized_ = true;
    return Status::Ok;
}

bool PagedKvCache::valid_block(BlockId id) const noexcept {
    return id < blocks_.size();
}

void PagedKvCache::reset_block(PhysicalBlock& pb, bool zero_storage) {
    pb.in_use = false;
    pb.cached = false;
    pb.has_prefix = false;
    pb.prefix_key = PrefixKey{};
    pb.ref_count = 0;
    pb.filled = 0;
    pb.last_access = 0;
    pb.frequency = 0;
    pb.attention_score = 0.0f;
    if (zero_storage) {
        pb.encoded.assign(codec_.block_bytes(), 0u);
    } else {
        std::vector<std::uint8_t>().swap(pb.encoded);
    }
    std::vector<float>().swap(pb.staging);
}

void PagedKvCache::touch(PhysicalBlock& pb) noexcept {
    pb.last_access = ++access_clock_;
    pb.frequency += 1u;
}

bool PagedKvCache::evict_one(BlockId& out) {
    std::vector<EvictionCandidate> candidates;
    candidates.reserve(blocks_.size());
    for (std::size_t i = 0; i < blocks_.size(); ++i) {
        const PhysicalBlock& pb = blocks_[i];
        if (pb.in_use && pb.ref_count == 0 && pb.cached) {
            EvictionCandidate c;
            c.block = static_cast<BlockId>(i);
            c.last_access = pb.last_access;
            c.frequency = pb.frequency;
            c.attention_score = pb.attention_score;
            candidates.push_back(c);
        }
    }
    const BlockId victim =
        select_eviction_victim(cfg_.eviction, candidates);
    if (victim == kInvalidBlock || !valid_block(victim)) return false;
    PhysicalBlock& pb = blocks_[victim];
    if (pb.has_prefix) {
        auto it = prefix_cache_.find(pb.prefix_key);
        if (it != prefix_cache_.end() && it->second == victim)
            prefix_cache_.erase(it);
    }
    pb.cached = false;
    pb.has_prefix = false;
    pb.prefix_key = PrefixKey{};
    ++evictions_;
    out = victim;
    return true;
}

Status PagedKvCache::allocate_block(BlockId& out) {
    BlockId id = kInvalidBlock;
    if (!free_list_.empty()) {
        id = free_list_.back();
        free_list_.pop_back();
    } else {
        if (!evict_one(id)) return Status::OutOfMemory;
    }
    if (!valid_block(id)) return Status::InvalidState;
    try {
        PhysicalBlock& pb = blocks_[id];
        reset_block(pb, true);
        pb.in_use = true;
        pb.frequency = 0;
        pb.last_access = ++access_clock_;
        pb.frequency = 1;
    } catch (const std::bad_alloc&) {
        PhysicalBlock& pb = blocks_[id];
        reset_block(pb, false);
        pb.in_use = false;
        free_list_.push_back(id);
        return Status::OutOfMemory;
    }
    ++allocations_;
    out = id;
    return Status::Ok;
}

void PagedKvCache::free_block(BlockId id) {
    if (!valid_block(id)) return;
    PhysicalBlock& pb = blocks_[id];
    if (pb.has_prefix) {
        auto it = prefix_cache_.find(pb.prefix_key);
        if (it != prefix_cache_.end() && it->second == id)
            prefix_cache_.erase(it);
    }
    reset_block(pb, false);
    pb.in_use = false;
    free_list_.push_back(id);
}

void PagedKvCache::decrement_ref(BlockId id) {
    if (!valid_block(id)) return;
    PhysicalBlock& pb = blocks_[id];
    if (pb.ref_count == 0) return;
    pb.ref_count -= 1u;
    if (pb.ref_count == 0 && !pb.cached) free_block(id);
}

Status PagedKvCache::copy_block_for_append(const PhysicalBlock& src,
                                           BlockId src_id,
                                           std::uint32_t keep_tokens,
                                           BlockId& out) {
    (void)src_id;
    BlockId nb = kInvalidBlock;
    Status st = allocate_block(nb);
    if (st != Status::Ok) return st;
    PhysicalBlock& dst = blocks_[nb];
    try {
    dst.filled = keep_tokens;
    dst.attention_score = src.attention_score;
    dst.frequency = 1;
    dst.last_access = ++access_clock_;
    dst.encoded = src.encoded;
    if (codec_.low_rank()) {
        const std::uint32_t L = cfg_.num_layers;
        const std::uint32_t H = cfg_.num_kv_heads;
        const std::uint32_t D = cfg_.head_dim;
        const std::uint32_t B = cfg_.block_size;
        if (!src.staging.empty()) {
            dst.staging = src.staging;
            for (std::uint32_t l = 0; l < L; ++l) {
                for (std::uint32_t kv = 0; kv < 2; ++kv) {
                    for (std::uint32_t t = keep_tokens; t < B; ++t) {
                        for (std::uint32_t h = 0; h < H; ++h) {
                            float* p =
                                dst.staging.data() +
                                ((((static_cast<std::size_t>(l) * 2u + kv) * B +
                                   t) *
                                      H +
                                  h) *
                                 D);
                            std::fill(p, p + D, 0.0f);
                        }
                    }
                }
            }
        } else {
            dst.staging.assign(codec_.staging_floats(), 0.0f);
            codec_.decompress_to_staging(src.encoded.data(), keep_tokens,
                                         dst.staging.data());
        }
    }
    } catch (const std::bad_alloc&) {
        free_block(nb);
        return Status::OutOfMemory;
    }
    out = nb;
    return Status::Ok;
}

Status PagedKvCache::create_sequence(std::uint64_t sequence_id, Sequence& out) {
    if (!initialized_) return Status::InvalidState;
    if (sequences_.find(sequence_id) != sequences_.end())
        return Status::InvalidArgument;
    try {
        Sequence seq;
        seq.id = sequence_id;
        sequences_[sequence_id] = seq;
        out = seq;
    } catch (const std::bad_alloc&) {
        return Status::OutOfMemory;
    }
    return Status::Ok;
}

Status PagedKvCache::fork_sequence(std::uint64_t parent_id,
                                   std::uint64_t child_id, Sequence& out) {
    if (!initialized_) return Status::InvalidState;
    auto it = sequences_.find(parent_id);
    if (it == sequences_.end()) return Status::NotFound;
    if (sequences_.find(child_id) != sequences_.end())
        return Status::InvalidArgument;
    try {
        Sequence child = it->second;
        child.id = child_id;
        for (BlockId id : child.blocks) {
            if (!valid_block(id)) return Status::InvalidState;
            PhysicalBlock& pb = blocks_[id];
            pb.ref_count += 1u;
            touch(pb);
        }
        sequences_[child_id] = child;
        out = child;
    } catch (const std::bad_alloc&) {
        return Status::OutOfMemory;
    }
    return Status::Ok;
}

Status PagedKvCache::release_sequence(std::uint64_t sequence_id) {
    if (!initialized_) return Status::InvalidState;
    auto it = sequences_.find(sequence_id);
    if (it == sequences_.end()) return Status::NotFound;
    for (BlockId id : it->second.blocks) decrement_ref(id);
    sequences_.erase(it);
    return Status::Ok;
}

const Sequence* PagedKvCache::find_sequence(
    std::uint64_t sequence_id) const noexcept {
    auto it = sequences_.find(sequence_id);
    return it == sequences_.end() ? nullptr : &it->second;
}

Sequence* PagedKvCache::find_sequence(std::uint64_t sequence_id) noexcept {
    auto it = sequences_.find(sequence_id);
    return it == sequences_.end() ? nullptr : &it->second;
}

std::vector<std::uint64_t> PagedKvCache::sequence_ids() const {
    std::vector<std::uint64_t> ids;
    ids.reserve(sequences_.size());
    for (const auto& kv : sequences_) ids.push_back(kv.first);
    std::sort(ids.begin(), ids.end());
    return ids;
}

Status PagedKvCache::match_prefix(std::uint64_t sequence_id,
                                  const std::vector<std::int32_t>& prompt_tokens,
                                  std::uint64_t& matched_tokens) {
    if (!initialized_) return Status::InvalidState;
    matched_tokens = 0;
    auto it = sequences_.find(sequence_id);
    if (it == sequences_.end()) return Status::NotFound;
    Sequence& seq = it->second;
    if (!seq.tokens.empty() || !seq.blocks.empty() ||
        !seq.block_hashes.empty())
        return Status::InvalidState;
    const std::uint32_t B = cfg_.block_size;
    const std::size_t full_blocks = prompt_tokens.size() / B;
    if (full_blocks == 0) return Status::Ok;
    std::uint64_t parent = cfg_.hash_seed;
    std::size_t matched_blocks = 0;
    try {
        for (std::size_t depth = 0; depth < full_blocks; ++depth) {
            const std::uint64_t h = hash_prefix_block(
                parent, static_cast<std::uint32_t>(depth),
                prompt_tokens.data() + depth * B, B, cfg_.hash_seed);
            const PrefixKey key{h, static_cast<std::uint32_t>(depth)};
            auto pit = prefix_cache_.find(key);
            bool hit = false;
            BlockId id = kInvalidBlock;
            if (pit != prefix_cache_.end()) {
                id = pit->second;
                if (valid_block(id)) {
                    const PhysicalBlock& pb = blocks_[id];
                    hit = pb.in_use && pb.has_prefix && pb.cached &&
                          pb.prefix_key == key && pb.filled == B;
                }
            }
            if (!hit) {
                ++prefix_misses_;
                break;
            }
            PhysicalBlock& pb = blocks_[id];
            pb.ref_count += 1u;
            touch(pb);
            seq.blocks.push_back(id);
            seq.tokens.insert(seq.tokens.end(),
                              prompt_tokens.begin() + depth * B,
                              prompt_tokens.begin() + (depth + 1) * B);
            seq.block_hashes.push_back(h);
            parent = h;
            ++matched_blocks;
            ++prefix_hits_;
            prefix_hit_tokens_ += B;
        }
    } catch (const std::bad_alloc&) {
        // Roll back partially attached blocks.
        for (std::size_t i = 0; i < matched_blocks; ++i)
            decrement_ref(seq.blocks[i]);
        seq.blocks.clear();
        seq.tokens.clear();
        seq.block_hashes.clear();
        return Status::OutOfMemory;
    }
    matched_tokens = static_cast<std::uint64_t>(matched_blocks) * B;
    return Status::Ok;
}

Status PagedKvCache::register_full_block(Sequence& seq,
                                         std::uint32_t block_idx) {
    const std::uint32_t B = cfg_.block_size;
    if (block_idx >= seq.blocks.size() || seq.tokens.size() <
                                               static_cast<std::size_t>(
                                                   block_idx + 1u) * B)
        return Status::InvalidState;
    const std::uint64_t parent =
        block_idx == 0 ? cfg_.hash_seed : seq.block_hashes[block_idx - 1u];
    const std::uint64_t h =
        hash_prefix_block(parent, block_idx,
                          seq.tokens.data() +
                              static_cast<std::size_t>(block_idx) * B,
                          B, cfg_.hash_seed);
    if (seq.block_hashes.size() <= block_idx)
        seq.block_hashes.resize(static_cast<std::size_t>(block_idx) + 1u, 0);
    seq.block_hashes[block_idx] = h;
    const BlockId id = seq.blocks[block_idx];
    if (!valid_block(id)) return Status::InvalidState;
    PhysicalBlock& pb = blocks_[id];
    if (pb.has_prefix) return Status::Ok;
    const PrefixKey key{h, block_idx};
    if (prefix_cache_.find(key) != prefix_cache_.end()) return Status::Ok;
    if (cfg_.prefix_cache_capacity > 0 &&
        prefix_cache_.size() >= cfg_.prefix_cache_capacity) {
        BlockId victim = kInvalidBlock;
        if (!evict_one(victim)) return Status::Ok;
        free_block(victim);
    }
    try {
        prefix_cache_[key] = id;
    } catch (const std::bad_alloc&) {
        return Status::OutOfMemory;
    }
    pb.has_prefix = true;
    pb.cached = true;
    pb.prefix_key = key;
    return Status::Ok;
}

Status PagedKvCache::append_token(std::uint64_t sequence_id,
                                  std::int32_t token_id, const float* keys,
                                  const float* values) {
    if (!initialized_) return Status::InvalidState;
    if (keys == nullptr || values == nullptr) return Status::InvalidArgument;
    auto it = sequences_.find(sequence_id);
    if (it == sequences_.end()) return Status::NotFound;
    Sequence& seq = it->second;
    const std::uint32_t B = cfg_.block_size;
    const std::size_t pos = seq.tokens.size();
    const std::uint32_t token_in = static_cast<std::uint32_t>(pos % B);
    const std::uint32_t block_idx = static_cast<std::uint32_t>(pos / B);

    BlockId id = kInvalidBlock;
    if (token_in == 0) {
        Status st = allocate_block(id);
        if (st != Status::Ok) return st;
        try {
            seq.blocks.push_back(id);
        } catch (const std::bad_alloc&) {
            free_block(id);
            return Status::OutOfMemory;
        }
    } else {
        if (block_idx >= seq.blocks.size()) return Status::InvalidState;
        id = seq.blocks[block_idx];
        if (!valid_block(id)) return Status::InvalidState;
        PhysicalBlock& pbcur = blocks_[id];
        if (pbcur.ref_count > 1u || pbcur.cached ||
            pbcur.filled != token_in) {
            BlockId nb = kInvalidBlock;
            Status st = copy_block_for_append(pbcur, id, token_in, nb);
            if (st != Status::Ok) return st;
            decrement_ref(id);
            id = nb;
            seq.blocks[block_idx] = nb;
        }
        blocks_[id].ref_count = std::max<std::uint32_t>(
            blocks_[id].ref_count, 1u);
    }

    PhysicalBlock& pb = blocks_[id];
    if (pb.ref_count == 0) pb.ref_count = 1;
    if (codec_.low_rank()) {
        if (pb.staging.empty()) {
            pb.staging.assign(codec_.staging_floats(), 0.0f);
            if (token_in > 0) {
                codec_.decompress_to_staging(pb.encoded.data(), token_in,
                                             pb.staging.data());
            }
        }
        codec_.write_staging_token(pb.staging.data(), token_in, keys, values);
        pb.filled = token_in + 1u;
        if (pb.filled == B) {
            codec_.compress_staging(pb.staging.data(), pb.encoded.data());
            std::vector<float>().swap(pb.staging);
        }
    } else {
        codec_.encode_token(pb.encoded.data(), token_in, keys, values);
        pb.filled = token_in + 1u;
    }
    touch(pb);
    try {
        seq.tokens.push_back(token_id);
    } catch (const std::bad_alloc&) {
        // Roll back the token slot logically and drop a newly allocated block.
        if (pb.filled > 0) pb.filled -= 1u;
        if (token_in == 0 && !seq.blocks.empty() &&
            seq.blocks.back() == id) {
            seq.blocks.pop_back();
            decrement_ref(id);
        }
        return Status::OutOfMemory;
    }
    if (pb.filled == B) {
        Status st = register_full_block(seq, block_idx);
        if (st != Status::Ok) return st;
    }
    return Status::Ok;
}

Status PagedKvCache::truncate_sequence(std::uint64_t sequence_id,
                                       std::uint32_t new_length) {
    if (!initialized_) return Status::InvalidState;
    auto it = sequences_.find(sequence_id);
    if (it == sequences_.end()) return Status::NotFound;
    Sequence& seq = it->second;
    if (new_length > seq.tokens.size()) return Status::InvalidArgument;
    if (new_length == seq.tokens.size()) return Status::Ok;
    const std::uint32_t B = cfg_.block_size;
    const std::size_t keep_blocks =
        (static_cast<std::size_t>(new_length) + B - 1u) / B;
    for (std::size_t i = seq.blocks.size(); i > keep_blocks; --i)
        decrement_ref(seq.blocks[i - 1u]);
    seq.blocks.resize(keep_blocks);
    seq.tokens.resize(new_length);
    const std::size_t full_blocks = new_length / B;
    if (seq.block_hashes.size() > full_blocks)
        seq.block_hashes.resize(full_blocks);
    return Status::Ok;
}

BlockId PagedKvCache::block_for_token(const Sequence& seq,
                                      std::uint32_t position) const noexcept {
    if (cfg_.block_size == 0) return kInvalidBlock;
    const std::size_t idx = position / cfg_.block_size;
    if (idx >= seq.blocks.size()) return kInvalidBlock;
    return seq.blocks[idx];
}

std::uint32_t PagedKvCache::block_filled(BlockId block) const noexcept {
    if (!valid_block(block)) return 0;
    return blocks_[block].filled;
}

std::uint32_t PagedKvCache::block_ref_count(BlockId block) const noexcept {
    if (!valid_block(block)) return 0;
    return blocks_[block].ref_count;
}

bool PagedKvCache::block_is_cached(BlockId block) const noexcept {
    if (!valid_block(block)) return false;
    return blocks_[block].in_use && blocks_[block].cached;
}

Status PagedKvCache::read_token(std::uint64_t sequence_id,
                                std::uint32_t position, float* keys_out,
                                float* values_out) const {
    if (!initialized_) return Status::InvalidState;
    if (keys_out == nullptr || values_out == nullptr)
        return Status::InvalidArgument;
    auto it = sequences_.find(sequence_id);
    if (it == sequences_.end()) return Status::NotFound;
    const Sequence& seq = it->second;
    if (position >= seq.tokens.size()) return Status::InvalidArgument;
    const std::uint32_t B = cfg_.block_size;
    const std::size_t block_idx = position / B;
    if (block_idx >= seq.blocks.size()) return Status::InvalidState;
    const BlockId id = seq.blocks[block_idx];
    if (!valid_block(id)) return Status::InvalidState;
    const PhysicalBlock& pb = blocks_[id];
    const std::uint32_t token_in = position % B;
    if (token_in >= pb.filled) return Status::InvalidState;
    if (codec_.low_rank() && !pb.staging.empty()) {
        const std::uint32_t L = cfg_.num_layers;
        const std::uint32_t H = cfg_.num_kv_heads;
        const std::uint32_t D = cfg_.head_dim;
        for (std::uint32_t l = 0; l < L; ++l) {
            for (std::uint32_t kv = 0; kv < 2; ++kv) {
                float* dst_all = kv == 0 ? keys_out : values_out;
                for (std::uint32_t h = 0; h < H; ++h) {
                    const float* src =
                        pb.staging.data() +
                        ((((static_cast<std::size_t>(l) * 2u + kv) * B +
                           token_in) *
                              H +
                          h) *
                         D);
                    float* dst =
                        dst_all + (static_cast<std::size_t>(l) * H + h) * D;
                    std::copy(src, src + D, dst);
                }
            }
        }
        return Status::Ok;
    }
    codec_.decode_token(pb.encoded.data(), token_in, keys_out, values_out);
    return Status::Ok;
}

Status PagedKvCache::record_attention(BlockId block, float score) {
    if (!initialized_) return Status::InvalidState;
    if (!valid_block(block) || !blocks_[block].in_use)
        return Status::NotFound;
    PhysicalBlock& pb = blocks_[block];
    update_attention_ema(pb.attention_score, score, cfg_.attention_decay);
    if (attention_hook_) attention_hook_(block, score);
    return Status::Ok;
}

Status PagedKvCache::record_attention(const std::vector<BlockId>& blocks,
                                      const float* scores, std::size_t count) {
    if (!initialized_) return Status::InvalidState;
    if (scores == nullptr && count != 0) return Status::InvalidArgument;
    if (blocks.size() < count) return Status::InvalidArgument;
    for (std::size_t i = 0; i < count; ++i) {
        Status st = record_attention(blocks[i], scores[i]);
        if (st != Status::Ok) return st;
    }
    return Status::Ok;
}

void PagedKvCache::set_attention_hook(
    std::function<void(BlockId, float)> hook) {
    attention_hook_ = std::move(hook);
}

KvCacheStats PagedKvCache::stats() const {
    KvCacheStats s;
    s.total_blocks = blocks_.size();
    std::uint64_t in_use = 0;
    for (const PhysicalBlock& pb : blocks_) {
        if (!pb.in_use) continue;
        ++in_use;
        if (pb.ref_count > 0) ++s.active_blocks;
        if (pb.ref_count == 0 && pb.cached) ++s.cached_blocks;
        if (pb.ref_count > 1) ++s.shared_blocks;
    }
    s.free_blocks = s.total_blocks >= in_use ? s.total_blocks - in_use : 0;
    s.used_tokens = 0;
    for (const auto& kv : sequences_)
        s.used_tokens += kv.second.tokens.size();
    s.sequence_count = sequences_.size();
    s.prefix_entries = prefix_cache_.size();
    s.prefix_hits = prefix_hits_;
    s.prefix_misses = prefix_misses_;
    s.prefix_hit_tokens = prefix_hit_tokens_;
    s.allocations = allocations_;
    s.evictions = evictions_;
    s.block_bytes = codec_.block_bytes();
    s.raw_block_bytes = codec_.raw_block_bytes();
    s.pool_bytes = s.total_blocks * s.block_bytes;
    s.raw_pool_bytes = s.total_blocks * s.raw_block_bytes;
    s.in_use_bytes = in_use * s.block_bytes;
    return s;
}

Status PagedKvCache::reset() {
    if (!initialized_) return Status::InvalidState;
    sequences_.clear();
    prefix_cache_.clear();
    free_list_.clear();
    for (std::uint32_t i = 0; i < blocks_.size(); ++i) {
        reset_block(blocks_[i], false);
        blocks_[i].in_use = false;
        free_list_.push_back(
            static_cast<BlockId>(blocks_.size() - 1u - i));
    }
    access_clock_ = 0;
    allocations_ = 0;
    evictions_ = 0;
    prefix_hits_ = 0;
    prefix_misses_ = 0;
    prefix_hit_tokens_ = 0;
    return Status::Ok;
}

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan
