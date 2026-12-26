// QWAN continuous-batching scheduler: shared types, request model, config.
//
// This module is a serving/request scheduler layered above the graph scheduler
// (src/runtime/loader/scheduler.*). It is C++17, standard library only, and
// deterministic: all time is supplied by the caller in integer milliseconds
// and no scheduler decision depends on wall-clock time, randomness, unordered
// container iteration, or floating point.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace scheduling {

constexpr std::size_t kNumPriorityClasses = 4;

// Lower numeric class = higher scheduling priority.
enum class PriorityClass : uint8_t {
    Interactive = 0,
    Normal = 1,
    Batch = 2,
    Background = 3,
};

inline const char* priority_name(PriorityClass p) {
    switch (p) {
        case PriorityClass::Interactive: return "interactive";
        case PriorityClass::Normal: return "normal";
        case PriorityClass::Batch: return "batch";
        case PriorityClass::Background: return "background";
    }
    return "unknown";
}

inline bool parse_priority(const std::string& s, PriorityClass& out) {
    if (s == "interactive" || s == "high" || s == "realtime") {
        out = PriorityClass::Interactive;
        return true;
    }
    if (s == "normal" || s == "default" || s == "medium") {
        out = PriorityClass::Normal;
        return true;
    }
    if (s == "batch" || s == "low") {
        out = PriorityClass::Batch;
        return true;
    }
    if (s == "background" || s == "bg" || s == "idle") {
        out = PriorityClass::Background;
        return true;
    }
    return false;
}

// Base priority keys (lower = more important). Spacing leaves room for
// priority_bias and aging to reorder without overflowing a class boundary
// accidentally.
inline int64_t priority_base(PriorityClass p) {
    switch (p) {
        case PriorityClass::Interactive: return 0;
        case PriorityClass::Normal: return 1000;
        case PriorityClass::Batch: return 2000;
        case PriorityClass::Background: return 3000;
    }
    return 1000;
}

enum class RequestState : uint8_t {
    Queued = 0,
    Prefill = 1,
    Decode = 2,
    Preempted = 3,
    Completed = 4,
    Cancelled = 5,
    TimedOut = 6,
    Failed = 7,
};

inline const char* request_state_name(RequestState s) {
    switch (s) {
        case RequestState::Queued: return "queued";
        case RequestState::Prefill: return "prefill";
        case RequestState::Decode: return "decode";
        case RequestState::Preempted: return "preempted";
        case RequestState::Completed: return "completed";
        case RequestState::Cancelled: return "cancelled";
        case RequestState::TimedOut: return "timed_out";
        case RequestState::Failed: return "failed";
    }
    return "unknown";
}

enum class FinishReason : uint8_t {
    None = 0,
    Completed = 1,
    TokenBudget = 2,
    Cancelled = 3,
    Timeout = 4,
    ContextLimit = 5,
    Error = 6,
    PreemptRejected = 7,
    Deadline = 8,
};

inline const char* finish_reason_name(FinishReason r) {
    switch (r) {
        case FinishReason::None: return "none";
        case FinishReason::Completed: return "completed";
        case FinishReason::TokenBudget: return "token_budget";
        case FinishReason::Cancelled: return "cancelled";
        case FinishReason::Timeout: return "timeout";
        case FinishReason::ContextLimit: return "context_limit";
        case FinishReason::Error: return "error";
        case FinishReason::PreemptRejected: return "preempt_rejected";
        case FinishReason::Deadline: return "deadline";
    }
    return "unknown";
}

enum class PreemptMode : uint8_t {
    // Drop victim KV and recompute its prompt + already generated tokens when
    // it is re-admitted. No host memory is used.
    Recompute = 0,
    // Snapshot victim KV to host storage, then restore it into a new slot on
    // re-admission. Falls back to recompute if restore fails.
    Swap = 1,
    // Never preempt; admission and step building simply stop under pressure.
    Reject = 2,
};

inline const char* preempt_mode_name(PreemptMode m) {
    switch (m) {
        case PreemptMode::Recompute: return "recompute";
        case PreemptMode::Swap: return "swap";
        case PreemptMode::Reject: return "reject";
    }
    return "unknown";
}

enum class BatchPhase : uint8_t {
    Prefill = 0,
    Decode = 1,
};

inline const char* batch_phase_name(BatchPhase p) {
    return p == BatchPhase::Prefill ? "prefill" : "decode";
}

// Analytical model profile used for step-level bandwidth accounting. Values
// mirror docs/spec/perf-budget.md. `valid == false` disables model accounting.
struct ModelProfile {
    bool valid = false;
    double active_params = 0.0;   // P_active touched per token
    double weight_bits = 5.0;     // b_w effective bits incl. metadata
    double kv_bits = 16.0;        // b_kv elements bits
    uint32_t layers = 0;          // L
    uint32_t kv_heads = 0;        // H_kv
    uint32_t head_dim = 0;        // D_head
    uint32_t query_heads = 0;     // H (for attention FLOP estimate)
    uint64_t vocab = 0;           // V (informational)
    uint64_t hidden = 0;          // d (informational)
    double activation_bytes_per_token = 0.0;
    double wall_gbs = 40.0;       // B_wall
    double efficiency = 0.70;     // eta (0 < eta <= 1)
    double compute_gflops = 0.0;  // effective planning compute ceiling

    double kv_bytes_per_token() const {
        return static_cast<double>(layers) * 2.0 *
               static_cast<double>(kv_heads) *
               static_cast<double>(head_dim) * (kv_bits / 8.0);
    }
    double weight_bytes_per_step() const {
        return active_params * (weight_bits / 8.0);
    }
    bool usable() const {
        return valid && active_params > 0.0 && weight_bits > 0.0 &&
               wall_gbs > 0.0 && efficiency > 0.0;
    }
};

