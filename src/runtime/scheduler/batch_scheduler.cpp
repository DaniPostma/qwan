#include "batch_scheduler.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace qwan {
namespace runtime {
namespace scheduling {

namespace {

struct ActiveSortEntry {
    int64_t priority = 0;
    int state_rank = 0;
    uint64_t arrival_seq = 0;
    uint64_t id = 0;
};

int phase_rank(RequestState state, bool decode_first) {
    if (state == RequestState::Decode) return decode_first ? 0 : 1;
    return decode_first ? 1 : 0;
}

int victim_phase_rank(RequestState state) {
    // Prefer preempting a partially prefetched request over a decoding one:
    // it has produced fewer tokens and is cheaper to recompute.
    return state == RequestState::Prefill ? 0 : 1;
}

bool active_sort_less(const ActiveSortEntry& a, const ActiveSortEntry& b) {
    if (a.priority != b.priority) return a.priority < b.priority;
    if (a.state_rank != b.state_rank) return a.state_rank < b.state_rank;
    if (a.arrival_seq != b.arrival_seq) return a.arrival_seq < b.arrival_seq;
    return a.id < b.id;
}

struct VictimSortEntry {
    int64_t priority = 0;
    int state_rank = 0;
    uint64_t arrival_seq = 0;
    uint64_t id = 0;
};

bool victim_sort_better(const VictimSortEntry& a, const VictimSortEntry& b) {
    if (a.priority != b.priority) return a.priority > b.priority;
    if (a.state_rank != b.state_rank) return a.state_rank < b.state_rank;
    if (a.arrival_seq != b.arrival_seq) return a.arrival_seq > b.arrival_seq;
    return a.id > b.id;
}

std::size_t priority_index(PriorityClass p) {
    const std::size_t idx = static_cast<std::size_t>(p);
    return idx < kNumPriorityClasses ? idx : static_cast<std::size_t>(PriorityClass::Normal);
}

}  // namespace

// ---- Construction / configuration -----------------------------------------

BatchScheduler::BatchScheduler(SchedulerConfig config)
    : config_(std::move(config)) {
    std::string error;
    initialize_locked(nullptr, &error);
}

BatchScheduler::~BatchScheduler() = default;

bool BatchScheduler::validate_config(const SchedulerConfig& cfg,
                                     std::string* error) const {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (cfg.max_batch_size == 0) return fail("max_batch_size must be > 0");
    if (cfg.max_running_requests == 0)
        return fail("max_running_requests must be > 0");
    if (cfg.max_batched_tokens == 0)
        return fail("max_batched_tokens must be > 0");
    if (cfg.max_prefill_chunk_tokens == 0)
        return fail("max_prefill_chunk_tokens must be > 0");
    if (cfg.max_decode_tokens_per_request == 0)
        return fail("max_decode_tokens_per_request must be > 0");
    if (cfg.kv_slots == 0 ||
        cfg.kv_slots > static_cast<uint64_t>(std::numeric_limits<uint32_t>::max()))
        return fail("kv_slots must be in (0, UINT32_MAX]");
    if (cfg.kv_tokens_per_slot == 0)
        return fail("kv_tokens_per_slot must be > 0");
    if (cfg.max_batched_tokens >
        static_cast<uint64_t>(std::numeric_limits<uint32_t>::max()))
        return fail("max_batched_tokens exceeds uint32_t accounting range");
    if (!(cfg.kv_watermark > 0.0 && cfg.kv_watermark <= 1.0))
        return fail("kv_watermark must be in (0, 1]");
    if (cfg.default_max_new_tokens == 0)
        return fail("default_max_new_tokens must be > 0");
    if (cfg.enable_aging &&
        (cfg.aging_interval_ms <= 0 || cfg.aging_step <= 0))
        return fail("aging_interval_ms and aging_step must be > 0");
    if (cfg.priority_floor > cfg.priority_ceiling)
        return fail("priority_floor must be <= priority_ceiling");
    if (error) error->clear();
    return true;
}

bool BatchScheduler::initialize_locked(KvHooks* hooks, std::string* error) {
    if (!validate_config(config_, error)) return false;
    if (!pool_.initialize(static_cast<uint32_t>(config_.kv_slots),
                          static_cast<uint64_t>(config_.kv_tokens_per_slot),
                          hooks)) {
        if (error) *error = "failed to initialize KV slot pool";
        return false;
    }
    queue_.clear();
    active_.clear();
    swap_snapshots_.clear();
    finished_.clear();
    finished_order_.clear();
    cancel_pending_.clear();
    next_request_id_ = 1;
    next_arrival_seq_ = 1;
    next_step_index_ = 1;
    use_seq_ = 1;
    in_flight_ = false;
    pending_plan_ = StepPlan{};
    stats_ = SchedulerStats{};
    ttft_samples_ms_.clear();
    inter_token_samples_ms_.clear();
    wait_samples_ms_.clear();
    e2e_samples_ms_.clear();
    if (error) error->clear();
    return true;
}

bool BatchScheduler::initialize(KvHooks* hooks, std::string* error) {
    std::lock_guard<std::mutex> lock(mutex_);
    return initialize_locked(hooks, error);
}

void BatchScheduler::reset() {
    std::lock_guard<std::mutex> lock(mutex_);
    KvHooks* hooks = pool_.hooks();
    std::string error;
    initialize_locked(hooks, &error);
}

SchedulerConfig& BatchScheduler::mutable_config() { return config_; }

void BatchScheduler::set_config(const SchedulerConfig& config) {
    std::lock_guard<std::mutex> lock(mutex_);
    config_ = config;
}

// ---- Submission / cancellation --------------------------------------------

uint64_t BatchScheduler::submit(Request request, int64_t now_ms,
                                std::string* error) {
    std::lock_guard<std::mutex> lock(mutex_);
    auto fail = [&](const std::string& msg) -> uint64_t {
        if (error) *error = msg;
        return 0;
    };
    if (request.prompt_tokens == 0)
        return fail("prompt_tokens must be >= 1");

    uint64_t max_new = request.max_new_tokens != 0
                           ? request.max_new_tokens
                           : config_.default_max_new_tokens;
    if (max_new == 0) return fail("max_new_tokens must be > 0");
    uint64_t budget = request.token_budget != 0 ? request.token_budget : max_new;
    if (budget > max_new) budget = max_new;

    uint64_t max_ctx = request.max_context_tokens != 0
                           ? request.max_context_tokens
                           : (config_.default_max_context_tokens != 0
                                  ? config_.default_max_context_tokens
                                  : config_.kv_tokens_per_slot);
    if (max_ctx > config_.kv_tokens_per_slot)
        max_ctx = config_.kv_tokens_per_slot;
    if (max_ctx == 0) return fail("max_context_tokens must be > 0");
    if (request.prompt_tokens > max_ctx)
        return fail("prompt_tokens exceeds max_context_tokens / KV slot capacity");

    if ((!config_.enable_chunked_prefill || !request.allow_chunked_prefill) &&
        request.prompt_tokens > config_.max_batched_tokens) {
        return fail("prompt_tokens exceeds max_batched_tokens while chunked prefill is disabled");
    }

    request.id = next_request_id_++;
    request.arrival_seq = next_arrival_seq_++;
    request.arrival_ms = now_ms;
    request.queued_at_ms = now_ms;
    request.state = RequestState::Queued;
    request.finish_reason = FinishReason::None;
    request.kv_slot = -1;
    request.max_new_tokens = max_new;
    request.token_budget = budget;
    request.max_context_tokens = max_ctx;
    request.generated_tokens = 0;
    request.computed_tokens = 0;
    request.prefill_target = request.prompt_tokens;
    request.prefill_tokens_computed = 0;
    request.cancel_requested = false;
    request.waiting_ms_accum = 0;
    request.error.clear();

    std::string push_error;
    if (!queue_.push(request, &push_error)) return fail(push_error);

    ++stats_.submitted;
    stats_.per_class_submitted[priority_index(request.priority)]++;
    if (error) error->clear();
    return request.id;
}

bool BatchScheduler::id_in_pending_plan_locked(uint64_t id) const {
    for (const auto& e : pending_plan_.entries) {
        if (e.request_id == id) return true;
    }
    return false;
}

bool BatchScheduler::cancel(uint64_t id, int64_t now_ms,
                            CommitReport* report) {
    std::lock_guard<std::mutex> lock(mutex_);
    CommitReport local;
    CommitReport* rep = report ? report : &local;

    Request req;
    if (queue_.pop(id, req)) {
        finish_locked(req, FinishReason::Cancelled, now_ms, "cancelled", nullptr,
                      rep);
        rep->ok = true;
        return true;
    }
    auto ait = active_.find(id);
    if (ait == active_.end()) return false;
    if (in_flight_ && id_in_pending_plan_locked(id)) {
        ait->second.cancel_requested = true;
        cancel_pending_.insert(id);
        rep->ok = true;
        return true;
    }
    Request copy = ait->second;
    finish_locked(copy, FinishReason::Cancelled, now_ms, "cancelled", nullptr, rep);
    rep->ok = true;
    return true;
}

CommitReport BatchScheduler::cancel_all(int64_t now_ms) {
    std::lock_guard<std::mutex> lock(mutex_);
    CommitReport rep;
    rep.ok = true;

    std::vector<Request> waiting = queue_.snapshot();
    for (const Request& w : waiting) {
        Request req;
        if (!queue_.pop(w.id, req)) continue;
        finish_locked(req, FinishReason::Cancelled, now_ms, "cancelled", nullptr,
                      &rep);
    }

    std::vector<uint64_t> active_ids;
    active_ids.reserve(active_.size());
    for (const auto& kv : active_) active_ids.push_back(kv.first);
    for (uint64_t id : active_ids) {
        auto it = active_.find(id);
        if (it == active_.end()) continue;
        if (in_flight_ && id_in_pending_plan_locked(id)) {
            it->second.cancel_requested = true;
            cancel_pending_.insert(id);
            continue;
        }
        Request req = it->second;
        finish_locked(req, FinishReason::Cancelled, now_ms, "cancelled", nullptr,
                      &rep);
    }
    return rep;
}

// ---- Query helpers ---------------------------------------------------------

bool BatchScheduler::has_pending_plan() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return in_flight_;
}

bool BatchScheduler::is_active(uint64_t id) const {
    std::lock_guard<std::mutex> lock(mutex_);
    return active_.find(id) != active_.end();
}

bool BatchScheduler::is_waiting(uint64_t id) const {
    std::lock_guard<std::mutex> lock(mutex_);
    return queue_.find(id) != nullptr;
}

bool BatchScheduler::get_request(uint64_t id, Request& out) const {
    std::lock_guard<std::mutex> lock(mutex_);
    auto it = active_.find(id);
    if (it != active_.end()) {
        out = it->second;
        return true;
    }
    if (const Request* q = queue_.find(id)) {
        out = *q;
        return true;
    }
    auto fit = finished_.find(id);
    if (fit != finished_.end()) {
        out = fit->second;
        return true;
    }
    return false;
}

bool BatchScheduler::get_finished(uint64_t id, Request& out) const {
    std::lock_guard<std::mutex> lock(mutex_);
    auto it = finished_.find(id);
    if (it == finished_.end()) return false;
    out = it->second;
    return true;
}

std::size_t BatchScheduler::active_count() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return active_.size();
}

