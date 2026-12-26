#include "fastweight_hooks.hpp"

#include <cmath>

namespace qwan::train::fastweights {

namespace {

bool fail(FastWeightError* err, const char* code, const std::string& msg) {
    if (err != nullptr) {
        err->code = code;
        err->message = msg;
    }
    return false;
}

}  // namespace

bool FastWeightKvBridge::bind_layer(uint32_t layer, uint32_t entry_id,
                                    FastWeightError* error) {
    if (store_ == nullptr) {
        return fail(error, "fast_weight_disabled", "KV bridge has no store");
    }
    if (!store_->has_entry(entry_id)) {
        return fail(error, "bad_fast_weight_id", "entry id out of range");
    }
    bindings_[layer] = entry_id;
    return true;
}

bool FastWeightKvBridge::unbind_layer(uint32_t layer) {
    return bindings_.erase(layer) > 0;
}

int FastWeightKvBridge::entry_for_layer(uint32_t layer) const {
    auto it = bindings_.find(layer);
    if (it == bindings_.end()) {
        return -1;
    }
    return static_cast<int>(it->second);
}

FastWeightWriteResult FastWeightKvBridge::on_kv_append(uint32_t layer, const float* key,
                                                       std::size_t key_len,
                                                       const float* value,
                                                       std::size_t value_len) {
    FastWeightWriteResult r;
    if (store_ == nullptr) {
        r.error = "fast_weight_disabled";
        return r;
    }
    auto it = bindings_.find(layer);
    if (it == bindings_.end()) {
        r.error = "bad_fast_weight_id";
        return r;
    }
    return store_->write(it->second, key, key_len, value, value_len);
}

FastWeightReadResult FastWeightKvBridge::read_layer(uint32_t layer, const float* query,
                                                    std::size_t query_len, float* out,
                                                    std::size_t out_len) {
    FastWeightReadResult r;
    if (store_ == nullptr) {
        r.error = "fast_weight_disabled";
        return r;
    }
    auto it = bindings_.find(layer);
    if (it == bindings_.end()) {
        r.error = "bad_fast_weight_id";
        return r;
    }
    return store_->read(it->second, query, query_len, out, out_len);
}

void FastWeightKvBridge::on_kv_reset(uint32_t layer) {
    if (store_ != nullptr) {
        store_->notify_kv_reset(layer);
    }
}

void FastWeightKvBridge::on_kv_slot_reset(uint32_t layer, uint32_t entry_id) {
    if (store_ == nullptr) {
        return;
    }
    auto it = bindings_.find(layer);
    if (it != bindings_.end() && it->second == entry_id) {
        store_->reset_entry(entry_id);
    }
}

bool FastWeightLatentAdapter::bind_entry(uint32_t entry_id, FastWeightError* error) {
    if (store_ == nullptr) {
        return fail(error, "fast_weight_disabled", "latent adapter has no store");
    }
    if (!store_->has_entry(entry_id)) {
        return fail(error, "bad_fast_weight_id", "entry id out of range");
    }
    entry_id_ = entry_id;
    bound_ = true;
    return true;
}

FastWeightReadResult FastWeightLatentAdapter::read_modulation(const float* latent,
                                                              std::size_t latent_len,
                                                              float* out,
                                                              std::size_t out_len) {
    FastWeightReadResult r;
    if (store_ == nullptr) {
        r.error = "fast_weight_disabled";
        return r;
    }
    if (!bound_) {
        r.error = "bad_fast_weight_id";
        return r;
    }
    return store_->read(entry_id_, latent, latent_len, out, out_len);
}

FastWeightWriteResult FastWeightLatentAdapter::write_transition(const float* latent_pre,
                                                                std::size_t pre_len,
                                                                const float* latent_post,
                                                                std::size_t post_len) {
    FastWeightWriteResult r;
    if (store_ == nullptr) {
        r.error = "fast_weight_disabled";
        return r;
    }
    if (!bound_) {
        r.error = "bad_fast_weight_id";
        return r;
    }
    return store_->write(entry_id_, latent_pre, pre_len, latent_post, post_len);
}

FastWeightReadResult FastWeightLatentAdapter::modulate_hidden(const float* latent,
                                                              std::size_t latent_len,
                                                              float* hidden,
                                                              std::size_t hidden_len,
                                                              float alpha) {
    FastWeightReadResult r;
    if (store_ == nullptr) {
        r.error = "fast_weight_disabled";
        return r;
    }
    if (!bound_) {
        r.error = "bad_fast_weight_id";
        return r;
    }
    if (hidden == nullptr || !std::isfinite(alpha)) {
        r.error = "bad_fast_weight_arg";
        return r;
    }
    const FastWeightEntry* entry = store_->entry_at(entry_id_);
    if (entry == nullptr) {
        r.error = "bad_fast_weight_id";
        return r;
    }
    if (entry->config().value_dim != hidden_len) {
        r.error = "bad_fast_weight_dim";
        return r;
    }
    std::vector<float> mod(hidden_len, 0.0f);
    r = store_->read(entry_id_, latent, latent_len, mod.data(), mod.size());
    if (!r.ok) {
        return r;
    }
    for (std::size_t i = 0; i < hidden_len; ++i) {
        hidden[i] += alpha * mod[i];
    }
    return r;
}

}  // namespace qwan::train::fastweights