// Reference micro-profile (Model C from perf-budget.md §3.2), 4-bit g=64
// (effective 5 bits), KV f16.
inline ModelProfile model_c_profile() {
    ModelProfile m;
    m.valid = true;
    m.active_params = 3280000.0;
    m.weight_bits = 5.0;
    m.kv_bits = 16.0;
    m.layers = 4;
    m.kv_heads = 1;
    m.head_dim = 64;
    m.query_heads = 4;
    m.vocab = 4096;
    m.hidden = 256;
    m.activation_bytes_per_token = 20000.0;  // 0.02 MB planning value
    m.wall_gbs = 40.0;
    m.efficiency = 0.70;
    m.compute_gflops = 80.0;
    return m;
}

struct SchedulerConfig {
    // Concurrency / step shape.
    uint32_t max_batch_size = 8;        // sequence entries per token step
    uint32_t max_running_requests = 16; // admitted requests (running + preempted can wait)
    uint64_t max_batched_tokens = 512;  // prefill + decode compute tokens per step
    uint32_t max_prefill_chunk_tokens = 128;
    uint32_t max_decode_tokens_per_request = 1;

    // KV slot pool.
    uint64_t kv_slots = 16;
    uint64_t kv_tokens_per_slot = 1024;
    double kv_watermark = 0.90;
    bool enable_kv_watermark = true;

    // Batching / preemption policy.
    bool enable_chunked_prefill = true;
    bool enable_preemption = true;
    PreemptMode preempt_mode = PreemptMode::Recompute;
    bool decode_first_within_priority = true;

    // Fairness / aging. Effective priority decreases by `aging_step` for every
    // full `aging_interval_ms` a request has spent admitted or waiting.
    bool enable_aging = true;
    int64_t aging_interval_ms = 100;
    int64_t aging_step = 1;
    int64_t priority_floor = -1000000;
    int64_t priority_ceiling = 1000000;

    // Deadlines / timeouts / budget.
    bool enforce_deadlines = true;
    bool enforce_timeouts = true;
    uint64_t default_max_new_tokens = 128;
    uint64_t default_max_context_tokens = 0;  // 0 => kv_tokens_per_slot
    uint64_t total_token_budget = 0;          // 0 => unlimited generated tokens

    // History retention for finished request records.
    uint64_t max_finished_history = 1024;

    // Optional analytical accounting profile.
    ModelProfile model = model_c_profile();
};

// A request as submitted by a caller. `id`, `arrival_seq`, and timing fields
// are assigned by the scheduler. `token_budget == 0` means "use
// max_new_tokens"; `max_new_tokens == 0` means "use config default".
struct Request {
    uint64_t id = 0;
    uint64_t arrival_seq = 0;
    int64_t arrival_ms = 0;
    PriorityClass priority = PriorityClass::Normal;
    int32_t priority_bias = 0;  // added to base key; negative raises priority

    uint64_t prompt_tokens = 0;
    uint64_t max_new_tokens = 0;
    uint64_t token_budget = 0;  // hard cap on generated tokens

    uint64_t generated_tokens = 0;
    uint64_t computed_tokens = 0;  // tokens whose KV is resident in the slot
    uint64_t prefill_target = 0;   // computed_tokens target to finish prefill

    uint64_t max_context_tokens = 0;  // 0 => config default / slot cap
    int64_t deadline_ms = 0;          // absolute, 0 = none
    int64_t timeout_ms = 0;           // relative to arrival_ms, 0 = none
    uint64_t client_id = 0;           // fairness / attribution tag

    bool allow_preempt = true;
    bool allow_chunked_prefill = true;
    std::string tag;
    std::string error;

    // Lifecycle bookkeeping (scheduler-owned).
    RequestState state = RequestState::Queued;
    FinishReason finish_reason = FinishReason::None;
    int32_t kv_slot = -1;
    int64_t queued_at_ms = 0;
    int64_t admitted_at_ms = 0;
    int64_t first_token_ms = 0;
    int64_t last_token_ms = 0;
    int64_t finished_at_ms = 0;
    uint32_t preemptions = 0;
    uint32_t admission_count = 0;
    uint64_t waiting_ms_accum = 0;
    uint64_t prefill_tokens_computed = 0;
    uint64_t recompute_tokens = 0;
    bool resumed_from_swap = false;
    bool cancel_requested = false;
};

// Deterministic effective priority key (lower = scheduled first). Aging is
// applied identically to waiting and active requests using `queued_at_ms`
// (which tracks the current wait segment start for waiting requests and the
// admission time for active requests).
inline int64_t effective_priority(const Request& r, int64_t now_ms,
                                  const SchedulerConfig& cfg) {
    int64_t base = priority_base(r.priority) +
                   static_cast<int64_t>(r.priority_bias);
    if (cfg.enable_aging && cfg.aging_interval_ms > 0 && cfg.aging_step > 0 &&
        now_ms > r.queued_at_ms) {
        const int64_t waited = now_ms - r.queued_at_ms;
        const int64_t intervals = waited / cfg.aging_interval_ms;
        base -= intervals * cfg.aging_step;
    }
    if (base < cfg.priority_floor) base = cfg.priority_floor;
    if (base > cfg.priority_ceiling) base = cfg.priority_ceiling;
    return base;
}

inline bool deadline_expired(const Request& r, int64_t now_ms) {
    return r.deadline_ms > 0 && now_ms >= r.deadline_ms;
}

inline bool timeout_expired(const Request& r, int64_t now_ms) {
    return r.timeout_ms > 0 && r.arrival_ms > 0 &&
           now_ms - r.arrival_ms >= r.timeout_ms;
}

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