std::size_t BatchScheduler::waiting_count() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return queue_.size();
}

SchedulerStats BatchScheduler::stats() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return stats_;
}

SchedulerMetrics BatchScheduler::metrics(int64_t now_ms) const {
    std::lock_guard<std::mutex> lock(mutex_);
    SchedulerMetrics m;
    m.stats = stats_;
    m.ttft = summarize_latencies(ttft_samples_ms_);
    m.inter_token = summarize_latencies(inter_token_samples_ms_);
    m.wait = summarize_latencies(wait_samples_ms_);
    m.e2e = summarize_latencies(e2e_samples_ms_);
    m.active_requests = static_cast<uint32_t>(active_.size());
    m.waiting_requests = static_cast<uint32_t>(queue_.size());
    m.in_flight_plan_entries =
        in_flight_ ? static_cast<uint32_t>(pending_plan_.entries.size()) : 0;
    m.kv_resident_tokens = pool_.resident_tokens();
    m.kv_reserved_tokens = pool_.reserved_tokens();
    const uint64_t total_capacity =
        static_cast<uint64_t>(config_.kv_slots) * config_.kv_tokens_per_slot;
    m.kv_utilization =
        total_capacity > 0
            ? static_cast<double>(m.kv_resident_tokens) /
                  static_cast<double>(total_capacity)
            : 0.0;

    int64_t span_ms = 0;
    if (stats_.last_step_ms > stats_.first_step_ms) {
        span_ms = stats_.last_step_ms - stats_.first_step_ms;
    } else if (now_ms > stats_.first_step_ms && stats_.batches > 0) {
        span_ms = now_ms - stats_.first_step_ms;
    }
    if (span_ms > 0) {
        m.measured_tok_per_s =
            static_cast<double>(stats_.generated_tokens) * 1000.0 /
            static_cast<double>(span_ms);
        m.measured_decode_tok_per_s =
            static_cast<double>(stats_.decode_generated_tokens) * 1000.0 /
            static_cast<double>(span_ms);
    }
    return m;
}

