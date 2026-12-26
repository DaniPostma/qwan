// Deterministic continuous-batching scheduler for QWAN serving.
//
// Lifecycle per step:
//   1. BatchScheduler::make_step(now_ms) expires deadlines/timeouts, admits
//      requests (restoring swap snapshots or assigning KV slots), applies
//      preemption under KV pressure, and returns a token-step BatchPlan.
//   2. The engine executes the plan (attention over the listed KV slots and
//      token ranges) and returns per-entry outcomes.
//   3. BatchScheduler::commit_step(execution) advances request state, releases
//      finished KV slots, records latency/throughput accounting, and clears
//      the in-flight plan.
//
// All decisions are deterministic functions of configuration, request fields,
// and caller-supplied `now_ms`. No wall clock or RNG is consulted.
#pragma once

#include <cstdint>
#include <deque>
#include <map>
#include <mutex>
#include <set>
#include <string>
#include <vector>

#include "accounting.hpp"
#include "kv_slots.hpp"
#include "request_queue.hpp"
#include "scheduler_types.hpp"

namespace qwan {
namespace runtime {
namespace scheduling {

struct BatchEntry {
    uint64_t request_id = 0;
    uint64_t arrival_seq = 0;
    uint64_t client_id = 0;
    PriorityClass priority = PriorityClass::Normal;
    int64_t priority_key = 0;
    BatchPhase phase = BatchPhase::Prefill;
    int32_t kv_slot = -1;

    // Positions within the request context. For prefill, token_start is the
    // first prompt/context position to compute and token_count is the chunk
    // size. For decode, token_start is the position of the last generated
    // token to feed and token_count is 1 (or speculative verify depth).
    uint64_t token_start = 0;
    uint32_t token_count = 0;
    bool prefill_complete = false;
    bool produces_token = false;
    uint32_t planned_output_tokens = 0;

    uint64_t kv_tokens_before = 0;
    uint64_t kv_tokens_after = 0;
    uint64_t attention_read_tokens = 0;
    uint64_t context_tokens = 0;  // prompt_tokens + generated_tokens before step
};

struct StepPlan {
    bool valid = false;
    uint64_t step_index = 0;
    int64_t now_ms = 0;

    std::vector<BatchEntry> entries;
    std::vector<uint64_t> admitted_ids;
    std::vector<uint64_t> preempted_ids;
    std::vector<uint64_t> finished_ids;  // expired/cancelled during make_step

    uint32_t total_compute_tokens = 0;
    uint32_t prefill_tokens = 0;
    uint32_t decode_tokens = 0;
    uint32_t planned_output_tokens = 0;

    // Analytical step accounting (populated when cfg.model.usable()).
    uint64_t weight_bytes = 0;
    uint64_t kv_read_bytes = 0;
    uint64_t activation_bytes = 0;
    uint64_t total_bytes = 0;
    double modeled_tok_per_s = 0.0;
    double required_gflops = 0.0;

    bool has_work() const { return !entries.empty(); }
};

struct EntryOutcome {
    uint64_t request_id = 0;
    uint32_t produced_tokens = 0;
    bool finished = false;  // engine hit EOS / stop sequence
    FinishReason finish_reason = FinishReason::Completed;
    bool error = false;
    std::string error_message;
    std::vector<int32_t> tokens;
};

struct StepExecution {
    int64_t now_ms = 0;  // 0 => reuse the plan's now_ms
    std::vector<EntryOutcome> outcomes;
};

struct CommitReport {
    bool ok = false;
    std::string error;
    uint64_t step_index = 0;
    std::vector<uint64_t> completed_ids;
    std::vector<uint64_t> cancelled_ids;
    std::vector<uint64_t> timed_out_ids;
    std::vector<uint64_t> failed_ids;
    uint64_t generated_tokens = 0;
    uint64_t prefill_compute_tokens = 0;
    uint64_t decode_compute_tokens = 0;
};

struct SchedulerStats {
    uint64_t submitted = 0;
    uint64_t admitted = 0;
    uint64_t completed = 0;
    uint64_t cancelled = 0;
    uint64_t timed_out = 0;
    uint64_t deadlines_expired = 0;
    uint64_t failed = 0;

    uint64_t preempted_recompute = 0;
    uint64_t preempted_swap = 0;
    uint64_t preempt_skipped = 0;
    uint64_t recompute_tokens = 0;
    uint64_t swap_bytes_out = 0;
    uint64_t swap_bytes_in = 0;
    uint64_t swap_restore_failures = 0;

    uint64_t steps = 0;
    uint64_t batches = 0;
    uint64_t empty_batches = 0;
    uint64_t prefill_compute_tokens = 0;
    uint64_t decode_compute_tokens = 0;
    uint64_t generated_tokens = 0;
    uint64_t prefill_generated_tokens = 0;
    uint64_t decode_generated_tokens = 0;

    uint64_t total_batched_tokens = 0;
    uint64_t max_batched_tokens = 0;
    uint64_t max_batch_entries = 0;
    uint64_t max_resident_kv_tokens = 0;

    uint64_t total_wait_ms = 0;
    uint64_t total_ttft_ms = 0;
    uint64_t total_inter_token_ms = 0;
    uint64_t total_e2e_ms = 0;

