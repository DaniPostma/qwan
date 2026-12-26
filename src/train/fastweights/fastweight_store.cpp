#include "fastweight_store.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <unordered_set>

namespace qwan::train::fastweights {

namespace {

bool fail(FastWeightError* err, const char* code, const std::string& msg) {
    if (err != nullptr) {
        err->code = code;
        err->message = msg;
    }
    return false;
}

FastWeightError make_error(const char* code, const std::string& msg) {
    FastWeightError e;
    e.code = code;
    e.message = msg;
    return e;
}

bool finite_vec(const std::vector<float>& v) {
    for (float x : v) {
        if (!std::isfinite(x)) {
            return false;
        }
    }
    return true;
}

}  // namespace

FastWeightStore::FastWeightStore(FastWeightConfig config) {
    FastWeightError err;
    if (!configure(config, &err)) {
        // Fall back to safe defaults if the supplied configuration is invalid;
        // callers needing diagnostics should call configure() explicitly.
        cfg_ = FastWeightConfig{};
    }
}

bool FastWeightStore::configure(const FastWeightConfig& config, FastWeightError* error) {
    if (!validate_fastweight_config(config, error)) {
        return false;
    }
    if (entries_.size() > config.max_entries) {
        return fail(error, "bad_fast_weight_config",
                    "existing entry count exceeds new max_entries");
    }
    uint64_t total = 0;
    for (const auto& e : entries_) {
        if (!validate_entry_config(e.config(), config, error)) {
            return false;
        }
        const MemoryAccounting a = e.memory_accounting();
        total += a.total_bytes();
        if (config.max_memory_bytes != 0 && total > config.max_memory_bytes) {
            return fail(error, "fast_weight_memory",
                        "existing entries exceed new max_memory_bytes");
        }
    }
    cfg_ = config;
    recompute_peak_memory();
    return true;
}

int FastWeightStore::find_entry(const std::string& name) const {
    for (std::size_t i = 0; i < entries_.size(); ++i) {
        if (entries_[i].config().name == name) {
            return static_cast<int>(i);
        }
    }
    return -1;
}

FastWeightEntry* FastWeightStore::entry_at(uint32_t entry_id) {
    if (entry_id >= entries_.size()) {
        return nullptr;
    }
    return &entries_[entry_id];
}

const FastWeightEntry* FastWeightStore::entry_at(uint32_t entry_id) const {
    if (entry_id >= entries_.size()) {
        return nullptr;
    }
    return &entries_[entry_id];
}

void FastWeightStore::recompute_peak_memory() {
    const MemoryAccounting a = memory_accounting();
    if (a.total_bytes() > peak_memory_bytes_) {
        peak_memory_bytes_ = a.total_bytes();
    }
}

bool FastWeightStore::add_entry(FastWeightEntryConfig entry_config, uint32_t* out_id,
                                FastWeightError* error) {
    if (entries_.size() >= cfg_.max_entries) {
        return fail(error, "fast_weight_capacity", "max_entries reached");
    }
    if (!entry_config.name.empty()) {
        for (const auto& e : entries_) {
            if (e.config().name == entry_config.name) {
                return fail(error, "bad_fast_weight_entry", "duplicate entry name");
            }
        }
    }
    entry_config = FastWeightEntryConfigBuilder::resolve(entry_config, cfg_);
    if (entry_config.max_memory_bytes == 0) {
        entry_config.max_memory_bytes = cfg_.max_memory_bytes;
    }
    if (!validate_entry_config(entry_config, cfg_, error)) {
        return false;
    }
    if (entries_.size() >= std::numeric_limits<uint32_t>::max()) {
        return fail(error, "fast_weight_capacity", "entry id space exhausted");
    }
    FastWeightEntry entry(entry_config);
    if (!entry.initialize(error)) {
        return false;
    }
    const MemoryAccounting ea = entry.memory_accounting();
    if (ea.total_bytes() > entry_config.max_memory_bytes) {
        return fail(error, "fast_weight_memory", "entry exceeds per-entry max_memory_bytes");
    }
    const MemoryAccounting total = memory_accounting();
    if (total.total_bytes() + ea.total_bytes() > cfg_.max_memory_bytes) {
        return fail(error, "fast_weight_memory", "store exceeds max_memory_bytes");
    }
    entries_.push_back(std::move(entry));
    recompute_peak_memory();
    if (out_id != nullptr) {
        *out_id = static_cast<uint32_t>(entries_.size() - 1);
    }
    return true;
}

bool FastWeightStore::remove_entry(uint32_t entry_id, FastWeightError* error) {
    if (entry_id >= entries_.size()) {
        return fail(error, "bad_fast_weight_id", "entry id out of range");
    }
    entries_.erase(entries_.begin() + static_cast<std::ptrdiff_t>(entry_id));
    recompute_peak_memory();
    return true;
}

std::size_t FastWeightStore::prune_ephemeral() {
    const std::size_t before = entries_.size();
    entries_.erase(std::remove_if(entries_.begin(), entries_.end(),
                                  [](const FastWeightEntry& e) {
                                      return e.config().mode == FastWeightMode::Ephemeral;
                                  }),
                   entries_.end());
    recompute_peak_memory();
    return before - entries_.size();
}

bool FastWeightStore::budget_ok(uint64_t ops, FastWeightError* error, bool count_rejection) {
    bool ok = true;
    if (ops > cfg_.max_compute_ops_per_step) {
        ok = false;
    } else if (step_flops_ > cfg_.max_compute_ops_per_step - ops) {
        ok = false;
    }
    if (!ok) {
        if (count_rejection) {
            ++compute_.rejected_calls;
            ++stats_.budget_rejections;
        }
        fail(error, "fast_weight_budget", "compute budget exceeded for inference step");
        return false;
    }
    return true;
}

FastWeightReadResult FastWeightStore::read(uint32_t entry_id, const float* key,
                                           std::size_t key_len, float* out,
                                           std::size_t out_len) {
    FastWeightReadResult result;
    if (!cfg_.enabled) {
        result.error = "fast_weight_disabled";
        return result;
    }
    if (entry_id >= entries_.size()) {
        result.error = "bad_fast_weight_id";
        return result;
    }
    FastWeightEntry& entry = entries_[entry_id];
    FastWeightError err;
    if (key == nullptr || out == nullptr || key_len != entry.config().key_dim ||
        out_len != entry.config().value_dim) {
        result.error = "bad_fast_weight_dim";
        return result;
    }
    const uint64_t ops = entry.estimate_read_flops();
    if (!budget_ok(ops, &err, true)) {
        result.error = err.code;
        return result;
    }
    if (hooks_.on_before_read) {
        hooks_.on_before_read(entry_id, FloatView(key, key_len));
    }
    if (!entry.read_effective(key, key_len, out, out_len, &err)) {
        result.error = err.code;
        return result;
    }
    const double norm_sq = [&]() {
        double s = 0.0;
        for (std::size_t i = 0; i < out_len; ++i) {
            s += static_cast<double>(out[i]) * static_cast<double>(out[i]);
        }
        return s;
    }();
    result.ok = true;
    result.norm = static_cast<float>(std::sqrt(norm_sq));
    result.flops = ops;
    entry.set_read_count(entry.read_count() + 1);
    step_flops_ += ops;
    ++compute_.read_calls;
    compute_.read_flops += ops;
    ++stats_.total_reads;
    stats_.total_read_flops += ops;
    stats_.last_read_ops = ops;
    stats_.last_read_entry = entry_id;
    if (hooks_.on_after_read) {
        hooks_.on_after_read(entry_id, FloatView(key, key_len), FloatView(out, out_len));
    }
    return result;
}

FastWeightReadResult FastWeightStore::read_vec(uint32_t entry_id,
                                               const std::vector<float>& key,
                                               std::vector<float>& out) {
    FastWeightReadResult result;
    if (entry_id >= entries_.size()) {
        result.error = "bad_fast_weight_id";
        return result;
    }
    const std::size_t vdim = entries_[entry_id].config().value_dim;
    out.assign(vdim, 0.0f);
    return read(entry_id, key.data(), key.size(), out.data(), out.size());
}

FastWeightWriteResult FastWeightStore::write(uint32_t entry_id, const float* key,
                                             std::size_t key_len, const float* target,
                                             std::size_t target_len) {
    FastWeightWriteResult result;
    if (!cfg_.enabled) {
        result.error = "fast_weight_disabled";
        return result;
    }
    if (entry_id >= entries_.size()) {
        result.error = "bad_fast_weight_id";
        return result;
    }
    FastWeightEntry& entry = entries_[entry_id];
    const FastWeightEntryConfig& ecfg = entry.config();
    if (ecfg.frozen) {
        result.error = "fast_weight_frozen";
        return result;
    }
    if (key == nullptr || target == nullptr || key_len != ecfg.key_dim ||
        target_len != ecfg.value_dim) {
        result.error = "bad_fast_weight_dim";
        return result;
    }
    if (ecfg.reset_after_writes > 0 && entry.write_count() >= ecfg.reset_after_writes) {
        apply_reset(entry, "write_limit", ResetPolicy::OnWriteLimit);
        result.entry_reset = true;
    }
    const uint64_t ops = entry.estimate_write_flops();
    FastWeightError err;
    if (!budget_ok(ops, &err, true)) {
        result.error = err.code;
        return result;
    }
    if (hooks_.on_before_write) {
        hooks_.on_before_write(entry_id, FloatView(key, key_len),
                               FloatView(target, target_len));
    }
    // Re-check write gate reset against current counters after reset above.
    if (!entry.write_step(key, key_len, target, target_len, &err)) {
        result.error = err.code;
        return result;
    }
    result.ok = true;
    result.error_norm = entry.last_error_norm();
    result.loss = entry.last_loss();
    result.flops = ops;
    step_flops_ += ops;
    ++compute_.write_calls;
    compute_.write_flops += ops;
    ++stats_.total_writes;
    stats_.total_write_flops += ops;
    stats_.last_write_ops = ops;
    stats_.last_error_norm = result.error_norm;
    stats_.last_write_entry = entry_id;
    if (hooks_.on_after_write) {
        hooks_.on_after_write(entry_id, FloatView(key, key_len),
                              FloatView(target, target_len), result.error_norm);
    }
    return result;
}

FastWeightWriteResult FastWeightStore::write_vec(uint32_t entry_id,
                                                 const std::vector<float>& key,
                                                 const std::vector<float>& target) {
    return write(entry_id, key.data(), key.size(), target.data(), target.size());
}

FastWeightReadResult FastWeightStore::read_named(const std::string& name, const float* key,
                                                 std::size_t key_len, float* out,
                                                 std::size_t out_len) {
    const int id = find_entry(name);
    if (id < 0) {
        FastWeightReadResult r;
        r.error = "bad_fast_weight_id";
        return r;
    }
    return read(static_cast<uint32_t>(id), key, key_len, out, out_len);
}

FastWeightWriteResult FastWeightStore::write_named(const std::string& name, const float* key,
                                                   std::size_t key_len, const float* target,
                                                   std::size_t target_len) {
    const int id = find_entry(name);
    if (id < 0) {
        FastWeightWriteResult r;
        r.error = "bad_fast_weight_id";
        return r;
    }
    return write(static_cast<uint32_t>(id), key, key_len, target, target_len);
}

void FastWeightStore::apply_reset(FastWeightEntry& entry, const char* reason,
                                  ResetPolicy policy_override) {
    const ResetPolicy policy = policy_override;
    entry.reset();
    ++stats_.total_resets;
    ++compute_.reset_calls;
    if (hooks_.on_reset) {
        hooks_.on_reset(static_cast<uint32_t>(&entry - entries_.data()), policy, reason);
    }
}

std::size_t FastWeightStore::reset_entries_with_policy(ResetPolicy policy, uint32_t layer,
                                                       const char* reason) {
    std::size_t count = 0;
    for (auto& entry : entries_) {
        if (entry.config().reset_policy != policy) {
            continue;
        }
        if (policy == ResetPolicy::OnKvReset && layer != kNoLayer &&
            entry.config().layer_index != kNoLayer &&
            entry.config().layer_index != layer) {
            continue;
        }
        apply_reset(entry, reason, policy);
        ++count;
    }
    return count;
}

bool FastWeightStore::begin_session(uint64_t session_id, FastWeightError* error) {
    (void)error;
    ++session_counter_;
    current_session_id_ = session_id;
    session_active_ = true;
    ++stats_.total_session_starts;
    stats_.session_id = session_id;
    stats_.session_active = true;
    step_flops_ = 0;
    turn_index_ = 0;
    if (hooks_.on_session_begin) {
        hooks_.on_session_begin(session_id);
    }
    reset_entries_with_policy(ResetPolicy::OnSessionStart, kNoLayer, "session_start");
    return true;
}

void FastWeightStore::end_session() {
    if (!session_active_) {
        return;
    }
    reset_entries_with_policy(ResetPolicy::OnSessionEnd, kNoLayer, "session_end");
    if (cfg_.reset_ephemeral_on_session_end) {
        for (auto& entry : entries_) {
            if (entry.config().mode == FastWeightMode::Ephemeral) {
                apply_reset(entry, "ephemeral_session_end", ResetPolicy::OnSessionEnd);
            }
        }
    }
    session_active_ = false;
    ++stats_.total_session_ends;
    stats_.session_active = false;
    step_flops_ = 0;
    if (hooks_.on_session_end) {
        hooks_.on_session_end(current_session_id_);
    }
}

void FastWeightStore::begin_turn() {
    ++turn_index_;
    ++stats_.total_turns;
    step_flops_ = 0;
}

void FastWeightStore::end_turn() {
    reset_entries_with_policy(ResetPolicy::OnTurnEnd, kNoLayer, "turn_end");
    step_flops_ = 0;
}

void FastWeightStore::begin_inference_step() { step_flops_ = 0; }

void FastWeightStore::notify_kv_reset(uint32_t layer) {
    reset_entries_with_policy(ResetPolicy::OnKvReset, layer, "kv_reset");
}

void FastWeightStore::notify_latent_reset() {
    reset_entries_with_policy(ResetPolicy::OnLatentReset, kNoLayer, "latent_reset");
}

void FastWeightStore::reset_entry(uint32_t entry_id) {
    if (entry_id >= entries_.size()) {
        return;
    }
    apply_reset(entries_[entry_id], "explicit", ResetPolicy::Manual);
}

void FastWeightStore::reset_all() {
    for (auto& entry : entries_) {
        apply_reset(entry, "explicit_all", ResetPolicy::Manual);
    }
}

MemoryAccounting FastWeightStore::memory_accounting() const {
    MemoryAccounting a;
    for (const auto& e : entries_) {
        const MemoryAccounting ea = e.memory_accounting();
        a.parameter_bytes += ea.parameter_bytes;
        a.momentum_bytes += ea.momentum_bytes;
        a.metadata_bytes += ea.metadata_bytes;
        a.persisted_parameter_bytes += ea.persisted_parameter_bytes;
        a.ephemeral_parameter_bytes += ea.ephemeral_parameter_bytes;
    }
    a.metadata_bytes += static_cast<uint64_t>(sizeof(FastWeightStore));
    a.peak_total_bytes = std::max(peak_memory_bytes_, a.total_bytes());
    return a;
}

namespace {

bool validate_bundle_impl(const FastWeightBundle& bundle, const FastWeightConfig& cfg,
                          FastWeightError* error) {
    if (!validate_fastweight_config(cfg, error)) {
        return false;
    }
    if (bundle.entries.size() > cfg.max_entries) {
        return fail(error, "bad_fast_weight_bundle", "bundle exceeds max_entries");
    }
    std::unordered_set<std::string> names;
    uint64_t total = 0;
    for (std::size_t i = 0; i < bundle.entries.size(); ++i) {
        const FastWeightEntry& e = bundle.entries[i];
        const FastWeightEntryConfig& ecfg = e.config();
        if (!validate_entry_config(ecfg, cfg, error)) {
            return false;
        }
        if (!ecfg.name.empty() && !names.insert(ecfg.name).second) {
            return fail(error, "bad_fast_weight_bundle", "duplicate entry name in bundle");
        }
        FastWeightEntry probe(ecfg);
        if (!probe.initialize(error)) {
            return false;
        }
        if (!e.initialized()) {
            return fail(error, "bad_fast_weight_bundle", "entry marked uninitialized");
        }
        if (e.parameters().size() != probe.parameter_count()) {
            return fail(error, "bad_fast_weight_bundle", "parameter count mismatch");
        }
        const std::size_t expected_vel = probe.velocity_count();
        if (!e.velocity().empty() && e.velocity().size() != expected_vel) {
            return fail(error, "bad_fast_weight_bundle", "velocity count mismatch");
        }
        if (!finite_vec(e.parameters()) || !finite_vec(e.velocity())) {
            return fail(error, "bad_fast_weight_bundle", "non-finite parameters in bundle");
        }
        const MemoryAccounting ea = e.memory_accounting();
        total += ea.total_bytes();
        const uint64_t limit = ecfg.max_memory_bytes == 0 ? cfg.max_memory_bytes
                                                          : ecfg.max_memory_bytes;
        if (ea.total_bytes() > limit) {
            return fail(error, "fast_weight_memory", "entry exceeds memory limit");
        }
        if (total > cfg.max_memory_bytes) {
            return fail(error, "fast_weight_memory", "bundle exceeds max_memory_bytes");
        }
    }
    return true;
}

}  // namespace

bool FastWeightStore::validate_bundle(const FastWeightBundle& bundle,
                                      FastWeightError* error) const {
    return validate_bundle_impl(bundle, bundle.config, error);
}

bool FastWeightStore::snapshot(FastWeightBundle& out, bool include_ephemeral,
                               FastWeightError* error) {
    (void)error;
    out.config = cfg_;
    out.entries.clear();
    const bool take_ephemeral = include_ephemeral || cfg_.serialize_ephemeral;
    out.entries.reserve(entries_.size());
    for (const auto& e : entries_) {
        if (e.config().mode == FastWeightMode::Persisted || take_ephemeral) {
            out.entries.push_back(e);
        }
    }
    return true;
}

bool FastWeightStore::restore(const FastWeightBundle& bundle, FastWeightError* error) {
    if (!validate_bundle_impl(bundle, bundle.config, error)) {
        return false;
    }
    std::vector<FastWeightEntry> restored;
    restored.reserve(bundle.entries.size());
    for (const auto& src : bundle.entries) {
        FastWeightEntry e(src.config());
        e.mark_initialized();
        e.mutable_parameters() = src.parameters();
        e.mutable_velocity() = src.velocity();
        if (e.velocity().size() != e.velocity_count()) {
            e.mutable_velocity().assign(e.velocity_count(), 0.0f);
        }
        e.set_step_count(src.step_count());
        e.set_write_count(src.write_count());
        e.set_read_count(src.read_count());
        e.set_generation(src.generation());
        restored.push_back(std::move(e));
    }
    cfg_ = bundle.config;
    entries_ = std::move(restored);
    recompute_peak_memory();
    return true;
}

}  // namespace qwan::train::fastweights