// ---- Internal finish/history/accounting -----------------------------------

void BatchScheduler::record_history_locked(const Request& req) {
    if (config_.max_finished_history == 0) return;
    finished_[req.id] = req;
    finished_order_.push_back(req.id);
    while (finished_order_.size() > config_.max_finished_history) {
        const uint64_t old = finished_order_.front();
        finished_order_.pop_front();
        finished_.erase(old);
    }
}

void BatchScheduler::finish_locked(Request req, FinishReason reason,
                                   int64_t now_ms, const std::string& error,
                                   std::vector<uint64_t>* finished_ids,
                                   CommitReport* report) {
    if (req.kv_slot >= 0) {
        pool_.release(req.kv_slot, true);
        req.kv_slot = -1;
    }
    active_.erase(req.id);
    cancel_pending_.erase(req.id);
    swap_snapshots_.erase(req.id);
    queue_.erase(req.id);
    req.cancel_requested = false;

    const bool was_waiting = (req.state == RequestState::Queued ||
                              req.state == RequestState::Preempted);
    if (was_waiting && now_ms > req.queued_at_ms) {
        req.waiting_ms_accum +=
            static_cast<uint64_t>(now_ms - req.queued_at_ms);
    }
    req.finish_reason = reason;
    req.error = error;
    req.finished_at_ms = now_ms;
    switch (reason) {
        case FinishReason::Cancelled:
            req.state = RequestState::Cancelled;
            ++stats_.cancelled;
            break;
        case FinishReason::Timeout:
            req.state = RequestState::TimedOut;
            ++stats_.timed_out;
            break;
        case FinishReason::Deadline:
            req.state = RequestState::TimedOut;
            ++stats_.timed_out;
            ++stats_.deadlines_expired;
            break;
        case FinishReason::Error:
        case FinishReason::PreemptRejected:
            req.state = RequestState::Failed;
            ++stats_.failed;
            break;
        case FinishReason::Completed:
        case FinishReason::TokenBudget:
        case FinishReason::ContextLimit:
        case FinishReason::None:
            req.state = RequestState::Completed;
            ++stats_.completed;
            break;
    }

    const uint64_t e2e =
        now_ms >= req.arrival_ms
            ? static_cast<uint64_t>(now_ms - req.arrival_ms)
            : 0;
    stats_.total_wait_ms += req.waiting_ms_accum;
    stats_.total_e2e_ms += e2e;
    wait_samples_ms_.push_back(req.waiting_ms_accum);
    e2e_samples_ms_.push_back(e2e);

    record_history_locked(req);
    if (finished_ids) finished_ids->push_back(req.id);
    if (report) {
        switch (reason) {
            case FinishReason::Cancelled:
                report->cancelled_ids.push_back(req.id);
                break;
            case FinishReason::Timeout:
            case FinishReason::Deadline:
                report->timed_out_ids.push_back(req.id);
                break;
            case FinishReason::Error:
            case FinishReason::PreemptRejected:
                report->failed_ids.push_back(req.id);
                break;
            default:
                report->completed_ids.push_back(req.id);
                break;
        }
    }
}

