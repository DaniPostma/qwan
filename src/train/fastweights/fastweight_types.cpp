#include "fastweight_types.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>

namespace qwan::train::fastweights {

namespace {

bool fail(FastWeightError* err, const char* code, const std::string& msg) {
    if (err != nullptr) {
        err->code = code;
        err->message = msg;
    }
    return false;
}

bool finite_float(float v) { return std::isfinite(v); }

}  // namespace

uint64_t FastWeightRng::next_u64() {
    uint64_t z = (state_ += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
}

double FastWeightRng::next_double() {
    return static_cast<double>(next_u64() >> 11) * (1.0 / 9007199254740992.0);
}

float FastWeightRng::next_float(float lo, float hi) {
    double u = next_double();
    return static_cast<float>(static_cast<double>(lo) +
                              u * (static_cast<double>(hi) - static_cast<double>(lo)));
}

namespace {

const std::array<uint32_t, 256>& crc32c_table() {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int b = 0; b < 8; ++b) {
                c = (c & 1u) ? ((c >> 1) ^ 0x82F63B78u) : (c >> 1);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

const std::array<uint32_t, 256>& crc32_table() {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int b = 0; b < 8; ++b) {
                c = (c & 1u) ? ((c >> 1) ^ 0xEDB88320u) : (c >> 1);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

}  // namespace

uint32_t fastweight_crc32c(const uint8_t* data, std::size_t len) {
    const auto& table = crc32c_table();
    uint32_t crc = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < len; ++i) {
        crc = table[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
    }
    return crc ^ 0xFFFFFFFFu;
}

uint32_t fastweight_crc32(const uint8_t* data, std::size_t len) {
    const auto& table = crc32_table();
    uint32_t crc = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < len; ++i) {
        crc = table[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
    }
    return crc ^ 0xFFFFFFFFu;
}

uint32_t fastweight_name_hash(const std::string& name) {
    if (name.empty()) {
        return 0u;
    }
    return fastweight_crc32c(reinterpret_cast<const uint8_t*>(name.data()), name.size());
}

const char* to_string(FastWeightKind v) {
    switch (v) {
        case FastWeightKind::LinearAssociative: return "linear_associative";
        case FastWeightKind::AdapterDelta: return "adapter_delta";
        case FastWeightKind::MlpAssociative: return "mlp_associative";
    }
    return "unknown";
}

const char* to_string(UpdateRule v) {
    switch (v) {
        case UpdateRule::Delta: return "delta";
        case UpdateRule::Sgd: return "sgd";
        case UpdateRule::Mlp: return "mlp";
    }
    return "unknown";
}

const char* to_string(WriteHead v) {
    switch (v) {
        case WriteHead::Linear: return "linear";
        case WriteHead::Gated: return "gated";
        case WriteHead::Normalized: return "normalized";
    }
    return "unknown";
}

const char* to_string(ReadHead v) {
    switch (v) {
        case ReadHead::Linear: return "linear";
        case ReadHead::Gated: return "gated";
        case ReadHead::Normalized: return "normalized";
    }
    return "unknown";
}

const char* to_string(ResetPolicy v) {
    switch (v) {
        case ResetPolicy::Manual: return "manual";
        case ResetPolicy::OnSessionStart: return "on_session_start";
        case ResetPolicy::OnSessionEnd: return "on_session_end";
        case ResetPolicy::OnTurnEnd: return "on_turn_end";
        case ResetPolicy::OnKvReset: return "on_kv_reset";
        case ResetPolicy::OnLatentReset: return "on_latent_reset";
        case ResetPolicy::OnWriteLimit: return "on_write_limit";
    }
    return "unknown";
}

const char* to_string(FastWeightMode v) {
    switch (v) {
        case FastWeightMode::Ephemeral: return "ephemeral";
        case FastWeightMode::Persisted: return "persisted";
    }
    return "unknown";
}

bool validate_fastweight_config(const FastWeightConfig& cfg, FastWeightError* error) {
    if (cfg.default_hidden_dim == 0 && cfg.max_hidden_dim == 0) {
        return fail(error, "bad_fast_weight_config", "hidden dimension limit must be nonzero");
    }
    if (cfg.default_rank == 0) {
        return fail(error, "bad_fast_weight_config", "default_rank must be > 0");
    }
    if (cfg.max_entries == 0) {
        return fail(error, "bad_fast_weight_config", "max_entries must be > 0");
    }
    if (cfg.max_key_dim == 0 || cfg.max_value_dim == 0) {
        return fail(error, "bad_fast_weight_config",
                    "max_key_dim and max_value_dim must be > 0");
    }
    if (cfg.max_memory_bytes == 0) {
        return fail(error, "bad_fast_weight_config", "max_memory_bytes must be > 0");
    }
    if (cfg.max_compute_ops_per_step == 0) {
        return fail(error, "bad_fast_weight_config",
                    "max_compute_ops_per_step must be > 0");
    }
    if (!finite_float(cfg.default_lr) || cfg.default_lr < 0.0f ||
        cfg.default_lr > cfg.max_lr) {
        return fail(error, "bad_fast_weight_config", "default_lr outside [0, max_lr]");
    }
    if (!finite_float(cfg.max_lr) || cfg.max_lr <= 0.0f) {
        return fail(error, "bad_fast_weight_config", "max_lr must be > 0");
    }
    if (!finite_float(cfg.default_decay) || cfg.default_decay < 0.0f ||
        cfg.default_decay > cfg.max_decay) {
        return fail(error, "bad_fast_weight_config", "default_decay out of range");
    }
    if (!finite_float(cfg.default_momentum) || cfg.default_momentum < 0.0f ||
        cfg.default_momentum >= 1.0f) {
        return fail(error, "bad_fast_weight_config", "default_momentum must be in [0, 1)");
    }
    if (!finite_float(cfg.default_temperature) ||
        cfg.default_temperature < cfg.min_temperature) {
        return fail(error, "bad_fast_weight_config", "default_temperature too small");
    }
    if (!finite_float(cfg.default_gate_bias)) {
        return fail(error, "bad_fast_weight_config", "default_gate_bias not finite");
    }
    if (!finite_float(cfg.default_norm_bound) || cfg.default_norm_bound < 0.0f) {
        return fail(error, "bad_fast_weight_config", "default_norm_bound must be >= 0");
    }
    if (cfg.default_hidden_dim > cfg.max_hidden_dim) {
        return fail(error, "bad_fast_weight_config",
                    "default_hidden_dim exceeds max_hidden_dim");
    }
    if (cfg.default_rank > cfg.max_rank) {
        return fail(error, "bad_fast_weight_config", "default_rank exceeds max_rank");
    }
    return true;
}

FastWeightEntryConfig FastWeightEntryConfigBuilder::resolve(
    const FastWeightEntryConfig& in, const FastWeightConfig& cfg) {
    FastWeightEntryConfig out = in;
    if (out.inherit_defaults) {
        out.rule = cfg.default_rule;
        out.write_head = cfg.default_write_head;
        out.read_head = cfg.default_read_head;
        out.reset_policy = cfg.default_reset_policy;
        out.mode = cfg.default_mode;
        out.lr = cfg.default_lr;
        out.decay = cfg.default_decay;
        out.momentum = cfg.default_momentum;
        out.temperature = cfg.default_temperature;
        out.gate_bias = cfg.default_gate_bias;
        out.norm_bound = cfg.default_norm_bound;
        out.hidden_dim = cfg.default_hidden_dim;
        out.rank = cfg.default_rank;
        out.layer_index = cfg.default_layer_index;
        out.reset_after_writes = cfg.default_reset_after_writes;
        if (out.kind == FastWeightKind::MlpAssociative) {
            out.rule = UpdateRule::Mlp;
        } else if (out.rule == UpdateRule::Mlp) {
            out.rule = UpdateRule::Delta;
        }
        return out;
    }
    // Non-inheriting callers get sentinel-like zero fields filled from globals.
    if (out.hidden_dim == 0) {
        out.hidden_dim = cfg.default_hidden_dim;
    }
    if (out.rank == 0) {
        out.rank = cfg.default_rank;
    }
    if (out.layer_index == kNoLayer && cfg.default_layer_index != kNoLayer) {
        out.layer_index = cfg.default_layer_index;
    }
    if (out.reset_after_writes == 0) {
        out.reset_after_writes = cfg.default_reset_after_writes;
    }
    if (!std::isfinite(out.lr) || out.lr < 0.0f) {
        out.lr = cfg.default_lr;
    }
    if (in.lr == 0.0f && cfg.default_lr > 0.0f) {
        // lr == 0 is treated as "inherit default" for callers that only fill
        // structural fields. Use a tiny positive lr explicitly to disable.
        out.lr = cfg.default_lr;
    }
    if (!std::isfinite(out.decay) || out.decay < 0.0f) {
        out.decay = cfg.default_decay;
    }
    if (in.decay == 0.0f) {
        out.decay = cfg.default_decay;
    }
    if (!std::isfinite(out.momentum) || out.momentum < 0.0f) {
        out.momentum = cfg.default_momentum;
    }
    if (!std::isfinite(out.temperature) || out.temperature <= 0.0f) {
        out.temperature = cfg.default_temperature;
    }
    if (!std::isfinite(out.gate_bias)) {
        out.gate_bias = cfg.default_gate_bias;
    }
    if (!std::isfinite(out.norm_bound) || out.norm_bound < 0.0f) {
        out.norm_bound = cfg.default_norm_bound;
    }
    if (!std::isfinite(out.weight_scale) || out.weight_scale <= 0.0f) {
        out.weight_scale = 1.0f;
    }
    return out;
}

bool validate_entry_config(const FastWeightEntryConfig& ecfg, const FastWeightConfig& cfg,
                           FastWeightError* error) {
    if (ecfg.key_dim == 0 || ecfg.value_dim == 0) {
        return fail(error, "bad_fast_weight_entry", "key_dim and value_dim must be > 0");
    }
    if (ecfg.key_dim > cfg.max_key_dim) {
        return fail(error, "bad_fast_weight_entry", "key_dim exceeds max_key_dim");
    }
    if (ecfg.value_dim > cfg.max_value_dim) {
        return fail(error, "bad_fast_weight_entry", "value_dim exceeds max_value_dim");
    }
    if (ecfg.hidden_dim > cfg.max_hidden_dim) {
        return fail(error, "bad_fast_weight_entry", "hidden_dim exceeds max_hidden_dim");
    }
    if (ecfg.rank > cfg.max_rank) {
        return fail(error, "bad_fast_weight_entry", "rank exceeds max_rank");
    }
    if (ecfg.kind == FastWeightKind::MlpAssociative) {
        if (ecfg.hidden_dim == 0) {
            return fail(error, "bad_fast_weight_entry",
                        "MLP hidden_dim must be > 0");
        }
        if (ecfg.rule != UpdateRule::Mlp) {
            return fail(error, "bad_fast_weight_entry",
                        "MlpAssociative requires UpdateRule::Mlp");
        }
    } else {
        if (ecfg.rule == UpdateRule::Mlp) {
            return fail(error, "bad_fast_weight_entry",
                        "UpdateRule::Mlp requires FastWeightKind::MlpAssociative");
        }
        if (ecfg.kind == FastWeightKind::AdapterDelta) {
            if (ecfg.rank == 0) {
                return fail(error, "bad_fast_weight_entry",
                            "AdapterDelta rank must be > 0");
            }
        }
    }
    if (!finite_float(ecfg.lr) || ecfg.lr < 0.0f || ecfg.lr > cfg.max_lr) {
        return fail(error, "bad_fast_weight_entry", "lr outside [0, max_lr]");
    }
    if (!finite_float(ecfg.decay) || ecfg.decay < 0.0f || ecfg.decay > cfg.max_decay) {
        return fail(error, "bad_fast_weight_entry", "decay out of range");
    }
    if (!finite_float(ecfg.momentum) || ecfg.momentum < 0.0f || ecfg.momentum >= 1.0f) {
        return fail(error, "bad_fast_weight_entry", "momentum must be in [0, 1)");
    }
    if (!finite_float(ecfg.temperature) || ecfg.temperature < cfg.min_temperature) {
        return fail(error, "bad_fast_weight_entry", "temperature too small");
    }
    if (!finite_float(ecfg.gate_bias)) {
        return fail(error, "bad_fast_weight_entry", "gate_bias not finite");
    }
    if (!finite_float(ecfg.norm_bound) || ecfg.norm_bound < 0.0f) {
        return fail(error, "bad_fast_weight_entry", "norm_bound must be >= 0");
    }
    if (!finite_float(ecfg.weight_scale) || ecfg.weight_scale <= 0.0f) {
        return fail(error, "bad_fast_weight_entry", "weight_scale must be > 0");
    }
    if (ecfg.kind == FastWeightKind::AdapterDelta && ecfg.momentum >= 1.0f) {
        return fail(error, "bad_fast_weight_entry", "momentum out of range");
    }
    return true;
}

}  // namespace qwan::train::fastweights