    uint64_t weight_bytes = 0;
    uint64_t kv_read_bytes = 0;
    uint64_t activation_bytes = 0;
    uint64_t modeled_bytes = 0;
    uint64_t modeled_output_tokens = 0;
    double modeled_tok_per_s_avg = 0.0;
    double last_modeled_tok_per_s = 0.0;

    uint64_t per_class_submitted[kNumPriorityClasses] = {0, 0, 0, 0};
    uint64_t per_class_admitted[kNumPriorityClasses] = {0, 0, 0, 0};
    uint64_t per_class_generated[kNumPriorityClasses] = {0, 0, 0, 0};
    uint64_t per_class_preempted[kNumPriorityClasses] = {0, 0, 0, 0};

    int64_t first_step_ms = 0;
    int64_t last_step_ms = 0;
};

struct SchedulerMetrics {
    SchedulerStats stats;
    LatencySummary ttft;
    LatencySummary inter_token;
    LatencySummary wait;
    LatencySummary e2e;
    uint32_t active_requests = 0;
    uint32_t waiting_requests = 0;
    uint32_t in_flight_plan_entries = 0;
    uint64_t kv_resident_tokens = 0;
    uint64_t kv_reserved_tokens = 0;
    double kv_utilization = 0.0;
    double measured_tok_per_s = 0.0;         // generated tokens / active span
    double measured_decode_tok_per_s = 0.0;  // decode-phase generated / span
};

class BatchScheduler {
public:
    explicit BatchScheduler(SchedulerConfig config = SchedulerConfig());
    ~BatchScheduler();

    BatchScheduler(const BatchScheduler&) = delete;
    BatchScheduler& operator=(const BatchScheduler&) = delete;

    // Validates config and (re)initializes the KV slot pool with optional
    // backing hooks. Clears all request state and statistics.
    bool initialize(KvHooks* hooks = nullptr, std::string* error = nullptr);
    void reset();

    const SchedulerConfig& config() const { return config_; }
    SchedulerConfig& mutable_config();
    // Replacing config does not reinitialize the KV pool; call initialize()
    // after changing kv_slots / kv_tokens_per_slot.
    void set_config(const SchedulerConfig& config);

    // Submits a request at `now_ms`. Assigns id, arrival_seq, timestamps and
    // normalizes token_budget / max_new_tokens / max_context_tokens.
    uint64_t submit(Request request, int64_t now_ms,
                    std::string* error = nullptr);

    // Cancels a waiting or active request. If the request is part of the
    // currently in-flight plan, cancellation takes effect when that plan is
    // committed; otherwise it completes immediately.
    bool cancel(uint64_t id, int64_t now_ms,
                CommitReport* report = nullptr);

    // Cancels every waiting and active request deterministically (by id).
    CommitReport cancel_all(int64_t now_ms);

    bool has_pending_plan() const;
    bool is_active(uint64_t id) const;
    bool is_waiting(uint64_t id) const;
    bool get_request(uint64_t id, Request& out) const;

    // Builds the next token-step batch. Requires !has_pending_plan().
    StepPlan make_step(int64_t now_ms);

    // Applies engine outcomes to the pending plan.
    CommitReport commit_step(const StepExecution& execution);

    std::size_t active_count() const;
    std::size_t waiting_count() const;
    KvSlotPool& kv_pool() { return pool_; }
    const KvSlotPool& kv_pool() const { return pool_; }

    SchedulerStats stats() const;
    SchedulerMetrics metrics(int64_t now_ms) const;

    // Returns the finished-request record if retained in history.
    bool get_finished(uint64_t id, Request& out) const;

private:
    bool validate_config(const SchedulerConfig& cfg, std::string* error) const;
    bool initialize_locked(KvHooks* hooks, std::string* error);
    bool admit_locked(int64_t now_ms, StepPlan& plan);
    int try_restore_swap_locked(Request& req, int64_t now_ms, uint64_t use_seq);
    int acquire_slot_for_request_locked(Request& req, int64_t now_ms,
                                        uint64_t use_seq, bool* oom);
    bool preempt_victim_locked(int64_t now_ms, uint64_t requester_id,
                               const std::set<uint64_t>& exclude_ids,
                               int64_t requester_key, bool require_lower_priority,
                               StepPlan& plan);
    void finish_locked(Request req, FinishReason reason, int64_t now_ms,
                       const std::string& error, std::vector<uint64_t>* finished_ids,
                       CommitReport* report);
    void record_history_locked(const Request& req);
    void update_model_accounting_locked(StepPlan& plan);
    bool id_in_pending_plan_locked(uint64_t id) const;

    mutable std::mutex mutex_;
    SchedulerConfig config_;
    RequestQueue queue_;
    KvSlotPool pool_;
    std::map<uint64_t, Request> active_;
    std::map<uint64_t, KvSlotSnapshot> swap_snapshots_;
    std::map<uint64_t, Request> finished_;
    std::deque<uint64_t> finished_order_;
    std::set<uint64_t> cancel_pending_;

    uint64_t next_request_id_ = 1;
    uint64_t next_arrival_seq_ = 1;
    uint64_t next_step_index_ = 1;
    uint64_t use_seq_ = 1;

    bool in_flight_ = false;
    StepPlan pending_plan_;

    SchedulerStats stats_;
    std::vector<uint64_t> ttft_samples_ms_;
    std::vector<uint64_t> inter_token_samples_ms_;
    std::vector<uint64_t> wait_samples_ms_;
    std::vector<uint64_t> e2e_samples_ms_;
};

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