void BatchScheduler::update_model_accounting_locked(StepPlan& plan) {
    if (!config_.model.usable()) return;
    const ModelProfile& m = config_.model;

    double kv_bytes = 0.0;
    double attn_flops = 0.0;
    for (const BatchEntry& e : plan.entries) {
        kv_bytes += static_cast<double>(e.attention_read_tokens) *
                    m.kv_bytes_per_token();
        attn_flops += 4.0 * static_cast<double>(m.layers) *
                      static_cast<double>(m.query_heads) *
                      static_cast<double>(m.head_dim) *
                      static_cast<double>(e.token_count) *
                      static_cast<double>(e.attention_read_tokens);
    }
    const double weight_bytes = m.weight_bytes_per_step();
    const double act_bytes = static_cast<double>(plan.total_compute_tokens) *
                             m.activation_bytes_per_token;
    const double total_bytes = weight_bytes + kv_bytes + act_bytes;

    plan.weight_bytes = static_cast<uint64_t>(weight_bytes);
    plan.kv_read_bytes = static_cast<uint64_t>(kv_bytes);
    plan.activation_bytes = static_cast<uint64_t>(act_bytes);
    plan.total_bytes = plan.weight_bytes + plan.kv_read_bytes +
                       plan.activation_bytes;

    const double effective_bw = m.wall_gbs * 1.0e9 * m.efficiency;
    if (total_bytes > 0.0 && plan.planned_output_tokens > 0) {
        plan.modeled_tok_per_s =
            (effective_bw / total_bytes) *
            static_cast<double>(plan.planned_output_tokens);
    } else {
        plan.modeled_tok_per_s = 0.0;
    }

    if (plan.planned_output_tokens > 0 && plan.modeled_tok_per_s > 0.0) {
        const double main_flops =
            2.0 * m.active_params *
            static_cast<double>(plan.total_compute_tokens);
        const double step_flops = main_flops + attn_flops;
        const double step_time_s =
            static_cast<double>(plan.planned_output_tokens) /
            plan.modeled_tok_per_s;
        if (step_time_s > 0.0) {
            plan.required_gflops = step_flops / step_time_s / 1.0e9;
        }
    } else {
        plan.required_gflops = 0.0;
    }

    stats_.weight_bytes += plan.weight_bytes;
    stats_.kv_read_bytes += plan.kv_read_bytes;
    stats_.activation_bytes += plan.activation_bytes;
    stats_.modeled_bytes += plan.total_bytes;
    stats_.modeled_output_tokens += plan.planned_output_tokens;
    stats_.last_modeled_tok_per_s = plan.modeled_tok_per_s;
    if (stats_.modeled_bytes > 0) {
        stats_.modeled_tok_per_s_avg =
            static_cast<double>(stats_.modeled_output_tokens) *
            effective_bw / static_cast<double>(stats_.modeled_bytes);
    }
}

// ---- Preemption / admission -----------------------------------------------

bool BatchScheduler::preempt_victim_locked(
    int64_t now_ms, uint64_t requester_id,
    const std::set<uint64_t>& exclude_ids, int64_t requester_key,
    bool require_lower_priority, StepPlan& plan) {
    if (!config_.enable_preemption || config_.preempt_mode == PreemptMode::Reject)
        return false;

    bool found = false;
    VictimSortEntry best;
    uint64_t best_id = 0;
    for (const auto& kv : active_) {
        const Request& r = kv.second;
        if (r.id == requester_id) continue;
        if (exclude_ids.find(r.id) != exclude_ids.end()) continue;
        if (!r.allow_preempt) continue;
        if (r.kv_slot < 0) continue;
        const int64_t key = effective_priority(r, now_ms, config_);
        if (require_lower_priority && !(key > requester_key)) continue;
        VictimSortEntry cand;
        cand.priority = key;
        cand.state_rank = victim_phase_rank(r.state);
        cand.arrival_seq = r.arrival_seq;
        cand.id = r.id;
        if (!found || victim_sort_better(cand, best)) {
            found = true;
            best = cand;
            best_id = r.id;
        }
    }
    if (!found) {
        ++stats_.preempt_skipped;
        return false;
    }

    auto vit = active_.find(best_id);
    if (vit == active_.end()) return false;
    Request victim = vit->second;

    bool swapped = false;
    if (config_.preempt_mode == PreemptMode::Swap && victim.kv_slot >= 0) {
        KvSlotSnapshot snap;
        if (pool_.snapshot_and_release(victim.kv_slot, snap)) {
            victim.kv_slot = -1;
            victim.state = RequestState::Preempted;
            ++victim.preemptions;
            victim.resumed_from_swap = false;
            stats_.swap_bytes_out += snap.bytes();
            swap_snapshots_[victim.id] = std::move(snap);
            ++stats_.preempted_swap;
            stats_.per_class_preempted[priority_index(victim.priority)]++;
            swapped = true;
        }
    }

    if (!swapped) {
        if (victim.kv_slot >= 0) {
            pool_.release(victim.kv_slot, true);
            victim.kv_slot = -1;
        }
        victim.computed_tokens = 0;
        victim.prefill_target =
            victim.prompt_tokens + victim.generated_tokens;
        victim.state = RequestState::Preempted;
        ++victim.preemptions;
        victim.resumed_from_swap = false;
        ++stats_.preempted_recompute;
        stats_.recompute_tokens += victim.prefill_target;
        stats_.per_class_preempted[priority_index(victim.priority)]++;
    }

    active_.erase(best_id);
    victim.queued_at_ms = now_ms;
    std::string push_error;
    if (!queue_.push(victim, &push_error)) {
        // Should never happen (id was unique in active); put it back.
        active_.emplace(best_id, victim);
        return false;
    }
    plan.preempted_ids.push_back(best_id);
    return true;
}

