#ifndef QWAN_REASONING_LATENT_TYPES_HPP
#define QWAN_REASONING_LATENT_TYPES_HPP

// Core types for the A17 latent reasoning engine.
//
// The engine reasons in a continuous vector space: a latent state
// [slots, dim] is initialized from an input embedding, refined by discrete
// "thought steps" (iterative recurrent blocks with self-attention and gated
// residual updates), and projected to a readout vector. No tokenizer or
// autoregressive sampler is involved in the inner loop.
//
// C++17 standard library only; no external dependencies or services.

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace qwan {
namespace reasoning {
namespace latent {

enum class Status : int {
    Ok = 0,
    InvalidArgument = 1,
    ShapeMismatch = 2,
    InvalidState = 3,
    OutOfMemory = 4,
    NotFound = 5,
    CorruptData = 6,
    IoError = 7,
    HookError = 8
};

inline const char* status_string(Status s) {
    switch (s) {
        case Status::Ok: return "ok";
        case Status::InvalidArgument: return "invalid argument";
        case Status::ShapeMismatch: return "shape mismatch";
        case Status::InvalidState: return "invalid state";
        case Status::OutOfMemory: return "out of memory";
        case Status::NotFound: return "not found";
        case Status::CorruptData: return "corrupt data";
        case Status::IoError: return "i/o error";
        case Status::HookError: return "hook failure";
    }
    return "unknown";
}

inline bool is_ok(Status s) { return s == Status::Ok; }

// Why the latent loop stopped.
enum class HaltReason : uint32_t {
    None = 0,
    FastPath = 1,      // easy query skipped all thought steps (0 steps)
    Converged = 2,     // relative latent change below threshold
    HaltingHead = 3,   // learned halting head fired
    StepBudget = 4,    // thought budget exhausted
    CacheHit = 5,      // reuse from the internal thought cache
    TraceCacheHit = 6, // reuse from an external trace cache hook
    Cancelled = 7      // caller cancellation callback fired
};

inline const char* halt_reason_string(HaltReason r) {
    switch (r) {
        case HaltReason::None: return "none";
        case HaltReason::FastPath: return "fast_path";
        case HaltReason::Converged: return "converged";
        case HaltReason::HaltingHead: return "halting_head";
        case HaltReason::StepBudget: return "step_budget";
        case HaltReason::CacheHit: return "cache_hit";
        case HaltReason::TraceCacheHit: return "trace_cache_hit";
        case HaltReason::Cancelled: return "cancelled";
    }
    return "unknown";
}

enum class ReadoutMode : uint32_t {
    MeanPool = 0,  // average all latent slots
    LastSlot = 1,  // final slot
    FirstSlot = 2  // slot 0
};

// Halting / fast-path knobs.
struct HaltingConfig {
    bool enabled = true;

    // Fast path: queries whose initial-state difficulty is <= this threshold
    // execute zero thought steps. Difficulty is norm / (norm + scale) unless
    // a halting head exists and fires on the initial state.
    bool fast_path_enabled = true;
    float fast_path_threshold = 0.15f;
    float difficulty_scale = 1.0f;

    // Halting head (linear vector + bias -> sigmoid halt probability).
    bool use_halting_head = true;
    float halt_threshold = 0.85f;

    // Convergence halting based on relative latent change.
    bool use_convergence = true;
    float convergence_eps = 1e-3f;

    // Never halt (other than budget/cancel/error) before this many steps.
    uint32_t min_steps = 0;
};

// Counterfactual token-space chain-of-thought cost model. These values are
// caller-supplied (from the deployed token model's accounting) and are used
// only to estimate bytes that token-space CoT would have moved. A value of 0
// means "unaccounted" for that term.
struct TokenSpaceCostModel {
    uint32_t tokens_per_thought_step = 8;
    uint64_t weight_bytes_per_token = 0;
    uint64_t kv_bytes_per_token = 0;
    uint64_t fixed_bytes_per_step = 0;
};

// Internal thought cache configuration (hash + embedding similarity reuse).
struct ThoughtCacheConfig {
    bool enabled = true;
    size_t max_entries = 256;
    size_t max_bytes = 8u * 1024u * 1024u;
    bool embedding_similarity_enabled = true;
    float similarity_threshold = 0.92f;
};

// Main engine configuration.
struct LatentConfig {
    uint32_t dim = 64;
    uint32_t slots = 1;
    // 0 resolves to 2 * dim.
    uint32_t hidden_dim = 0;
    uint32_t heads = 1;
    // 0 resolves to dim.
    uint32_t readout_dim = 0;
    ReadoutMode readout_mode = ReadoutMode::MeanPool;

    // Thought budget knob: maximum no-token thought steps per query.
    uint32_t max_thought_steps = 8;
    // Recurrent blocks applied per thought step.
    uint32_t recurrent_blocks = 1;
    float step_size = 1.0f;
    float rms_eps = 1e-5f;

    uint64_t seed = 0x9e3779b97f4a7c15ull;

    HaltingConfig halting;
    TokenSpaceCostModel token_model;
    ThoughtCacheConfig cache;
    bool use_thought_cache = true;
    bool use_trace_cache = true;
};

inline uint32_t resolved_hidden_dim(const LatentConfig& cfg) {
    return cfg.hidden_dim == 0 ? cfg.dim * 2u : cfg.hidden_dim;
}

inline uint32_t resolved_readout_dim(const LatentConfig& cfg) {
    return cfg.readout_dim == 0 ? cfg.dim : cfg.readout_dim;
}

// Contiguous row-major float32 matrix.
struct Matrix {
    uint32_t rows = 0;
    uint32_t cols = 0;
    std::vector<float> data;

    bool empty() const { return data.empty(); }
    size_t numel() const { return static_cast<size_t>(rows) * cols; }
    bool valid() const {
        return rows > 0 && cols > 0 && data.size() == numel();
    }
};

struct RecurrentBlockWeights {
    Matrix wq;  // [dim, dim]
    Matrix wk;  // [dim, dim]
    Matrix wv;  // [dim, dim]
    Matrix wo;  // [dim, dim]
    Matrix w1;  // [hidden, dim]
    Matrix w2;  // [dim, hidden]
};

struct HaltingHead {
    std::vector<float> w;  // [dim], empty = disabled
    float bias = 0.0f;
};

struct LatentWeights {
    // Optional [dim, input_dim] projection. Empty means identity copy, which
    // requires input_dim == dim at request time.
    Matrix init_proj;
    std::vector<float> init_bias;  // optional [dim]

    // Empty means deterministic seeded initialization for cfg.recurrent_blocks
    // blocks; otherwise must contain at least cfg.recurrent_blocks blocks.
    std::vector<RecurrentBlockWeights> blocks;

    // Optional [readout_dim, dim] projection. Empty means identity copy,
    // which requires readout_dim == dim.
    Matrix readout_proj;
    std::vector<float> readout_bias;  // optional [readout_dim]

    HaltingHead halting;
};

// Continuous state, layout [slots, dim] row-major.
struct LatentState {
    std::vector<float> data;
    uint32_t slots = 0;
    uint32_t dim = 0;

    bool valid() const {
        return dim > 0 && slots > 0 && data.size() == static_cast<size_t>(slots) * dim;
    }
    size_t numel() const { return data.size(); }
    float* slot(uint32_t s) {
        return data.data() + static_cast<size_t>(s) * dim;
    }
    const float* slot(uint32_t s) const {
        return data.data() + static_cast<size_t>(s) * dim;
    }
    void clear() {
        data.clear();
        slots = 0;
        dim = 0;
    }
};

// Serialisable thought state produced by a reasoning call.
struct ThoughtState {
    uint64_t query_hash = 0;
    uint64_t config_hash = 0;
    uint32_t dim = 0;
    uint32_t slots = 0;
    uint32_t steps = 0;
    HaltReason halt_reason = HaltReason::None;
    float difficulty = 0.0f;
    float last_delta = 0.0f;
    std::vector<float> latent;  // [slots * dim]
    std::vector<float> readout; // [readout_dim]
};

// Optional per-request overrides. A thought_budget of -1 uses the configured
// max_thought_steps.
struct ReasonRequest {
    const float* input_embedding = nullptr;
    uint32_t input_dim = 0;
    bool has_query_hash = false;
    uint64_t query_hash = 0;
    int32_t thought_budget = -1;
    bool allow_cache = true;
    // Optional override of the fast-path decision (0 = use heuristics,
    // 1 = force fast path, 2 = force full reasoning).
    uint8_t fast_path_override = 0;
    // Optional cancellation callback polled before each thought step.
    bool (*cancel_fn)(void* ctx) = nullptr;
    void* cancel_ctx = nullptr;
};

// Accounting for a single request. All byte counts are logical tensor/weight
// traffic (no allocator or cache-line padding). Elementwise FLOPs cover norm,
// softmax and activation math; matmul MACs are tracked separately.
struct AccountingStats {
    uint32_t thought_steps = 0;
    uint32_t budget_steps = 0;
    uint32_t budget_unused = 0;
    uint32_t halting_checks = 0;

    uint64_t matmul_macs = 0;
    uint64_t elementwise_flops = 0;
    uint64_t hook_flops = 0;
    uint64_t hook_macs = 0;

    uint64_t latent_weight_bytes_read = 0;
    uint64_t latent_state_bytes_read = 0;
    uint64_t latent_state_bytes_written = 0;
    uint64_t input_embedding_bytes_read = 0;
    uint64_t hook_bytes_read = 0;
    uint64_t hook_bytes_written = 0;
    uint64_t cache_lookup_bytes = 0;
    uint64_t cache_lookup_macs = 0;

    bool cache_hit = false;
    bool trace_cache_hit = false;
    bool fast_path = false;

    uint32_t token_space_baseline_steps = 0;
    uint64_t tokens_emitted = 0;
    uint64_t token_space_tokens = 0;
    uint64_t token_space_bytes = 0;
    uint64_t bytes_saved = 0;
    float bandwidth_ratio = 0.0f;

    uint64_t total_flops() const {
        return sat_add(sat_add(sat_mul(matmul_macs, 2), elementwise_flops),
                       sat_add(sat_mul(hook_macs, 2), hook_flops));
    }
    uint64_t latent_bytes() const {
        return latent_weight_bytes_read + latent_state_bytes_read +
               latent_state_bytes_written + input_embedding_bytes_read +
               hook_bytes_read + hook_bytes_written + cache_lookup_bytes;
    }

    static uint64_t sat_add(uint64_t a, uint64_t b) {
        return a > UINT64_MAX - b ? UINT64_MAX : a + b;
    }
    static uint64_t sat_mul(uint64_t a, uint64_t b) {
        if (a == 0 || b == 0) return 0;
        if (a > UINT64_MAX / b) return UINT64_MAX;
        return a * b;
    }
};

struct ReasonResult {
    Status status = Status::Ok;
    LatentState final_state;
    std::vector<float> readout;
    uint32_t steps_executed = 0;
    uint32_t thought_budget = 0;
    HaltReason halt_reason = HaltReason::None;
    float difficulty = 0.0f;
    float last_delta = 0.0f;
    bool cache_hit = false;
    bool trace_cache_hit = false;
    bool fast_path = false;
    AccountingStats accounting;
    ThoughtState thought;
};

// A cache entry returned by ThoughtCache.
struct ThoughtCacheEntry {
    uint64_t query_hash = 0;
    uint64_t config_hash = 0;
    std::vector<float> embedding;
    uint32_t embedding_dim = 0;
    std::vector<float> latent;
    std::vector<float> readout;
    uint32_t slots = 0;
    uint32_t dim = 0;
    uint32_t steps = 0;
    HaltReason halt_reason = HaltReason::None;
    float difficulty = 0.0f;
};

enum class CacheHitKind : uint32_t { Miss = 0, Hash = 1, Similarity = 2 };

struct CacheLookupInfo {
    CacheHitKind kind = CacheHitKind::Miss;
    size_t entries_scanned = 0;
    uint64_t bytes_compared = 0;
    uint64_t macs = 0;
    float similarity = 0.0f;
};

struct ThoughtCacheStats {
    uint64_t hits = 0;
    uint64_t misses = 0;
    uint64_t hash_hits = 0;
    uint64_t similarity_hits = 0;
    uint64_t insertions = 0;
    uint64_t updates = 0;
    uint64_t evictions = 0;
    uint64_t rejections = 0;
    size_t entries = 0;
    size_t bytes = 0;
};

// External trace-cache payload exchanged through the trace cache hook.
struct TraceRecord {
    uint64_t query_hash = 0;
    uint32_t dim = 0;
    uint32_t slots = 0;
    std::vector<float> input_embedding;
    std::vector<float> latent;
    std::vector<float> readout;
    uint32_t steps = 0;
    HaltReason halt_reason = HaltReason::None;
    float difficulty = 0.0f;
};

// Hook context for one thought step.
struct HookQueryInfo {
    uint64_t query_hash = 0;
    uint32_t input_dim = 0;
    uint32_t dim = 0;
    uint32_t slots = 0;
    uint32_t readout_dim = 0;
    uint32_t thought_budget = 0;
};

struct HookStepInfo {
    uint64_t query_hash = 0;
    uint32_t step = 0;       // 1-based step about to execute / just executed
    uint32_t max_steps = 0;
    uint32_t block_index = 0;  // 0 for per-step hooks
    uint32_t blocks_per_step = 0;
    uint32_t dim = 0;
    uint32_t slots = 0;
};

// Side-channel accounting reported by hooks.
struct HookAccounting {
    uint64_t bytes_read = 0;
    uint64_t bytes_written = 0;
    uint64_t macs = 0;
    uint64_t flops = 0;
};

}  // namespace latent
}  // namespace reasoning
}  // namespace qwan

#endif  // QWAN_REASONING_LATENT_TYPES_HPP
