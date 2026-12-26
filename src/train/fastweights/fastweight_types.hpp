#pragma once

// A10 (Run 3) — Fast weights / test-time training primitives.
//
// This header owns the shared enums, configuration knobs, accounting records
// and lightweight view types for the fast-weight subsystem. It is deliberately
// independent of the runtime tensor types so it can be driven from training,
// latent-reasoning loops, the KV cache bridge, or the qbin v3 codec.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::fastweights {

// ---------------------------------------------------------------------------
// Enumerations (wire values are stored verbatim in qbin v3 sections 144/145)
// ---------------------------------------------------------------------------

// Storage/update geometry of a single fast-weight block.
enum class FastWeightKind : uint32_t {
    LinearAssociative = 0,  // M[key_dim, value_dim] + bias; outer-product memory
    AdapterDelta = 1,       // low-rank delta A[key_dim, rank] * B[rank, value_dim]
    MlpAssociative = 2,     // 2-layer tanh MLP key_dim -> hidden_dim -> value_dim
};

// Gradient step performed at inference time.
enum class UpdateRule : uint32_t {
    Delta = 0,  // closed-form residual outer-product / low-rank delta rule
    Sgd = 1,    // same gradients with optional momentum and norm clipping
    Mlp = 2,    // backpropagation through the small associative MLP
};

// Write head transforms a (key, target) association before the update step.
enum class WriteHead : uint32_t {
    Linear = 0,      // use key directly
    Gated = 1,       // scalar sigmoid gate learned from the key
    Normalized = 2,  // L2-normalize the key before writing
};

// Read head transforms the query and/or the raw associative output.
enum class ReadHead : uint32_t {
    Linear = 0,      // raw query * memory + bias
    Gated = 1,       // per-output sigmoid gate learned from the query
    Normalized = 2,  // L2-normalize the query before reading
};

// When a block is reset. Policies are applied by FastWeightStore at session,
// turn, KV, latent, and write-limit boundaries.
enum class ResetPolicy : uint32_t {
    Manual = 0,         // only explicit reset()/reset_all() calls
    OnSessionStart = 1, // reset when a new session begins
    OnSessionEnd = 2,   // reset when the current session ends
    OnTurnEnd = 3,      // reset at the end of every decoding/training turn
    OnKvReset = 4,      // reset when notify_kv_reset() fires for its layer
    OnLatentReset = 5,  // reset when notify_latent_reset() fires
    OnWriteLimit = 6,   // reset after reset_after_writes updates
};

// Lifetime of the learned state.
enum class FastWeightMode : uint32_t {
    Ephemeral = 0,  // test-time scratch state; cleared at session end, not serialized by default
    Persisted = 1,  // survives sessions and is serialized into qbin v3 by default
};

// Bit flags stored in FastWeightEntryConfig::binding_flags.
enum BindingFlag : uint32_t {
    BindNone = 0u,
    BindKv = 1u << 0,
    BindLatent = 1u << 1,
    BindAttention = 1u << 2,
    BindHidden = 1u << 3,
};

// Bit flags stored in qbin v3 FastWeightConfigRec::flags.
enum ConfigFlag : uint32_t {
    ConfigFlagDefaultPersisted = 1u << 0,
    ConfigFlagSerializeEphemeral = 1u << 1,
    ConfigFlagStrictValidation = 1u << 2,
    ConfigFlagResetEphemeralOnSessionEnd = 1u << 3,
};

// Bit flags stored in qbin v3 FastWeightRec::flags.
enum EntryFlag : uint32_t {
    EntryFlagPersisted = 1u << 0,
    EntryFlagFrozen = 1u << 1,
    EntryFlagNameInBlob = 1u << 2,
};

constexpr uint32_t kNoLayer = 0xFFFFFFFFu;

// ---------------------------------------------------------------------------
// Non-owning float views used by hooks and bridges
// ---------------------------------------------------------------------------

struct FloatView {
    const float* data = nullptr;
    std::size_t size = 0;

    FloatView() = default;
    FloatView(const float* p, std::size_t n) : data(p), size(n) {}
    explicit FloatView(const std::vector<float>& v) : data(v.data()), size(v.size()) {}
};

struct MutableFloatView {
    float* data = nullptr;
    std::size_t size = 0;

    MutableFloatView() = default;
    MutableFloatView(float* p, std::size_t n) : data(p), size(n) {}
    explicit MutableFloatView(std::vector<float>& v) : data(v.data()), size(v.size()) {}
};

// ---------------------------------------------------------------------------
// Configuration knobs
// ---------------------------------------------------------------------------

struct FastWeightConfig {
    bool enabled = true;

    // Defaults applied when adding an entry without explicit overrides.
    FastWeightMode default_mode = FastWeightMode::Ephemeral;
    ResetPolicy default_reset_policy = ResetPolicy::OnSessionStart;
    UpdateRule default_rule = UpdateRule::Delta;
    WriteHead default_write_head = WriteHead::Linear;
    ReadHead default_read_head = ReadHead::Linear;
    float default_lr = 0.05f;
    float default_decay = 0.001f;
    float default_momentum = 0.0f;
    float default_temperature = 1.0f;
    float default_gate_bias = 0.0f;
    float default_norm_bound = 0.0f;  // 0 = unbounded parameter norm
    uint32_t default_hidden_dim = 32;
    uint32_t default_rank = 4;
    uint32_t default_layer_index = kNoLayer;
    uint32_t default_reset_after_writes = 0;  // 0 = disabled