int BatchScheduler::try_restore_swap_locked(Request& req, int64_t now_ms,
                                            uint64_t use_seq) {
    auto snap_it = swap_snapshots_.find(req.id);
    if (snap_it == swap_snapshots_.end()) return -1;
    KvSlotSnapshot snap = std::move(snap_it->second);
    swap_snapshots_.erase(snap_it);
    const int slot = pool_.restore(req.id, snap, use_seq);
    if (slot < 0) {
        ++stats_.swap_restore_failures;
        req.computed_tokens = 0;
        req.prefill_target = req.prompt_tokens + req.generated_tokens;
        req.resumed_from_swap = false;
        stats_.recompute_tokens += req.prefill_target;
        return -1;
    }
    req.kv_slot = slot;
    req.computed_tokens =
        std::min<uint64_t>(snap.token_count, req.max_context_tokens);
    if (req.prefill_target == 0)
        req.prefill_target = req.prompt_tokens;
    req.state = (req.computed_tokens >= req.prefill_target)
                    ? RequestState::Decode
                    : RequestState::Prefill;
    req.resumed_from_swap = true;
    req.admitted_at_ms = now_ms;
    req.queued_at_ms = now_ms;
    stats_.swap_bytes_in += snap.bytes();
    return slot;
}

int BatchScheduler::acquire_slot_for_request_locked(Request& req,
                                                    int64_t now_ms,
                                                    uint64_t use_seq,
                                                    bool* oom) {
    if (oom) *oom = false;
    uint64_t desired = req.prefill_target > req.prompt_tokens
                           ? req.prefill_target
                           : req.prompt_tokens;
    if (desired > req.max_context_tokens) desired = req.max_context_tokens;
    if (desired == 0) desired = 1;
    bool local_oom = false;
    const int slot = pool_.acquire(req.id, desired, use_seq, &local_oom);
    if (oom) *oom = local_oom;
    if (slot < 0) return -1;
    req.kv_slot = slot;
    if (req.prefill_target == 0) req.prefill_target = req.prompt_tokens;
    req.state = (req.computed_tokens >= req.prefill_target)
                    ? RequestState::Decode
                    : RequestState::Prefill;
    req.admitted_at_ms = now_ms;
    req.queued_at_ms = now_ms;
    return slot;
}

bool BatchScheduler::admit_locked(int64_t now_ms, StepPlan& plan) {
    bool admitted_any = false;
    while (active_.size() < config_.max_running_requests) {
        std::vector<uint64_t> ordered = queue_.ordered_ids(now_ms, config_);
        if (ordered.empty()) break;
        const uint64_t candidate_id = ordered.front();
        Request* qptr = queue_.find(candidate_id);
        if (!qptr) break;
        const int64_t candidate_key =
            effective_priority(*qptr, now_ms, config_);

        if (pool_.free_slots() == 0) {
            if (!config_.enable_preemption ||
                config_.preempt_mode == PreemptMode::Reject)
                break;
            std::set<uint64_t> exclude;
            if (!preempt_victim_locked(now_ms, candidate_id, exclude,
                                       candidate_key, true, plan))
                break;
            continue;
        }

        Request req;
        if (!queue_.pop(candidate_id, req)) break;
        if (now_ms > req.queued_at_ms) {
            req.waiting_ms_accum +=
                static_cast<uint64_t>(now_ms - req.queued_at_ms);
        }

        // Prefer restoring a swap snapshot when one exists.
        bool got_slot = false;
        if (swap_snapshots_.find(req.id) != swap_snapshots_.end()) {
            const int slot = try_restore_swap_locked(req, now_ms, use_seq_++);
            if (slot >= 0) got_slot = true;
        }
        if (!got_slot) {
            // If a swap restore failed, recompute from the full context.
            if (req.computed_tokens != 0 && req.state == RequestState::Preempted &&
                req.resumed_from_swap == false) {
                // Defensive: recompute preemption always resets computed_tokens.
                if (req.kv_slot == -1) req.computed_tokens = 0;
            }
            bool oom = false;
            const int slot =
                acquire_slot_for_request_locked(req, now_ms, use_seq_++, &oom);
            if (slot < 0) {
                // Try to preempt a lower-priority active request and retry.
                bool preempted = false;
                if (config_.enable_preemption &&
                    config_.preempt_mode != PreemptMode::Reject) {
                    std::set<uint64_t> exclude;
                    preempted = preempt_victim_locked(
                        now_ms, req.id, exclude, candidate_key, true, plan);
                }
                req.queued_at_ms = now_ms;
                req.cancel_requested = false;
                std::string push_error;
                queue_.push(req, &push_error);
                if (!preempted) break;
                continue;
            }
            got_slot = true;
        }

        req.admission_count++;
        req.queued_at_ms = now_ms;
        active_.emplace(req.id, req);
        ++stats_.admitted;
        stats_.per_class_admitted[priority_index(req.priority)]++;
        plan.admitted_ids.push_back(req.id);
        admitted_any = true;
    }
    return admitted_any;
}

