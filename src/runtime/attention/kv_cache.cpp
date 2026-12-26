#include "kv_cache.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <new>

namespace qwan {
namespace runtime {
namespace attention {

namespace {

bool mul_overflow(std::size_t a, std::size_t b, std::size_t& out) {
    if (a != 0 && b > std::numeric_limits<std::size_t>::max() / a)
        return true;
    out = a * b;
    return false;
}

}  // namespace

bool KvCache::valid_layer_slot(int layer, int slot) const {
    return layer >= 0 && layer < cfg_.num_layers && slot >= 0 &&
           slot < cfg_.max_batch;
}

std::size_t KvCache::layer_slot_stride() const {
    return static_cast<std::size_t>(cfg_.num_kv_heads) *
           static_cast<std::size_t>(cfg_.head_dim);
}

std::size_t KvCache::slot_stride() const {
    return capacity_ * layer_slot_stride();
}

std::size_t& KvCache::len_ref(int layer, int slot) {
    return lengths_[static_cast<std::size_t>(layer) *
                        static_cast<std::size_t>(cfg_.max_batch) +
                    static_cast<std::size_t>(slot)];
}

std::size_t KvCache::len_ref(int layer, int slot) const {
    return lengths_[static_cast<std::size_t>(layer) *
                        static_cast<std::size_t>(cfg_.max_batch) +
                    static_cast<std::size_t>(slot)];
}

Status KvCache::initialize(const KvCacheConfig& cfg) {
    if (cfg.num_layers <= 0 || cfg.num_kv_heads <= 0 || cfg.head_dim <= 0 ||
        cfg.max_batch <= 0)
        return Status::InvalidArgument;
    std::size_t cap = cfg.initial_capacity;
    if (cap == 0) cap = 1;
    if (cfg.max_capacity != 0 && cap > cfg.max_capacity)
        return Status::OutOfMemory;

    std::size_t row = 0;
    std::size_t per_layer = 0;
    std::size_t total_storage = 0;
    if (mul_overflow(static_cast<std::size_t>(cfg.num_kv_heads),
                     static_cast<std::size_t>(cfg.head_dim), row) ||
        mul_overflow(row, cap, per_layer) ||
        mul_overflow(per_layer, static_cast<std::size_t>(cfg.max_batch),
                     per_layer) ||
        mul_overflow(per_layer, static_cast<std::size_t>(cfg.num_layers),
                     total_storage))
        return Status::OutOfMemory;
    (void)total_storage;

    try {
        std::vector<std::vector<float>> keys(
            static_cast<std::size_t>(cfg.num_layers));
        std::vector<std::vector<float>> vals(
            static_cast<std::size_t>(cfg.num_layers));
        for (int l = 0; l < cfg.num_layers; ++l) {
            keys[static_cast<std::size_t>(l)].assign(per_layer, 0.0f);
            vals[static_cast<std::size_t>(l)].assign(per_layer, 0.0f);
        }
        std::vector<std::size_t> lengths(
            static_cast<std::size_t>(cfg.num_layers) *
                static_cast<std::size_t>(cfg.max_batch),
            0);
        keys_.swap(keys);
        values_.swap(vals);
        lengths_.swap(lengths);
    } catch (const std::bad_alloc&) {
        return Status::OutOfMemory;
    }
    cfg_ = cfg;
    capacity_ = cap;
    initialized_ = true;
    return Status::Ok;
}

Status KvCache::reserve(std::size_t capacity_tokens) {
    if (!initialized_) return Status::InvalidState;
    if (capacity_tokens <= capacity_) return Status::Ok;
    if (cfg_.max_capacity != 0 && capacity_tokens > cfg_.max_capacity)
        return Status::OutOfMemory;

    const std::size_t vec_elems =
        static_cast<std::size_t>(cfg_.max_batch) * capacity_tokens *
        layer_slot_stride();
    try {
        std::vector<std::vector<float>> new_keys(
            static_cast<std::size_t>(cfg_.num_layers));
        std::vector<std::vector<float>> new_vals(
            static_cast<std::size_t>(cfg_.num_layers));
        for (int l = 0; l < cfg_.num_layers; ++l) {
            new_keys[static_cast<std::size_t>(l)].assign(vec_elems, 0.0f);
            new_vals[static_cast<std::size_t>(l)].assign(vec_elems, 0.0f);
        }
        const std::size_t row = layer_slot_stride();
        for (int l = 0; l < cfg_.num_layers; ++l) {
            const std::size_t li = static_cast<std::size_t>(l);
            for (int s = 0; s < cfg_.max_batch; ++s) {
                const std::size_t len = len_ref(l, s);
                if (len == 0) continue;
                const std::size_t old_off =
                    static_cast<std::size_t>(s) * capacity_ * row;
                const std::size_t new_off =
                    static_cast<std::size_t>(s) * capacity_tokens * row;
                const std::size_t bytes = len * row;
                std::copy_n(keys_[li].data() + old_off, bytes,
                            new_keys[li].data() + new_off);
                std::copy_n(values_[li].data() + old_off, bytes,
                            new_vals[li].data() + new_off);
            }
        }
        keys_.swap(new_keys);
        values_.swap(new_vals);
    } catch (const std::bad_alloc&) {
        return Status::OutOfMemory;
    }
    capacity_ = capacity_tokens;
    return Status::Ok;
}

Status KvCache::append(int layer, int slot, const TensorView& keys,
                       const TensorView& values) {
    if (!initialized_) return Status::InvalidState;
    if (!valid_layer_slot(layer, slot)) return Status::InvalidArgument;
    if (!keys.valid() || !values.valid()) return Status::InvalidArgument;
    if (keys.numel() != values.numel()) return Status::ShapeMismatch;

    const std::size_t row = layer_slot_stride();
    if (keys.numel() == 0) return Status::Ok;
    if (keys.numel() % row != 0) return Status::ShapeMismatch;
    const std::size_t hkv = static_cast<std::size_t>(cfg_.num_kv_heads);
    const std::size_t d = static_cast<std::size_t>(cfg_.head_dim);
    if ((keys.ndim() == 3 &&
         (keys.shape[1] != hkv || keys.shape[2] != d)) ||
        (keys.ndim() == 2 && keys.shape[1] != hkv * d) ||
        (values.ndim() == 3 &&
         (values.shape[1] != hkv || values.shape[2] != d)) ||
        (values.ndim() == 2 && values.shape[1] != hkv * d))
        return Status::ShapeMismatch;

    const std::size_t tokens = keys.numel() / row;
    const std::size_t old = len_ref(layer, slot);
    if (tokens > std::numeric_limits<std::size_t>::max() - old)
        return Status::OutOfMemory;
    const std::size_t needed = old + tokens;
    if (needed > capacity_) {
        std::size_t new_cap = capacity_;
        if (new_cap > std::numeric_limits<std::size_t>::max() / 2)
            new_cap = needed;
        else
            new_cap = std::max(needed, new_cap * 2);
        if (cfg_.max_capacity != 0) {
            if (needed > cfg_.max_capacity) return Status::OutOfMemory;
            new_cap = std::min(new_cap, cfg_.max_capacity);
            if (new_cap < needed) new_cap = needed;
        }
        const Status rs = reserve(new_cap);
        if (!is_ok(rs)) return rs;
    }

    const std::size_t li = static_cast<std::size_t>(layer);
    const std::size_t off =
        (static_cast<std::size_t>(slot) * capacity_ + old) * row;
    std::copy_n(keys.data, keys.numel(), keys_[li].data() + off);
    std::copy_n(values.data, values.numel(), values_[li].data() + off);
    len_ref(layer, slot) = needed;
    return Status::Ok;
}

Status KvCache::append_token(int layer, int slot, const float* key,
                             const float* value) {
    if (!initialized_) return Status::InvalidState;
    if (!valid_layer_slot(layer, slot)) return Status::InvalidArgument;
    if (!key || !value) return Status::InvalidArgument;
    const std::size_t hkv = static_cast<std::size_t>(cfg_.num_kv_heads);
    const std::size_t d = static_cast<std::size_t>(cfg_.head_dim);
    TensorView kv(key, {1, hkv, d});
    TensorView vv(value, {1, hkv, d});
    return append(layer, slot, kv, vv);
}

int64_t KvCache::layer_length(int layer, int slot) const {
    if (!initialized_ || !valid_layer_slot(layer, slot)) return -1;
    return static_cast<int64_t>(len_ref(layer, slot));
}

int64_t KvCache::slot_used_tokens(int slot) const {
    if (!initialized_ || slot < 0 || slot >= cfg_.max_batch) return -1;
    int64_t total = 0;
    for (int l = 0; l < cfg_.num_layers; ++l)
        total += static_cast<int64_t>(len_ref(l, slot));
    return total;
}

const float* KvCache::keys_for(int layer, int slot) const {
    if (!initialized_ || !valid_layer_slot(layer, slot)) return nullptr;
    const std::size_t li = static_cast<std::size_t>(layer);
    const std::size_t off = static_cast<std::size_t>(slot) * slot_stride();
    return keys_[li].data() + off;
}

const float* KvCache::values_for(int layer, int slot) const {
    if (!initialized_ || !valid_layer_slot(layer, slot)) return nullptr;
    const std::size_t li = static_cast<std::size_t>(layer);
    const std::size_t off = static_cast<std::size_t>(slot) * slot_stride();
    return values_[li].data() + off;
}

void KvCache::reset() {
    if (!initialized_) return;
    std::fill(lengths_.begin(), lengths_.end(), 0);
}

void KvCache::reset_slot(int slot) {
    if (!initialized_ || slot < 0 || slot >= cfg_.max_batch) return;
    for (int l = 0; l < cfg_.num_layers; ++l) len_ref(l, slot) = 0;
}

void KvCache::reset_layer(int layer) {
    if (!initialized_ || layer < 0 || layer >= cfg_.num_layers) return;
    for (int s = 0; s < cfg_.max_batch; ++s) len_ref(layer, s) = 0;
}

KvCacheStats KvCache::stats() const {
    KvCacheStats st;
    if (!initialized_) return st;
    const std::size_t row = layer_slot_stride();
    const std::size_t layers = static_cast<std::size_t>(cfg_.num_layers);
    const std::size_t slots = static_cast<std::size_t>(cfg_.max_batch);
    st.layers = layers;
    st.slots = slots;
    st.capacity_tokens_per_slot = capacity_;
    st.total_allocated_tokens = layers * slots * capacity_;
    std::size_t used_tokens = 0;
    for (std::size_t len : lengths_) used_tokens += len;
    st.used_tokens = used_tokens;

    std::size_t kv_alloc_bytes = 0;
    for (std::size_t l = 0; l < keys_.size(); ++l)
        kv_alloc_bytes +=
            (keys_[l].size() + values_[l].size()) * sizeof(float);
    const std::size_t meta_bytes = lengths_.size() * sizeof(std::size_t);
    const std::size_t used_kv_bytes =
        used_tokens * row * sizeof(float) * 2;
    st.allocated_bytes = kv_alloc_bytes + meta_bytes;
    st.used_bytes = used_kv_bytes + meta_bytes;
    return st;
}

Status kv_cache_attention_forward(const AttentionConfig& cfg,
                                  const KvCache& cache, int layer, int slot,
                                  const TensorView& q_current,
                                  const MutableTensorView& out,
                                  const uint8_t* key_padding,
                                  std::size_t key_padding_len,
                                  float* attn_weights_out) {
    if (!is_valid_config(cfg)) return Status::InvalidArgument;
    if (!cache.initialized()) return Status::InvalidState;
    const KvCacheConfig& kc = cache.config();
    if (cfg.resolve_kv_heads() != kc.num_kv_heads ||
        cfg.head_dim != kc.head_dim)
        return Status::ShapeMismatch;
    if (cache.keys_for(layer, slot) == nullptr)
        return Status::InvalidArgument;
    if (!q_current.valid() || !out.valid()) return Status::InvalidArgument;
    if (q_current.ndim() != 3 ||
        static_cast<int64_t>(q_current.shape[1]) != cfg.num_heads ||
        static_cast<int64_t>(q_current.shape[2]) != cfg.head_dim)
        return Status::ShapeMismatch;
    const int64_t Tq = static_cast<int64_t>(q_current.shape[0]);
    const int64_t H = cfg.num_heads;
    const int64_t Hkv = cfg.resolve_kv_heads();
    const int64_t D = cfg.head_dim;
    const int64_t group = H / Hkv;
    if (out.numel() != static_cast<std::size_t>(Tq * H * D))
        return Status::ShapeMismatch;

    const int64_t Tk = cache.layer_length(layer, slot);
    if (Tk < Tq) return Status::InvalidArgument;
    if (key_padding != nullptr && key_padding_len != static_cast<std::size_t>(Tk))
        return Status::InvalidArgument;

    std::fill(out.data, out.data + out.numel(), 0.0f);
    if (Tq == 0) return Status::Ok;

    const float* kbase = cache.keys_for(layer, slot);
    const float* vbase = cache.values_for(layer, slot);
    const float scale = cfg.resolved_scale();
    const int64_t past = Tk - Tq;
    std::vector<float> logits(static_cast<std::size_t>(Tk));
    std::vector<float> probs(static_cast<std::size_t>(Tk));

    for (int64_t h = 0; h < H; ++h) {
        const int64_t kvh = h / group;
        for (int64_t i = 0; i < Tq; ++i) {
            const float* qrow =
                q_current.data + (i * H + h) * D;
            const int64_t qpos = past + i;
            float maxv = -std::numeric_limits<float>::infinity();
            for (int64_t j = 0; j < Tk; ++j) {
                bool blocked = false;
                if (cfg.causal && j > qpos) blocked = true;
                if (!blocked && key_padding != nullptr &&
                    key_padding[static_cast<std::size_t>(j)] != 0)
                    blocked = true;
                float val = -std::numeric_limits<float>::infinity();
                if (!blocked) {
                    const float* krow = kbase + (j * Hkv + kvh) * D;
                    float dot = 0.0f;
                    for (int64_t d = 0; d < D; ++d)
                        dot += qrow[d] * krow[d];
                    val = dot * scale;
                }
                logits[static_cast<std::size_t>(j)] = val;
                if (val > maxv) maxv = val;
            }
            float sum = 0.0f;
            if (maxv != -std::numeric_limits<float>::infinity() &&
                std::isfinite(maxv)) {
                for (int64_t j = 0; j < Tk; ++j) {
                    const float v = logits[static_cast<std::size_t>(j)];
                    if (v == -std::numeric_limits<float>::infinity()) {
                        probs[static_cast<std::size_t>(j)] = 0.0f;
                    } else {
                        const float e = std::exp(v - maxv);
                        probs[static_cast<std::size_t>(j)] = e;
                        sum += e;
                    }
                }
                if (!(sum > 0.0f) || !std::isfinite(sum)) {
                    std::fill(probs.begin(), probs.end(), 0.0f);
                } else {
                    const float inv = 1.0f / sum;
                    const float drop = cfg.dropout;
                    const float inv_keep =
                        drop > 0.0f ? (1.0f / (1.0f - drop)) : 1.0f;
                    for (int64_t j = 0; j < Tk; ++j) {
                        float p = probs[static_cast<std::size_t>(j)] * inv;
                        if (drop > 0.0f && p > 0.0f) {
                            const float u = deterministic_uniform(
                                cfg.dropout_seed,
                                static_cast<uint64_t>(slot),
                                static_cast<uint64_t>(h),
                                static_cast<uint64_t>(i),
                                static_cast<uint64_t>(j));
                            if (u < drop)
                                p = 0.0f;
                            else
                                p *= inv_keep;
                        }
                        probs[static_cast<std::size_t>(j)] = p;
                    }
                }
            } else {
                std::fill(probs.begin(), probs.end(), 0.0f);
            }

            if (attn_weights_out != nullptr) {
                float* wrow = attn_weights_out +
                              static_cast<std::size_t>((h * Tq + i) * Tk);
                for (int64_t j = 0; j < Tk; ++j)
                    wrow[j] = probs[static_cast<std::size_t>(j)];
            }
            float* orow = out.data + (i * H + h) * D;
            for (int64_t j = 0; j < Tk; ++j) {
                const float p = probs[static_cast<std::size_t>(j)];
                if (p == 0.0f) continue;
                const float* vrow = vbase + (j * Hkv + kvh) * D;
                for (int64_t d = 0; d < D; ++d) orow[d] += p * vrow[d];
            }
        }
    }
    return Status::Ok;
}

}  // namespace attention
}  // namespace runtime
}  // namespace qwan