    // Hard limits enforced at add/write/read time.
    uint32_t max_entries = 64;
    uint32_t max_key_dim = 4096;
    uint32_t max_value_dim = 4096;
    uint32_t max_hidden_dim = 512;
    uint32_t max_rank = 128;
    float max_lr = 1.0f;
    float min_temperature = 1.0e-4f;
    float max_decay = 1.0f;
    uint64_t max_memory_bytes = 256ull * 1024ull * 1024ull;
    uint64_t max_compute_ops_per_step = 50ull * 1000ull * 1000ull;

    bool serialize_ephemeral = false;
    bool strict_validation = true;
    bool reset_ephemeral_on_session_end = true;
    bool require_valid_entries_on_restore = true;
};

// Per-entry specification. The store resolves defaults from FastWeightConfig
// before constructing the runtime entry.
struct FastWeightEntryConfig {
    std::string name;
    FastWeightKind kind = FastWeightKind::LinearAssociative;
    UpdateRule rule = UpdateRule::Delta;
    WriteHead write_head = WriteHead::Linear;
    ReadHead read_head = ReadHead::Linear;
    ResetPolicy reset_policy = ResetPolicy::OnSessionStart;
    uint32_t key_dim = 0;
    uint32_t value_dim = 0;
    uint32_t hidden_dim = 0;
    uint32_t rank = 0;
    uint32_t layer_index = kNoLayer;
    uint32_t binding_flags = BindNone;
    uint32_t reset_after_writes = 0;

    FastWeightMode mode = FastWeightMode::Ephemeral;
    bool frozen = false;
    // When true, rule/write_head/read_head/reset_policy/mode/lr/decay/
    // momentum/temperature/gate_bias/norm_bound/hidden_dim/rank/layer_index
    // are taken from the global FastWeightConfig before validation.
    bool inherit_defaults = false;

    uint64_t max_memory_bytes = 0;  // 0 = inherit global limit
    float lr = 0.05f;
    float decay = 0.0f;
    float momentum = 0.0f;
    float temperature = 1.0f;
    float gate_bias = 0.0f;
    float norm_bound = 0.0f;
    float weight_scale = 1.0f;
};

struct FastWeightEntryConfigBuilder {
    // Convenience helper: fills unspecified scalar fields from global config.
    static FastWeightEntryConfig resolve(const FastWeightEntryConfig& in,
                                         const FastWeightConfig& cfg);
};

// ---------------------------------------------------------------------------
// Validation errors
// ---------------------------------------------------------------------------

struct FastWeightError {
    std::string code;
    std::string message;
};

bool validate_fastweight_config(const FastWeightConfig& cfg,
                                FastWeightError* error = nullptr);
bool validate_entry_config(const FastWeightEntryConfig& ecfg,
                           const FastWeightConfig& cfg,
                           FastWeightError* error = nullptr);

const char* to_string(FastWeightKind v);
const char* to_string(UpdateRule v);
const char* to_string(WriteHead v);
const char* to_string(ReadHead v);
const char* to_string(ResetPolicy v);
const char* to_string(FastWeightMode v);

// Deterministic SplitMix64 used for MLP initialization and name hashing.
class FastWeightRng {
public:
    explicit FastWeightRng(uint64_t seed = 0) : state_(seed) {}
    uint64_t next_u64();
    double next_double();
    float next_float(float lo, float hi);

private:
    uint64_t state_;
};

uint32_t fastweight_crc32c(const uint8_t* data, std::size_t len);
uint32_t fastweight_crc32(const uint8_t* data, std::size_t len);
uint32_t fastweight_name_hash(const std::string& name);

// ---------------------------------------------------------------------------
// Accounting
// ---------------------------------------------------------------------------

struct MemoryAccounting {
    uint64_t parameter_bytes = 0;
    uint64_t momentum_bytes = 0;
    uint64_t metadata_bytes = 0;
    uint64_t persisted_parameter_bytes = 0;
    uint64_t ephemeral_parameter_bytes = 0;
    uint64_t peak_total_bytes = 0;

    uint64_t total_bytes() const {
        return parameter_bytes + momentum_bytes + metadata_bytes;
    }
};

struct ComputeAccounting {
    uint64_t read_calls = 0;
    uint64_t write_calls = 0;
    uint64_t reset_calls = 0;
    uint64_t read_flops = 0;
    uint64_t write_flops = 0;
    uint64_t rejected_calls = 0;

    uint64_t total_flops() const { return read_flops + write_flops; }
};

struct FastWeightStats {
    uint64_t total_reads = 0;
    uint64_t total_writes = 0;
    uint64_t total_resets = 0;
    uint64_t total_session_starts = 0;
    uint64_t total_session_ends = 0;
    uint64_t total_turns = 0;
    uint64_t total_read_flops = 0;
    uint64_t total_write_flops = 0;
    uint64_t budget_rejections = 0;
    uint64_t last_write_ops = 0;
    uint64_t last_read_ops = 0;
    float last_error_norm = 0.0f;
    uint64_t last_write_entry = 0;
    uint64_t last_read_entry = 0;
    uint64_t session_id = 0;
    bool session_active = false;
};

// Result of a single read operation.
struct FastWeightReadResult {
    bool ok = false;
    float norm = 0.0f;
    uint64_t flops = 0;
    std::string error;
};

// Result of a single inference-time gradient step.
struct FastWeightWriteResult {
    bool ok = false;
    float error_norm = 0.0f;  // L2 norm of (target - prediction) before update
    float loss = 0.0f;        // 0.5 * ||target - prediction||^2
    uint64_t flops = 0;
    bool entry_reset = false;  // true if OnWriteLimit fired before this write
    std::string error;
};

}  // namespace qwan::train::fastweights