// ---- Step planning ---------------------------------------------------------

StepPlan BatchScheduler::make_step(int64_t now_ms) {
    std::lock_guard<std::mutex> lock(mutex_);
    StepPlan plan;
    if (in_flight_) return plan;  // valid == false: commit previous plan first
    plan.valid = true;
    plan.step_index = next_step_index_++;
    plan.now_ms = now_ms;
    ++stats_.steps;

    // Global generated-token budget can end the whole batch deterministically.
    if (config_.total_token_budget > 0 &&
        stats_.generated_tokens >= config_.total_token_budget) {
        std::vector<Request> waiting = queue_.snapshot();
        for (const Request& w : waiting) {
            Request req;
            if (!queue_.pop(w.id, req)) continue;
            finish_locked(req, FinishReason::TokenBudget, now_ms,
                          "global token budget exhausted", &plan.finished_ids,
                          nullptr);
        }
        std::vector<uint64_t> active_ids;
        for (const auto& kv : active_) active_ids.push_back(kv.first);
        for (uint64_t id : active_ids) {
            auto it = active_.find(id);
            if (it == active_.end()) continue;
            Request req = it->second;
            finish_locked(req, FinishReason::TokenBudget, now_ms,
                          "global token budget exhausted", &plan.finished_ids,
                          nullptr);
        }
        ++stats_.empty_batches;
        pending_plan_ = plan;
        in_flight_ = false;
        return plan;
    }

    // Expire waiting requests by deadline/timeout.
    std::vector<Request> expired = queue_.collect_expired(now_ms, config_);
    for (const Request& r : expired) {
        const bool deadline =
            config_.enforce_deadlines && deadline_expired(r, now_ms);
        finish_locked(r, deadline ? FinishReason::Deadline
                                  : FinishReason::Timeout,
                      now_ms, deadline ? "deadline exceeded" : "timeout",
                      &plan.finished_ids, nullptr);
    }

    // Expire active requests by deadline/timeout.
    {
        std::vector<uint64_t> active_ids;
        for (const auto& kv : active_) active_ids.push_back(kv.first);
        for (uint64_t id : active_ids) {
            auto it = active_.find(id);
            if (it == active_.end()) continue;
            const Request& r = it->second;
            const bool dl = config_.enforce_deadlines && deadline_expired(r, now_ms);
            const bool to = config_.enforce_timeouts && timeout_expired(r, now_ms);
            if (dl || to) {
                Request copy = r;
                finish_locked(copy,
                              dl ? FinishReason::Deadline : FinishReason::Timeout,
                              now_ms, dl ? "deadline exceeded" : "timeout",
                              &plan.finished_ids, nullptr);
            }
        }
    }

    // Admit as many waiting requests as slots / running limit allow.
    admit_locked(now_ms, plan);

    // Order active candidates deterministically.
    std::vector<ActiveSortEntry> order;
    order.reserve(active_.size());
    for (const auto& kv : active_) {
        const Request& r = kv.second;
        ActiveSortEntry e;
        e.priority = effective_priority(r, now_ms, config_);
        e.state_rank = phase_rank(r.state, config_.decode_first_within_priority);
        e.arrival_seq = r.arrival_seq;
        e.id = r.id;
        order.push_back(e);
    }
    std::sort(order.begin(), order.end(), active_sort_less);

    const uint64_t capacity_tokens =
        static_cast<uint64_t>(config_.kv_slots) *
        config_.kv_tokens_per_slot;
    uint64_t watermark_tokens = capacity_tokens;
    if (config_.enable_kv_watermark && capacity_tokens > 0) {
        const double wm = static_cast<double>(capacity_tokens) *
                          config_.kv_watermark;
        watermark_tokens = wm >= 1.0 ? static_cast<uint64_t>(std::floor(wm)) : 1;
    }

    std::set<uint64_t> exclude_ids(plan.admitted_ids.begin(),
                                   plan.admitted_ids.end());

    for (const ActiveSortEntry& oe : order) {
        if (plan.entries.size() >= config_.max_batch_size) break;
        if (plan.total_compute_tokens >= config_.max_batched_tokens) break;
        auto it = active_.find(oe.id);
        if (it == active_.end()) continue;

        Request& r = it->second;
        if (r.state != RequestState::Prefill &&
            r.state != RequestState::Decode) {
            continue;
        }
        if (r.state == RequestState::Prefill &&
            r.computed_tokens >= r.prefill_target) {
            r.state = RequestState::Decode;
        }

        if (r.generated_tokens >= r.token_budget ||
            r.generated_tokens >= r.max_new_tokens) {
            Request copy = r;
            finish_locked(copy, FinishReason::TokenBudget, now_ms, "",
                          &plan.finished_ids, nullptr);
            continue;
        }
        if (r.state == RequestState::Decode &&
            r.computed_tokens >= r.max_context_tokens) {
            Request copy = r;
            finish_locked(copy, FinishReason::ContextLimit, now_ms,
                          "context limit reached", &plan.finished_ids, nullptr);
            continue;
        }

        const uint64_t output_remaining =
            std::min<uint64_t>(r.token_budget, r.max_new_tokens) >
                    r.generated_tokens
                ? std::min<uint64_t>(r.token_budget, r.max_new_tokens) -
                      r.generated_tokens
                : 0;
        if (output_remaining == 0) {
            Request copy = r;
            finish_locked(copy, FinishReason::TokenBudget, now_ms, "",
                          &plan.finished_ids, nullptr);
            continue;
        }

        const BatchPhase phase =
            r.state == RequestState::Prefill ? BatchPhase::Prefill
                                             : BatchPhase::Decode;
        const uint64_t max_ctx_rem =
            r.max_context_tokens > r.computed_tokens
                ? r.max_context_tokens - r.computed_tokens
                : 0;
        if (max_ctx_rem == 0) {
            Request copy = r;
            finish_locked(copy, FinishReason::ContextLimit, now_ms,
                          "context limit reached", &plan.finished_ids, nullptr);
            continue;
        }

        const bool allow_chunk =
            config_.enable_chunked_prefill &&
            (r.allow_chunked_prefill || r.generated_tokens > 0 ||
             r.preemptions > 0);

        uint64_t base_chunk = 0;
        bool skip_candidate = false;
        if (phase == BatchPhase::Prefill) {
            const uint64_t remaining = r.prefill_target - r.computed_tokens;
            base_chunk = remaining;
            if (allow_chunk) {
                base_chunk =
                    std::min<uint64_t>(base_chunk,
                                       config_.max_prefill_chunk_tokens);
            } else if (base_chunk >
                       config_.max_batched_tokens - plan.total_compute_tokens) {
                skip_candidate = true;
            }
        } else {
            base_chunk = std::min<uint64_t>(
                config_.max_decode_tokens_per_request, output_remaining);
        }
        if (skip_candidate || base_chunk == 0) continue;

        const int64_t key = effective_priority(r, now_ms, config_);
        const uint64_t old_computed = r.computed_tokens;
        const uint64_t context_tokens = r.prompt_tokens + r.generated_tokens;
        bool accepted = false;

        while (!accepted) {
            uint64_t chunk = base_chunk;
            const uint64_t token_room =
                config_.max_batched_tokens - plan.total_compute_tokens;
            chunk = std::min<uint64_t>(chunk, token_room);
            chunk = std::min<uint64_t>(chunk, max_ctx_rem);
            if (phase == BatchPhase::Decode)
                chunk = std::min<uint64_t>(chunk, output_remaining);
            if (chunk > static_cast<uint64_t>(
                            std::numeric_limits<uint32_t>::max())) {
                chunk = std::numeric_limits<uint32_t>::max();
            }
            if (chunk == 0) break;

            const uint64_t new_kv = r.computed_tokens + chunk;
            if (new_kv > r.max_context_tokens ||
                new_kv > pool_.max_tokens_per_slot())
                break;

            const uint64_t projected = pool_.resident_tokens() + chunk;
            if (projected > watermark_tokens) {
                bool preempted = false;
                if (r.id != 0) {
                    exclude_ids.insert(r.id);
                    preempted = preempt_victim_locked(
                        now_ms, r.id, exclude_ids, key, true, plan);
                }
                if (preempted) continue;
                if (allow_chunk && chunk > 1) {
                    const uint64_t avail =
                        watermark_tokens > pool_.resident_tokens()
                            ? watermark_tokens - pool_.resident_tokens()
                            : 0;
                    if (avail == 0) break;
                    base_chunk = std::min<uint64_t>(base_chunk, avail);
                    if (base_chunk == 0) break;
                    continue;
                }
                break;
            }

            if (!pool_.grow(r.kv_slot, new_kv)) break;
            if (!pool_.note_token_append(r.kv_slot, new_kv)) break;

            BatchEntry entry;
            entry.request_id = r.id;
            entry.arrival_seq = r.arrival_seq;
            entry.client_id = r.client_id;
            entry.priority = r.priority;
            entry.priority_key = key;
            entry.phase = phase;
            entry.kv_slot = r.kv_slot;
            entry.token_start = old_computed;
            entry.token_count = static_cast<uint32_t>(chunk);
            entry.kv_tokens_before = old_computed;
            entry.kv_tokens_after = new_kv;
            entry.attention_read_tokens = new_kv;
            entry.context_tokens = context_tokens;

            if (phase == BatchPhase::Prefill) {
                const bool completes = (new_kv >= r.prefill_target);
                entry.prefill_complete = completes;
                entry.produces_token = completes && output_remaining > 0;
                entry.planned_output_tokens = entry.produces_token ? 1u : 0u;
                r.computed_tokens = new_kv;
                r.prefill_tokens_computed += chunk;
                plan.prefill_tokens += static_cast<uint32_t>(chunk);
            } else {
                entry.prefill_complete = true;
                entry.produces_token = true;
                entry.planned_output_tokens =
                    static_cast<uint32_t>(chunk);
                r.computed_tokens = new_kv;
                plan.decode_tokens += static_cast<uint32_t>(chunk);
            }
            plan.total_compute_tokens += static_cast<uint32_t>(chunk);
            plan.planned_output_tokens += entry.planned_output_tokens;
            plan.entries.push_back(entry);
            exclude_ids.insert(r.id);
            accepted = true;
        }
        (void)accepted;
    }

    if (!plan.entries.empty()) {
        ++stats_.batches;
        if (stats_.batches == 1) {
            stats_.first_step_ms = now_ms;
        }
        stats_.last_step_ms = now_ms;
        stats_.total_batched_tokens += plan.total_compute_tokens;
        if (plan.total_compute_tokens > stats_.max_batched_tokens)
            stats_.max_batched_tokens = plan.total_compute_tokens;
        if (plan.entries.size() > stats_.max_batch_entries)
            stats_.max_batch_entries = plan.entries.size();
        if (pool_.resident_tokens() > stats_.max_resident_kv_tokens)
            stats_.max_resident_kv_tokens = pool_.resident_tokens();
        stats_.prefill_compute_tokens += plan.prefill_tokens;
        stats_.decode_compute_tokens += plan.decode_tokens;
        update_model_accounting_locked(plan);
    } else {
        ++stats_.empty_batches;
    }

    pending_plan_ = plan;
    in_flight_ = plan.has_work();
    return plan;
}

// ---- Commit ----------------------------------------------------------------

CommitReport BatchScheduler::commit_step(const StepExecution& execution) {
    std::lock_guard<std::mutex> lock(mutex_);
    CommitReport report;
    if (!in_flight_) {
        if (pending_plan_.valid && !pending_plan_.has_work()) {
            report.ok = true;
            report.step_index = pending_plan_.step_index;
            pending_plan_ = StepPlan{};
            return report;
        }
        report.ok = false;
        report.error = "no in-flight plan to commit";
        return report;
    }

    StepPlan plan = pending_plan_;
    int64_t now_ms = execution.now_ms;
    if (now_ms == 0 && plan.now_ms != 0) now_ms = plan.now_ms;

    std::map<uint64_t, const EntryOutcome*> outcome_map;
    for (const EntryOutcome& oc : execution.outcomes) {
        outcome_map.emplace(oc.request_id, &oc);
    }

    for (const BatchEntry& entry : plan.entries) {
        if (entry.phase == BatchPhase::Prefill)
            report.prefill_compute_tokens += entry.token_count;
        else
            report.decode_compute_tokens += entry.token_count;

        auto it = active_.find(entry.request_id);
        if (it == active_.end()) continue;
        Request& req = it->second;

        if (req.cancel_requested || cancel_pending_.count(req.id) != 0) {
            Request copy = req;
            finish_locked(copy, FinishReason::Cancelled, now_ms, "cancelled",
                          nullptr, &report);
            continue;
        }

        const EntryOutcome* oc = nullptr;
        auto oit = outcome_map.find(entry.request_id);
        if (oit != outcome_map.end()) oc = oit->second;

        if (oc && oc->error) {
            Request copy = req;
            const std::string msg =
                oc->error_message.empty() ? "engine error" : oc->error_message;
            finish_locked(copy, FinishReason::Error, now_ms, msg, nullptr,
                          &report);
            continue;
        }

        uint64_t produced = oc ? static_cast<uint64_t>(oc->produced_tokens)
                               : static_cast<uint64_t>(entry.planned_output_tokens);
        const uint64_t effective_cap =
            std::min<uint64_t>(req.token_budget, req.max_new_tokens);
        const uint64_t remaining =
            effective_cap > req.generated_tokens
                ? effective_cap - req.generated_tokens
                : 0;
        produced = std::min<uint64_t>(produced, remaining);
        if (config_.total_token_budget > 0) {
            const uint64_t global_remaining =
                stats_.generated_tokens < config_.total_token_budget
                    ? config_.total_token_budget - stats_.generated_tokens
                    : 0;
            produced = std::min<uint64_t>(produced, global_remaining);
        }

        if (produced > 0) {
            if (req.first_token_ms == 0) {
                req.first_token_ms = now_ms;
                const uint64_t ttft =
                    now_ms >= req.arrival_ms
                        ? static_cast<uint64_t>(now_ms - req.arrival_ms)
                        : 0;
                stats_.total_ttft_ms += ttft;
                ttft_samples_ms_.push_back(ttft);
            } else {
                const uint64_t gap =
                    now_ms >= req.last_token_ms
                        ? static_cast<uint64_t>(now_ms - req.last_token_ms)
                        : 0;
                stats_.total_inter_token_ms += gap;
                inter_token_samples_ms_.push_back(gap);
            }
            req.last_token_ms = now_ms;
            req.generated_tokens += produced;
            stats_.generated_tokens += produced;
            stats_.per_class_generated[priority_index(req.priority)] += produced;
            if (entry.phase == BatchPhase::Prefill)
                stats_.prefill_generated_tokens += produced;
            else
                stats_.decode_generated_tokens += produced;
            report.generated_tokens += produced;
        }

        if (entry.phase == BatchPhase::Prefill && entry.prefill_complete &&
            req.state == RequestState::Prefill) {
            req.state = RequestState::Decode;
        }

        FinishReason reason = FinishReason::None;
        if (oc && oc->finished) {
            reason = oc->finish_reason != FinishReason::None
                         ? oc->finish_reason
                         : FinishReason::Completed;
        } else if (req.generated_tokens >=
                   std::min<uint64_t>(req.token_budget, req.max_new_tokens)) {
            reason = FinishReason::TokenBudget;
        } else if (req.computed_tokens >= req.max_context_tokens &&
                   req.generated_tokens > 0) {
            reason = FinishReason::ContextLimit;
        }

        if (reason != FinishReason::None) {
            Request copy = req;
            finish_locked(copy, reason, now_ms, "", nullptr, &report);
        }
    }

    if (stats_.batches > 0 && now_ms >= stats_.last_step_ms) {
        stats_.last_step_ms = now_ms;
    }

    pending_plan_ = StepPlan{};
    in_flight_ = false;
    report.ok = true;
    report.step_index = plan.step_index;
    if (!report.error.empty()) report.ok = false;
    return report;
}

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
