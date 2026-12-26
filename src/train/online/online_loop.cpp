#include "online_loop.hpp"

#include <algorithm>
#include <cmath>
#include <exception>
#include <limits>
#include <set>
#include <utility>
#include <vector>

namespace qwan::train::online {

namespace {

constexpr uint32_t kSessionVersion = 1;
constexpr uint32_t kSessionEnvelopeVersion = 1;
constexpr char kSessionMagic[4] = {'Q', 'W', 'S', 'E'};

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }
bool finite_d(double v) { return std::isfinite(v) != 0; }

bool validate_params(const std::vector<Parameter>& params, std::string* error) {
    if (params.empty()) {
        if (error) {
            *error = "online: parameter list must be non-empty";
        }
        return false;
    }
    std::set<std::string> names;
    for (const auto& p : params) {
        if (p.name.empty()) {
            if (error) {
                *error = "online: parameter name must be non-empty";
            }
            return false;
        }
        if (!names.insert(p.name).second) {
            if (error) {
                *error = "online: duplicate parameter name: " + p.name;
            }
            return false;
        }
        if (p.values.empty()) {
            if (error) {
                *error = "online: parameter values must be non-empty: " + p.name;
            }
            return false;
        }
        for (float v : p.values) {
            if (!finite_f(v)) {
                if (error) {
                    *error = "online: non-finite parameter value: " + p.name;
                }
                return false;
            }
        }
        if (!p.grad.empty() && p.grad.size() != p.values.size()) {
            if (error) {
                *error = "online: gradient size mismatch for: " + p.name;
            }
            return false;
        }
    }
    return true;
}

const Parameter* find_param_by_name(const std::vector<Parameter>& params,
                                    const std::string& name) {
    for (const auto& p : params) {
        if (p.name == name) {
            return &p;
        }
    }
    return nullptr;
}

bool snapshot_matches_params(const WeightSnapshot& snap,
                             const std::vector<Parameter>& params,
                             std::string* error) {
    if (snap.parameters.size() != params.size()) {
        if (error) {
            *error = "online: snapshot parameter count mismatch";
        }
        return false;
    }
    for (const auto& sp : snap.parameters) {
        const Parameter* p = find_param_by_name(params, sp.name);
        if (!p) {
            if (error) {
                *error = "online: live parameter missing from snapshot: " + sp.name;
            }
            return false;
        }
        if (p->values.size() != sp.values.size()) {
            if (error) {
                *error = "online: snapshot parameter size mismatch: " + sp.name;
            }
            return false;
        }
    }
    return true;
}

uint64_t mix_seed(uint64_t a, uint64_t b) { return SplitMix64::mix(a, b); }

}  // namespace

OnlineLearner::OnlineLearner(OnlineConfig config, OnlineHooks hooks,
                             std::vector<Parameter>& parameters)
    : cfg_(std::move(config)), hooks_(std::move(hooks)), params_(&parameters) {
    lora_seed_ = mix_seed(cfg_.seed, 0x6C6F7261ULL);
    std::string err;
    if (!validate_online_config(cfg_, &err)) {
        ok_ = false;
        init_error_ = err;
        return;
    }
    if (!validate_params(parameters, &err)) {
        ok_ = false;
        init_error_ = err;
        return;
    }
    try {
        optimizer_.set_config(cfg_.optimizer);
        lora_.set_config(cfg_.lora);
        lora_.reseed(lora_seed_);
        plasticity_.set_config(cfg_.plasticity);
        plasticity_.set_schedule(cfg_.schedule);
        plasticity_.reset(0);
        replay_.set_config(cfg_.replay);
        replay_.reseed(cfg_.seed);
        fisher_.set_config(cfg_.fisher);
        fisher_.anchor(parameters);
        snapshots_.set_config(cfg_.snapshot);
        drift_.set_config(cfg_.drift);
        conflict_.set_config(cfg_.drift);
        distiller_.set_config(
            DistillationConfig{cfg_.distillation_weight, cfg_.distillation_temperature});
        budget_.set_config(cfg_.budget);
        budget_.reset();
    } catch (const std::exception& ex) {
        ok_ = false;
        init_error_ = std::string("online: configuration rejected: ") + ex.what();
        return;
    }
    ok_ = true;
    init_error_.clear();
}

bool OnlineLearner::set_fail(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
    return false;
}

bool OnlineLearner::require_ok(std::string* error) const {
    if (ok_) {
        return true;
    }
    return set_fail(error, init_error_.empty() ? "online: learner not initialized"
                                               : init_error_);
}

bool OnlineLearner::notify_budget(BudgetStatus status, StepReport* report,
                                  std::string* error) {
    if (report) {
        report->skipped_budget = true;
        report->budget_status = status;
        report->active_version = snapshots_.active_version();
    }
    emit_budget(status);
    return set_fail(error, std::string("online: budget exhausted (") +
                               BudgetAccountant::status_name(status) + ")");
}

uint64_t OnlineLearner::replay_memory_estimate() const {
    uint64_t bytes = static_cast<uint64_t>(replay_.size()) *
                     static_cast<uint64_t>(sizeof(ReplayEntry) + 32);
    for (const auto& e : replay_.entries()) {
        bytes += static_cast<uint64_t>(e.example.input.size() + e.example.target.size()) *
                 4ULL;
    }
    return bytes;
}

uint64_t OnlineLearner::total_memory_estimate() const {
    return replay_memory_estimate() + snapshots_.total_bytes();
}

uint64_t OnlineLearner::snapshot_size_estimate(
    const std::string& label,
    const std::map<std::string, std::string>& metadata) const {
    // Mirrors WeightSnapshot serialization exactly: fixed header fields,
    // label, metadata map, parameter names/values, checksum and byte_size.
    uint64_t bytes = 4 + 8 + 8 + label.size() + 4 + 1 + 1;
    bytes += 8;
    for (const auto& kv : metadata) {
        bytes += 8 + kv.first.size() + 8 + kv.second.size();
    }
    bytes += 8;
    for (const auto& p : *params_) {
        bytes += 8 + p.name.size();
        bytes += 8 + static_cast<uint64_t>(p.values.size()) * 4ULL;
    }
    bytes += 4 + 8;
    return bytes;
}

uint64_t OnlineLearner::snapshot_size_estimate() const {
    return snapshot_size_estimate(std::string(), std::map<std::string, std::string>());
}

uint64_t OnlineLearner::estimate_update_elements() const {
    if (!cfg_.enable_lora) {
        uint64_t total = 0;
        for (const auto& p : *params_) {
            total += static_cast<uint64_t>(p.values.size());
        }
        return total;
    }
    std::set<std::string> selected;
    if (cfg_.lora.target_params.empty()) {
        for (const auto& p : *params_) {
            selected.insert(p.name);
        }
    } else {
        for (const auto& name : cfg_.lora.target_params) {
            selected.insert(name);
        }
    }
    uint64_t total = 0;
    for (const auto& p : *params_) {
        if (selected.find(p.name) == selected.end()) {
            continue;
        }
        uint64_t rows = p.values.size();
        uint64_t cols = 1;
        const auto sit = cfg_.lora.shapes.find(p.name);
        if (sit != cfg_.lora.shapes.end()) {
            rows = sit->second.first;
            cols = sit->second.second;
        }
        const uint64_t rank = std::min<uint64_t>(
            static_cast<uint64_t>(cfg_.lora.rank), std::min(rows, cols));
        total += rank * (rows + cols);
    }
    return total;
}

uint64_t OnlineLearner::active_lora_update_elements() const {
    const LoRAAdapter* a = lora_.adapter(lora_.active_task());
    if (!a) {
        return 0;
    }
    uint64_t total = 0;
    for (const auto& t : a->targets) {
        total += t.rank * (t.rows + t.cols);
    }
    return total;
}

void OnlineLearner::refresh_memory_budget() {
    budget_.record_memory(total_memory_estimate());
}

void OnlineLearner::emit_step(const StepReport& report) {
    if (hooks_.on_step) {
        try {
            hooks_.on_step(report);
        } catch (...) {
        }
    }
}

void OnlineLearner::emit_rollback(const RollbackEvent& event) {
    if (hooks_.on_rollback) {
        try {
            hooks_.on_rollback(event);
        } catch (...) {
        }
    }
}

void OnlineLearner::emit_drift(const DriftSignal& signal) {
    if (hooks_.on_drift) {
        try {
            hooks_.on_drift(signal);
        } catch (...) {
        }
    }
}

void OnlineLearner::emit_conflict(const ConflictSignal& signal) {
    if (hooks_.on_conflict) {
        try {
            hooks_.on_conflict(signal);
        } catch (...) {
        }
    }
}

void OnlineLearner::emit_snapshot(const WeightSnapshot& snapshot) {
    if (hooks_.on_snapshot) {
        try {
            hooks_.on_snapshot(snapshot);
        } catch (...) {
        }
    }
}

void OnlineLearner::emit_budget(BudgetStatus status) {
    if (hooks_.on_budget_exhausted) {
        try {
            hooks_.on_budget_exhausted(status);
        } catch (...) {
        }
    }
}

bool OnlineLearner::validate_batch(const std::vector<OnlineExample>& batch,
                                   std::size_t& dim, std::string* error) const {
    if (batch.empty()) {
        return set_fail(error, "online: empty batch");
    }
    dim = batch.front().target.size();
    if (dim == 0) {
        return set_fail(error, "online: empty target dimension");
    }
    for (const auto& ex : batch) {
        std::string ex_err;
        if (!validate_online_example(ex, &ex_err)) {
            return set_fail(error, ex_err);
        }
        if (ex.target.size() != dim) {
            return set_fail(error, "online: mismatched target dimensions in batch");
        }
    }
    return true;
}

bool OnlineLearner::forward_batch(const std::vector<OnlineExample>& batch,
                                  std::size_t dim, std::vector<float>& logits,
                                  std::string* error) {
    if (!hooks_.forward) {
        return set_fail(error, "online: forward hook is not set");
    }
    std::string herr;
    logits.clear();
    if (!hooks_.forward(batch, *params_, logits, &herr)) {
        return set_fail(error, herr.empty() ? "online: forward hook failed"
                                            : "online: forward: " + herr);
    }
    if (logits.size() != batch.size() * dim) {
        return set_fail(error, "online: forward returned logits with wrong shape");
    }
    for (float v : logits) {
        if (!finite_f(v)) {
            return set_fail(error, "online: forward returned non-finite logits");
        }
    }
    return true;
}

bool OnlineLearner::ensure_teacher_anchors(const std::vector<OnlineExample>& batch,
                                           const std::vector<float>& logits,
                                           std::size_t dim, std::string* error) {
    for (std::size_t i = 0; i < batch.size(); ++i) {
        const OnlineExample& ex = batch[i];
        // Anchors are detached once captured; explicit capture_teacher_logits()
        // is the way to refresh them. This keeps self-distillation targets
        // stable across adaptation steps.
        if (distiller_.has_anchor(ex.id)) {
            continue;
        }
        if (hooks_.distillation.teacher_forward) {
            std::vector<float> teacher;
            std::string herr;
            if (!hooks_.distillation.teacher_forward(ex, teacher, &herr)) {
                return set_fail(error, herr.empty()
                                           ? "online: teacher_forward hook failed"
                                           : "online: teacher_forward: " + herr);
            }
            if (teacher.size() != dim) {
                return set_fail(error, "online: teacher_forward logits shape mismatch");
            }
            for (float v : teacher) {
                if (!finite_f(v)) {
                    return set_fail(error, "online: teacher_forward returned non-finite logits");
                }
            }
            if (!distiller_.capture(ex.id, teacher)) {
                return set_fail(error, "online: failed to capture teacher logits");
            }
        } else {
            std::vector<float> row(logits.begin() +
                                       static_cast<std::ptrdiff_t>(i * dim),
                                   logits.begin() +
                                       static_cast<std::ptrdiff_t>((i + 1) * dim));
            if (!distiller_.capture(ex.id, row)) {
                return set_fail(error, "online: failed to capture self teacher logits");
            }
        }
    }
    return true;
}

bool OnlineLearner::compute_distill_grad(const std::vector<OnlineExample>& batch,
                                         const std::vector<float>& logits,
                                         std::size_t dim,
                                         std::vector<float>& grad_logits,
                                         double& distill_loss, std::string* error) {
    distill_loss = 0.0;
    double weight_sum = 0.0;
    for (const auto& ex : batch) {
        weight_sum += static_cast<double>(ex.weight);
    }
    if (!(weight_sum > 0.0) || !finite_d(weight_sum)) {
        return set_fail(error, "online: invalid batch weight sum for distillation");
    }
    if (grad_logits.size() != batch.size() * dim) {
        grad_logits.assign(batch.size() * dim, 0.0f);
    }
    for (std::size_t i = 0; i < batch.size(); ++i) {
        const OnlineExample& ex = batch[i];
        const std::vector<float>* anchor = distiller_.anchor(ex.id);
        if (!anchor) {
            return set_fail(error, "online: missing distillation anchor");
        }
        std::vector<float> student(logits.begin() +
                                       static_cast<std::ptrdiff_t>(i * dim),
                                   logits.begin() +
                                       static_cast<std::ptrdiff_t>((i + 1) * dim));
        std::vector<float> grad_row;
        double loss_i = 0.0;
        if (hooks_.distillation.custom_objective) {
            std::string herr;
            if (!hooks_.distillation.custom_objective(ex, *anchor, student, grad_row,
                                                      &loss_i, &herr)) {
                return set_fail(error, herr.empty()
                                           ? "online: distillation objective hook failed"
                                           : "online: distillation: " + herr);
            }
            if (grad_row.size() != dim || !finite_d(loss_i)) {
                return set_fail(error, "online: distillation hook returned invalid output");
            }
            for (float g : grad_row) {
                if (!finite_f(g)) {
                    return set_fail(error, "online: distillation hook returned non-finite gradient");
                }
            }
        } else {
            std::string herr;
            if (!distiller_.compute_grad_from_anchor(*anchor, student, grad_row, &loss_i,
                                                     &herr)) {
                return set_fail(error, herr.empty() ? "online: distillation failed" : herr);
            }
        }
        const double scale = static_cast<double>(ex.weight) / weight_sum;
        const double scaled_loss = scale * loss_i;
        if (!finite_d(scaled_loss)) {
            return set_fail(error, "online: non-finite distillation loss");
        }
        distill_loss += scaled_loss;
        float* grow = grad_logits.data() + i * dim;
        for (std::size_t d = 0; d < dim; ++d) {
            const double g = static_cast<double>(grow[d]) +
                             scale * static_cast<double>(grad_row[d]);
            if (!finite_d(g)) {
                return set_fail(error, "online: non-finite distillation gradient");
            }
            grow[d] = static_cast<float>(g);
        }
    }
    return true;
}

bool OnlineLearner::observe(const OnlineExample& example, std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    std::string verr;
    if (!validate_online_example(example, &verr)) {
        return set_fail(error, verr);
    }
    const uint64_t tokens = static_cast<uint64_t>(example.input.size() +
                                                  example.target.size());
    if (!budget_.can_add_example(tokens)) {
        BudgetStatus st = BudgetStatus::TokenLimit;
        if (cfg_.budget.max_examples_seen != 0 &&
            budget_.usage().examples_seen >= cfg_.budget.max_examples_seen) {
            st = BudgetStatus::ExampleLimit;
        }
        return notify_budget(st, nullptr, error);
    }
    if (cfg_.add_to_replay && cfg_.budget.max_memory_bytes != 0) {
        const uint64_t projected =
            total_memory_estimate() + sizeof(ReplayEntry) + 32 +
            static_cast<uint64_t>(example.input.size() + example.target.size()) * 4ULL;
        if (!budget_.can_use_memory(projected)) {
            return notify_budget(BudgetStatus::MemoryLimit, nullptr, error);
        }
    }
    OnlineExample ex = example;
    if (ex.id == 0) {
        ex.id = next_example_id_++;
    } else if (ex.id >= next_example_id_) {
        next_example_id_ = ex.id + 1;
    }
    if (ex.seen_count < std::numeric_limits<uint32_t>::max()) {
        ex.seen_count += 1;
    }
    budget_.record_example(tokens);
    if (cfg_.add_to_replay) {
        replay_.add(ex, -1.0);
    }
    refresh_memory_budget();
    if (budget_.status() != BudgetStatus::Ok) {
        const BudgetStatus st = budget_.status();
        emit_budget(st);
    }
    return true;
}

bool OnlineLearner::stream_step(const OnlineExample& example, StepReport* report,
                                std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    OnlineExample ex = example;
    if (ex.id == 0) {
        ex.id = next_example_id_;
    }
    if (!observe(ex, error)) {
        return false;
    }
    return adapt_step(std::vector<OnlineExample>{ex}, report, error);
}

bool OnlineLearner::adapt_step(const std::vector<OnlineExample>& new_examples,
                               StepReport* report, std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    std::vector<OnlineExample> new_copy = new_examples;
    for (auto& ex : new_copy) {
        std::string verr;
        if (!validate_online_example(ex, &verr)) {
            return set_fail(error, verr);
        }
        if (ex.id == 0) {
            ex.id = next_example_id_++;
        } else if (ex.id >= next_example_id_) {
            next_example_id_ = ex.id + 1;
        }
    }
    // New examples must share a target dimension.
    std::size_t dim = 0;
    if (!new_copy.empty()) {
        dim = new_copy.front().target.size();
        for (const auto& ex : new_copy) {
            if (ex.target.size() != dim) {
                return set_fail(error, "online: mismatched target dimensions in new examples");
            }
        }
    }

    if (!budget_.can_step()) {
        return notify_budget(BudgetStatus::StepLimit, report, error);
    }
    const uint64_t update_estimate = estimate_update_elements();
    if (!budget_.can_spend_param_updates(update_estimate)) {
        return notify_budget(BudgetStatus::ParamUpdateLimit, report, error);
    }

    // Replay sampling, clamped by the replay-draw budget.
    std::vector<OnlineExample> replay_used;
    std::vector<std::pair<std::size_t, uint64_t>> replay_positions;
    uint64_t replay_draws_performed = 0;
    if (cfg_.replay_batch_size > 0 && !replay_.empty()) {
        std::size_t allowed = cfg_.replay_batch_size;
        if (cfg_.budget.max_replay_draws != 0) {
            const uint64_t rem = budget_.remaining().replay_draws;
            if (rem < allowed) {
                allowed = static_cast<std::size_t>(rem);
            }
        }
        if (allowed > 0) {
            std::vector<ReplaySample> samples = replay_.sample(allowed, step());
            replay_draws_performed = static_cast<uint64_t>(samples.size());
            for (const auto& s : samples) {
                bool duplicate = false;
                for (const auto& ex : new_copy) {
                    if (ex.id == s.example.id) {
                        duplicate = true;
                        break;
                    }
                }
                if (duplicate) {
                    continue;
                }
                if (dim != 0 && s.example.target.size() != dim) {
                    continue;
                }
                OnlineExample ex = s.example;
                const double weighted = static_cast<double>(ex.weight) * s.weight;
                if (!finite_d(weighted) || weighted <= 0.0) {
                    continue;
                }
                ex.weight = static_cast<float>(weighted);
                std::string verr;
                if (!validate_online_example(ex, &verr)) {
                    continue;
                }
                if (dim == 0) {
                    dim = ex.target.size();
                }
                replay_used.push_back(std::move(ex));
            }
        }
    }

    std::vector<OnlineExample> batch;
    batch.reserve(new_copy.size() + replay_used.size());
    for (const auto& ex : new_copy) {
        batch.push_back(ex);
    }
    for (const auto& ex : replay_used) {
        replay_positions.push_back({batch.size(), ex.id});
        batch.push_back(ex);
    }
    if (batch.empty()) {
        return set_fail(error, "online: empty adaptation batch");
    }
    std::string verr;
    if (!validate_batch(batch, dim, &verr)) {
        return set_fail(error, verr);
    }

    const uint64_t step_index = step();
    const float lr = plasticity_.current_lr(step_index);
    if (!finite_f(lr) || lr < 0.0f) {
        return set_fail(error, "online: invalid learning rate");
    }

    // Forward pass.
    std::vector<float> logits;
    if (!forward_batch(batch, dim, logits, error)) {
        return false;
    }

    const bool use_distill = cfg_.distillation_weight > 0.0;
    if (use_distill) {
        if (!ensure_teacher_anchors(batch, logits, dim, error)) {
            return false;
        }
    }

    // Task loss + gradient.
    double task_loss = 0.0;
    std::vector<float> grad_logits;
    if (hooks_.loss_grad) {
        std::string herr;
        if (!hooks_.loss_grad(batch, logits, dim, &task_loss, grad_logits, &herr)) {
            return set_fail(error, herr.empty() ? "online: custom loss hook failed"
                                                : "online: loss: " + herr);
        }
        if (grad_logits.size() != batch.size() * dim || !finite_d(task_loss)) {
            return set_fail(error, "online: custom loss returned invalid output");
        }
        for (float g : grad_logits) {
            if (!finite_f(g)) {
                return set_fail(error, "online: custom loss returned non-finite gradient");
            }
        }
    } else {
        if (!batch_loss_and_grad(cfg_.loss, batch, logits, dim, grad_logits,
                                 &task_loss, error)) {
            return false;
        }
    }

    double distill_loss = 0.0;
    if (use_distill) {
        if (!compute_distill_grad(batch, logits, dim, grad_logits, distill_loss, error)) {
            return false;
        }
    }

    // Backward pass into fresh parameter gradients.
    for (auto& p : *params_) {
        if (!p.ensure_grad_sized()) {
            return set_fail(error, "online: gradient buffer size mismatch for: " + p.name);
        }
        std::fill(p.grad.begin(), p.grad.end(), 0.0f);
    }
    if (!hooks_.backward) {
        return set_fail(error, "online: backward hook is not set");
    }
    {
        std::string herr;
        if (!hooks_.backward(batch, grad_logits, *params_, &herr)) {
            return set_fail(error, herr.empty() ? "online: backward hook failed"
                                                : "online: backward: " + herr);
        }
    }
    double grad_norm_sq = 0.0;
    for (const auto& p : *params_) {
        if (p.grad.size() != p.values.size()) {
            return set_fail(error, "online: backward produced mismatched gradient size for: " +
                                       p.name);
        }
        for (float g : p.grad) {
            if (!finite_f(g)) {
                return set_fail(error, "online: backward produced non-finite gradient for: " +
                                           p.name);
            }
            grad_norm_sq += static_cast<double>(g) * static_cast<double>(g);
        }
    }
    const double grad_norm = std::sqrt(grad_norm_sq);
    if (!finite_d(grad_norm)) {
        return set_fail(error, "online: non-finite gradient norm");
    }

    const uint32_t active_task =
        !new_copy.empty() ? new_copy.front().task_id : batch.front().task_id;

    // Drift and conflict detection on this step.
    bool drifted = false;
    bool conflict = false;
    DriftSignal drift_signal;
    ConflictSignal conflict_signal;
    if (cfg_.enable_drift) {
        conflict_signal = conflict_.observe_params(active_task, *params_, task_loss,
                                                    step_index);
        conflict = conflict_signal.conflict;
        if (conflict) {
            emit_conflict(conflict_signal);
        }
        const std::vector<float>& feature =
            !new_copy.empty() ? new_copy.front().input : batch.front().input;
        drift_signal = drift_.evaluate(feature, task_loss, step_index);
        drifted = drift_signal.drifted;
        if (drifted) {
            emit_drift(drift_signal);
        }
    }

    // Automatic rollback on gradient conflict takes precedence over applying
    // the conflicting update.
    if (conflict && cfg_.auto_rollback_on_conflict &&
        snapshots_.active_snapshot() != nullptr) {
        const uint32_t target = snapshots_.active_version();
        std::string rerr;
        if (!snapshots_.rollback(target, *params_, &rerr)) {
            return set_fail(error, "online: automatic rollback failed: " + rerr);
        }
        optimizer_.reset_state(false);
        if (cfg_.enable_lora &&
            (lora_.adapter_count() > 0 || lora_.has_active())) {
            lora_.reset(lora_seed_);
        }
        fisher_.anchor(*params_);
        plasticity_.on_rollback(step_index);
        budget_.record_step();
        if (replay_draws_performed > 0) {
            budget_.record_replay_draws(replay_draws_performed);
        }
        refresh_memory_budget();
        RollbackEvent ev;
        ev.from_version = target;
        ev.to_version = target;
        ev.step = step_index;
        ev.reason = "auto rollback on conflict: " + conflict_signal.reason;
        ev.automatic = true;
        emit_rollback(ev);
        last_task_id_ = active_task;
        if (report) {
            *report = StepReport{};
            report->step = step();
            report->task_loss = task_loss;
            report->total_loss = task_loss + distill_loss;
            report->distill_loss = distill_loss;
            report->replay_loss = 0.0;
            report->grad_norm = grad_norm;
            report->lr = lr;
            report->drifted = drifted;
            report->conflict = conflict;
            report->rolled_back = true;
            report->rollback_version = target;
            report->new_examples = new_copy.size();
            report->replay_samples = replay_used.size();
            report->active_version = snapshots_.active_version();
            report->lora_active = false;
            report->active_task = active_task;
            report->budget_status = budget_.status();
            emit_step(*report);
        }
        return true;
    }

    // Fisher information update on task/distillation gradients, then EWC-lite
    // penalty gradient before the optimizer step.
    if (cfg_.enable_fisher) {
        fisher_.accumulate_fisher(*params_, 1.0);
    }
    double ewc_penalty = 0.0;
    if (cfg_.enable_ewc) {
        ewc_penalty = fisher_.accumulate_penalty_grad(*params_);
        if (!finite_d(ewc_penalty)) {
            return set_fail(error, "online: non-finite EWC penalty");
        }
    }

    uint64_t param_updates = 0;
    bool lora_active_after = false;
    if (cfg_.enable_lora) {
        std::string herr;
        if (!lora_.ensure_adapter(active_task, *params_, &herr)) {
            return set_fail(error, "online: lora adapter: " + herr);
        }
        if (!lora_.activate(active_task, *params_, &herr)) {
            return set_fail(error, "online: lora activate: " + herr);
        }
        if (!lora_.accumulate_gradients(active_task, *params_, lr, &herr)) {
            return set_fail(error, "online: lora update: " + herr);
        }
        LoRAManager::freeze_base_grads(*params_);
        optimizer_.set_step_count(optimizer_.step_count() + 1);
        param_updates = active_lora_update_elements();
        lora_active_after = true;
    } else {
        try {
            optimizer_.set_lr(lr);
            optimizer_.step(*params_);
        } catch (const std::exception& ex) {
            return set_fail(error, std::string("online: optimizer step failed: ") + ex.what());
        }
        for (const auto& p : *params_) {
            param_updates += static_cast<uint64_t>(p.values.size());
        }
        lora_active_after = false;
    }

    budget_.record_step();
    if (replay_draws_performed > 0) {
        budget_.record_replay_draws(replay_draws_performed);
    }
    budget_.record_param_updates(param_updates);
    last_task_id_ = active_task;

    // Per-example losses for replay priority updates and reporting.
    double replay_loss = 0.0;
    if (!replay_positions.empty()) {
        if (!hooks_.loss_grad) {
            std::vector<double> per_example;
            double dummy_loss = 0.0;
            std::string eval_err;
            if (batch_eval_loss(cfg_.loss, batch, logits, dim, &dummy_loss,
                                &per_example, &eval_err)) {
                double wsum = 0.0;
                double lsum = 0.0;
                std::vector<std::pair<uint64_t, double>> id_losses;
                id_losses.reserve(replay_positions.size());
                for (const auto& pos : replay_positions) {
                    if (pos.first >= batch.size() || pos.first >= per_example.size()) {
                        continue;
                    }
                    const double w = static_cast<double>(batch[pos.first].weight);
                    wsum += w;
                    lsum += w * per_example[pos.first];
                    id_losses.push_back({pos.second, per_example[pos.first]});
                }
                if (wsum > 0.0) {
                    replay_loss = lsum / wsum;
                }
                if (cfg_.auto_replay_update && !id_losses.empty()) {
                    replay_.update_priorities(id_losses, step());
                }
            } else if (cfg_.auto_replay_update) {
                std::vector<std::pair<uint64_t, double>> id_losses;
                for (const auto& pos : replay_positions) {
                    id_losses.push_back({pos.second, task_loss});
                }
                replay_.update_priorities(id_losses, step());
                replay_loss = task_loss;
            }
        } else {
            if (cfg_.auto_replay_update) {
                std::vector<std::pair<uint64_t, double>> id_losses;
                for (const auto& pos : replay_positions) {
                    id_losses.push_back({pos.second, task_loss});
                }
                replay_.update_priorities(id_losses, step());
            }
            replay_loss = task_loss;
        }
    }

    // Plasticity policy update for the next step.
    PlasticityFeedback fb;
    fb.loss = task_loss;
    fb.has_loss = true;
    fb.drift = drifted;
    fb.conflict = conflict;
    fb.lora_active = lora_active_after;
    fb.ewc_penalty = ewc_penalty;
    plasticity_.update(fb, step());

    if (cfg_.auto_snapshot_every_steps > 0 &&
        step() % cfg_.auto_snapshot_every_steps == 0) {
        std::string snap_err;
        const std::string label = "auto-step-" + std::to_string(step());
        create_snapshot_internal(label, true, false, {}, nullptr, &snap_err);
    }

    refresh_memory_budget();

    StepReport rep;
    rep.step = step();
    rep.task_loss = task_loss;
    rep.total_loss = task_loss + distill_loss;
    rep.replay_loss = replay_loss;
    rep.distill_loss = distill_loss;
    rep.ewc_penalty = ewc_penalty;
    rep.grad_norm = grad_norm;
    rep.lr = lr;
    rep.drifted = drifted;
    rep.conflict = conflict;
    rep.rolled_back = false;
    rep.new_examples = new_copy.size();
    rep.replay_samples = replay_used.size();
    rep.param_updates = param_updates;
    rep.active_version = snapshots_.active_version();
    rep.lora_active = lora_active_after;
    rep.active_task = active_task;
    rep.budget_status = budget_.status();
    if (report) {
        *report = rep;
    }
    emit_step(rep);
    return true;
}

bool OnlineLearner::run_stream(const std::vector<OnlineExample>& stream,
                               std::vector<StepReport>* reports,
                               std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    if (reports) {
        reports->clear();
        reports->reserve(stream.size());
    }
    for (const auto& ex : stream) {
        StepReport rep;
        if (!stream_step(ex, &rep, error)) {
            return false;
        }
        if (reports) {
            reports->push_back(rep);
        }
    }
    return true;
}

bool OnlineLearner::evaluate(const std::vector<OnlineExample>& examples,
                             double* mean_loss, std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    if (examples.empty()) {
        if (mean_loss) {
            *mean_loss = 0.0;
        }
        return true;
    }
    std::size_t dim = 0;
    for (const auto& ex : examples) {
        std::string verr;
        if (!validate_online_example(ex, &verr)) {
            return set_fail(error, verr);
        }
        if (dim == 0) {
            dim = ex.target.size();
        } else if (ex.target.size() != dim) {
            return set_fail(error, "online: mismatched target dimensions in evaluation");
        }
    }
    std::vector<float> logits;
    if (!forward_batch(examples, dim, logits, error)) {
        return false;
    }
    if (hooks_.loss_grad) {
        double loss = 0.0;
        std::vector<float> grad;
        std::string herr;
        if (!hooks_.loss_grad(examples, logits, dim, &loss, grad, &herr)) {
            return set_fail(error, herr.empty() ? "online: custom loss hook failed"
                                                : "online: loss: " + herr);
        }
        if (!finite_d(loss)) {
            return set_fail(error, "online: non-finite evaluation loss");
        }
        if (mean_loss) {
            *mean_loss = loss;
        }
        return true;
    }
    return batch_eval_loss(cfg_.loss, examples, logits, dim, mean_loss, nullptr, error);
}

bool OnlineLearner::capture_teacher_logits(const std::vector<OnlineExample>& examples,
                                           std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    if (examples.empty()) {
        return true;
    }
    std::size_t dim = 0;
    for (const auto& ex : examples) {
        std::string verr;
        if (!validate_online_example(ex, &verr)) {
            return set_fail(error, verr);
        }
        if (dim == 0) {
            dim = ex.target.size();
        } else if (ex.target.size() != dim) {
            return set_fail(error, "online: mismatched target dimensions in teacher capture");
        }
    }
    if (hooks_.distillation.teacher_forward) {
        for (const auto& ex : examples) {
            std::vector<float> teacher;
            std::string herr;
            if (!hooks_.distillation.teacher_forward(ex, teacher, &herr)) {
                return set_fail(error, herr.empty()
                                           ? "online: teacher_forward hook failed"
                                           : "online: teacher_forward: " + herr);
            }
            if (teacher.size() != dim) {
                return set_fail(error, "online: teacher_forward logits shape mismatch");
            }
            for (float v : teacher) {
                if (!finite_f(v)) {
                    return set_fail(error, "online: teacher_forward returned non-finite logits");
                }
            }
            if (!distiller_.capture(ex.id, teacher)) {
                return set_fail(error, "online: failed to capture teacher logits");
            }
        }
        return true;
    }
    std::vector<float> logits;
    if (!forward_batch(examples, dim, logits, error)) {
        return false;
    }
    if (!distiller_.capture_examples(examples, logits, dim)) {
        return set_fail(error, "online: failed to capture teacher logits");
    }
    return true;
}

bool OnlineLearner::create_snapshot_internal(
    const std::string& label, bool auto_generated, bool pinned,
    const std::map<std::string, std::string>& metadata, uint32_t* version_out,
    std::string* error) {
    if (!budget_.can_write_snapshot(snapshot_size_estimate(label, metadata))) {
        return notify_budget(BudgetStatus::SnapshotBytesLimit, nullptr, error);
    }
    const WeightSnapshot* snap = snapshots_.create(*params_, step(), label,
                                                   auto_generated, pinned, metadata, error);
    if (!snap) {
        return false;
    }
    budget_.record_snapshot_write(snap->byte_size);
    const uint64_t current = budget_.usage().snapshot_bytes_current;
    const uint64_t stored = snapshots_.total_bytes();
    if (current > stored) {
        budget_.record_snapshot_released(current - stored);
    }
    refresh_memory_budget();
    emit_snapshot(*snap);
    if (version_out) {
        *version_out = snap->version;
    }
    return true;
}

bool OnlineLearner::snapshot(const std::string& label, uint32_t* version_out,
                             std::string* error, bool pinned,
                             const std::map<std::string, std::string>& metadata) {
    if (!require_ok(error)) {
        return false;
    }
    return create_snapshot_internal(label, false, pinned, metadata, version_out, error);
}

bool OnlineLearner::rollback(uint32_t version, StepReport* report, std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    if (!snapshots_.get(version)) {
        return set_fail(error, "online: rollback version not found");
    }
    const uint32_t previous_active = snapshots_.active_version();
    const bool snapshot_pressure =
        (cfg_.snapshot.max_snapshots > 0 &&
         snapshots_.size() >= cfg_.snapshot.max_snapshots) ||
        (cfg_.snapshot.max_total_bytes > 0 &&
         snapshots_.total_bytes() +
                 snapshot_size_estimate("pre-rollback",
                                        std::map<std::string, std::string>()) >
             cfg_.snapshot.max_total_bytes);
    if (cfg_.snapshot.auto_snapshot_before_rollback && previous_active != 0 &&
        previous_active != version && !snapshot_pressure) {
        std::string ignored;
        create_snapshot_internal("pre-rollback", true, false, {}, nullptr, &ignored);
    }
    if (!snapshots_.rollback(version, *params_, error)) {
        return false;
    }
    optimizer_.reset_state(false);
    if (cfg_.enable_lora && (lora_.adapter_count() > 0 || lora_.has_active())) {
        lora_.reset(lora_seed_);
    }
    fisher_.anchor(*params_);
    plasticity_.on_rollback(step());
    refresh_memory_budget();
    RollbackEvent ev;
    ev.from_version = previous_active;
    ev.to_version = version;
    ev.step = step();
    ev.reason = "manual rollback";
    ev.automatic = false;
    emit_rollback(ev);
    if (report) {
        *report = StepReport{};
        report->step = step();
        report->rolled_back = true;
        report->rollback_version = version;
        report->active_version = snapshots_.active_version();
        report->budget_status = budget_.status();
    }
    return true;
}

bool OnlineLearner::save_checkpoint(const std::string& path,
                                    const std::string& label, std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    uint32_t version = 0;
    if (!create_snapshot_internal(label, false, true, {}, &version, error)) {
        return false;
    }
    return snapshots_.save_checkpoint(version, path, error);
}

bool OnlineLearner::load_checkpoint(const std::string& path, std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    WeightSnapshot snap;
    if (!snapshots_.load_checkpoint(path, snap, error)) {
        return false;
    }
    if (!snapshot_matches_params(snap, *params_, error)) {
        return false;
    }
    if (!snapshots_.import_snapshot(snap, error)) {
        return false;
    }
    return rollback(snap.version, nullptr, error);
}

void OnlineLearner::write_config(ByteWriter& out) const {
    out.u32(static_cast<uint32_t>(cfg_.loss));
    out.u32(cfg_.batch_size);
    out.u32(cfg_.replay_batch_size);
    out.u8(cfg_.add_to_replay ? 1 : 0);
    out.u8(cfg_.auto_replay_update ? 1 : 0);

    out.u32(static_cast<uint32_t>(cfg_.replay.strategy));
    out.u64(static_cast<uint64_t>(cfg_.replay.capacity));
    out.f64(cfg_.replay.priority_alpha);
    out.f64(cfg_.replay.priority_beta);
    out.f64(cfg_.replay.priority_eps);
    out.f64(cfg_.replay.max_priority);
    out.u8(cfg_.replay.stratify_by_task ? 1 : 0);
    out.u64(static_cast<uint64_t>(cfg_.replay.max_per_stratum));

    out.f64(cfg_.fisher.decay);
    out.f64(cfg_.fisher.ewc_lambda);
    out.f64(cfg_.fisher.eps);
    out.f64(cfg_.fisher.max_fisher);
    out.u8(cfg_.fisher.normalize ? 1 : 0);
    out.u8(cfg_.enable_fisher ? 1 : 0);
    out.u8(cfg_.enable_ewc ? 1 : 0);

    out.u8(cfg_.enable_lora ? 1 : 0);
    out.u32(cfg_.lora.rank);
    out.f32(cfg_.lora.alpha);
    out.f32(cfg_.lora.l2);
    out.f32(cfg_.lora.lr_scale);
    out.u8(cfg_.lora.isolate_base ? 1 : 0);
    out.u64(static_cast<uint64_t>(cfg_.lora.target_params.size()));
    for (const auto& name : cfg_.lora.target_params) {
        out.str(name);
    }
    out.u64(static_cast<uint64_t>(cfg_.lora.shapes.size()));
    for (const auto& kv : cfg_.lora.shapes) {
        out.str(kv.first);
        out.u64(kv.second.first);
        out.u64(kv.second.second);
    }

    out.u64(static_cast<uint64_t>(cfg_.snapshot.max_snapshots));
    out.u64(static_cast<uint64_t>(cfg_.snapshot.max_total_bytes));
    out.u8(cfg_.snapshot.auto_snapshot_before_rollback ? 1 : 0);

    out.u64(static_cast<uint64_t>(cfg_.drift.min_samples));
    out.u64(static_cast<uint64_t>(cfg_.drift.window));
    out.f64(cfg_.drift.loss_rel_threshold);
    out.f64(cfg_.drift.loss_z_threshold);
    out.f64(cfg_.drift.feature_threshold);
    out.f64(cfg_.drift.feature_l2_threshold);
    out.f64(cfg_.drift.feature_max_norm);
    out.u32(cfg_.drift.cooldown_steps);
    out.f64(cfg_.drift.conflict_cosine_threshold);
    out.f64(cfg_.drift.conflict_loss_ratio);
    out.u8(cfg_.enable_drift ? 1 : 0);

    out.u8(cfg_.plasticity.enabled ? 1 : 0);
    out.f64(cfg_.plasticity.min_lr_factor);
    out.f64(cfg_.plasticity.max_lr_factor);
    out.f64(cfg_.plasticity.drift_boost);
    out.f64(cfg_.plasticity.conflict_damp);
    out.f64(cfg_.plasticity.loss_spike_damp);
    out.f64(cfg_.plasticity.improvement_boost);
    out.f64(cfg_.plasticity.improvement_target);
    out.f64(cfg_.plasticity.return_rate);
    out.f64(cfg_.plasticity.loss_ema_decay);

    out.u64(cfg_.budget.max_steps);
    out.u64(cfg_.budget.max_examples_seen);
    out.u64(cfg_.budget.max_param_updates);
    out.u64(cfg_.budget.max_replay_draws);
    out.u64(cfg_.budget.max_tokens);
    out.u64(cfg_.budget.max_snapshot_bytes);
    out.u64(cfg_.budget.max_memory_bytes);

    out.f64(cfg_.distillation_weight);
    out.f64(cfg_.distillation_temperature);
    out.u8(cfg_.auto_rollback_on_conflict ? 1 : 0);
    out.u64(cfg_.auto_snapshot_every_steps);
    out.u64(cfg_.seed);

    const OptimizerConfig& oc = cfg_.optimizer;
    out.u32(static_cast<uint32_t>(oc.type));
    out.f32(oc.lr);
    out.f32(oc.momentum);
    out.u8(oc.nesterov ? 1 : 0);
    out.f32(oc.weight_decay);
    out.f32(oc.beta1);
    out.f32(oc.beta2);
    out.f32(oc.eps);
    out.f32(oc.max_grad_norm);
    out.f32(oc.max_grad_value);
    out.u8(oc.decouple_weight_decay ? 1 : 0);

    const LRScheduleConfig& sc = cfg_.schedule;
    out.u32(static_cast<uint32_t>(sc.type));
    out.f32(sc.base_lr);
    out.f32(sc.min_lr);
    out.u64(sc.warmup_steps);
    out.u64(sc.total_steps);
    out.u64(sc.decay_steps);
    out.f32(sc.decay_rate);
    out.f32(sc.power);
    out.f32(sc.restart_period);
    out.f32(sc.restart_mult);
    out.f32(sc.cycle_min_lr);
}

bool OnlineLearner::read_config(ByteReader& in, OnlineConfig& cfg) {
    cfg = OnlineConfig{};
    const uint32_t loss = in.u32();
    cfg.batch_size = in.u32();
    cfg.replay_batch_size = in.u32();
    cfg.add_to_replay = in.u8() != 0;
    cfg.auto_replay_update = in.u8() != 0;
    if (!in.ok() || loss > static_cast<uint32_t>(LossKind::CrossEntropy)) {
        return false;
    }
    cfg.loss = static_cast<LossKind>(loss);

    const uint32_t strategy = in.u32();
    const uint64_t capacity = in.u64();
    if (!in.ok() || strategy > static_cast<uint32_t>(ReplayStrategy::Stratified) ||
        capacity == 0 || capacity > (1ULL << 30)) {
        return false;
    }
    cfg.replay.strategy = static_cast<ReplayStrategy>(strategy);
    cfg.replay.capacity = static_cast<std::size_t>(capacity);
    cfg.replay.priority_alpha = in.f64();
    cfg.replay.priority_beta = in.f64();
    cfg.replay.priority_eps = in.f64();
    cfg.replay.max_priority = in.f64();
    cfg.replay.stratify_by_task = in.u8() != 0;
    const uint64_t max_per = in.u64();
    if (max_per > (1ULL << 30)) {
        return false;
    }
    cfg.replay.max_per_stratum = static_cast<std::size_t>(max_per);

    cfg.fisher.decay = in.f64();
    cfg.fisher.ewc_lambda = in.f64();
    cfg.fisher.eps = in.f64();
    cfg.fisher.max_fisher = in.f64();
    cfg.fisher.normalize = in.u8() != 0;
    cfg.enable_fisher = in.u8() != 0;
    cfg.enable_ewc = in.u8() != 0;

    cfg.enable_lora = in.u8() != 0;
    cfg.lora.rank = in.u32();
    cfg.lora.alpha = in.f32();
    cfg.lora.l2 = in.f32();
    cfg.lora.lr_scale = in.f32();
    cfg.lora.isolate_base = in.u8() != 0;
    const uint64_t n_targets = in.u64();
    if (!in.ok() || n_targets > (1ULL << 16)) {
        return false;
    }
    for (uint64_t i = 0; i < n_targets; ++i) {
        std::string s;
        if (!in.str(s)) {
            return false;
        }
        cfg.lora.target_params.push_back(std::move(s));
    }
    const uint64_t n_shapes = in.u64();
    if (!in.ok() || n_shapes > (1ULL << 16)) {
        return false;
    }
    for (uint64_t i = 0; i < n_shapes; ++i) {
        std::string name;
        if (!in.str(name)) {
            return false;
        }
        const uint64_t rows = in.u64();
        const uint64_t cols = in.u64();
        cfg.lora.shapes[std::move(name)] = {rows, cols};
    }

    const uint64_t max_snapshots = in.u64();
    const uint64_t max_total_bytes = in.u64();
    if (max_snapshots > (1ULL << 20) || max_total_bytes > (1ULL << 50)) {
        return false;
    }
    cfg.snapshot.max_snapshots = static_cast<std::size_t>(max_snapshots);
    cfg.snapshot.max_total_bytes = static_cast<std::size_t>(max_total_bytes);
    cfg.snapshot.auto_snapshot_before_rollback = in.u8() != 0;

    const uint64_t min_samples = in.u64();
    const uint64_t window = in.u64();
    if (min_samples > (1ULL << 20) || window > (1ULL << 24)) {
        return false;
    }
    cfg.drift.min_samples = static_cast<std::size_t>(min_samples);
    cfg.drift.window = static_cast<std::size_t>(window);
    cfg.drift.loss_rel_threshold = in.f64();
    cfg.drift.loss_z_threshold = in.f64();
    cfg.drift.feature_threshold = in.f64();
    cfg.drift.feature_l2_threshold = in.f64();
    cfg.drift.feature_max_norm = in.f64();
    cfg.drift.cooldown_steps = in.u32();
    cfg.drift.conflict_cosine_threshold = in.f64();
    cfg.drift.conflict_loss_ratio = in.f64();
    cfg.enable_drift = in.u8() != 0;

    cfg.plasticity.enabled = in.u8() != 0;
    cfg.plasticity.min_lr_factor = in.f64();
    cfg.plasticity.max_lr_factor = in.f64();
    cfg.plasticity.drift_boost = in.f64();
    cfg.plasticity.conflict_damp = in.f64();
    cfg.plasticity.loss_spike_damp = in.f64();
    cfg.plasticity.improvement_boost = in.f64();
    cfg.plasticity.improvement_target = in.f64();
    cfg.plasticity.return_rate = in.f64();
    cfg.plasticity.loss_ema_decay = in.f64();

    cfg.budget.max_steps = in.u64();
    cfg.budget.max_examples_seen = in.u64();
    cfg.budget.max_param_updates = in.u64();
    cfg.budget.max_replay_draws = in.u64();
    cfg.budget.max_tokens = in.u64();
    cfg.budget.max_snapshot_bytes = in.u64();
    cfg.budget.max_memory_bytes = in.u64();

    cfg.distillation_weight = in.f64();
    cfg.distillation_temperature = in.f64();
    cfg.auto_rollback_on_conflict = in.u8() != 0;
    cfg.auto_snapshot_every_steps = in.u64();
    cfg.seed = in.u64();

    const uint32_t opt_type = in.u32();
    if (!in.ok() || opt_type > static_cast<uint32_t>(OptimizerType::AdamW)) {
        return false;
    }
    cfg.optimizer.type = static_cast<OptimizerType>(opt_type);
    cfg.optimizer.lr = in.f32();
    cfg.optimizer.momentum = in.f32();
    cfg.optimizer.nesterov = in.u8() != 0;
    cfg.optimizer.weight_decay = in.f32();
    cfg.optimizer.beta1 = in.f32();
    cfg.optimizer.beta2 = in.f32();
    cfg.optimizer.eps = in.f32();
    cfg.optimizer.max_grad_norm = in.f32();
    cfg.optimizer.max_grad_value = in.f32();
    cfg.optimizer.decouple_weight_decay = in.u8() != 0;

    const uint32_t sched_type = in.u32();
    if (!in.ok() || sched_type > static_cast<uint32_t>(LRScheduleType::InverseSqrt)) {
        return false;
    }
    cfg.schedule.type = static_cast<LRScheduleType>(sched_type);
    cfg.schedule.base_lr = in.f32();
    cfg.schedule.min_lr = in.f32();
    cfg.schedule.warmup_steps = in.u64();
    cfg.schedule.total_steps = in.u64();
    cfg.schedule.decay_steps = in.u64();
    cfg.schedule.decay_rate = in.f32();
    cfg.schedule.power = in.f32();
    cfg.schedule.restart_period = in.f32();
    cfg.schedule.restart_mult = in.f32();
    cfg.schedule.cycle_min_lr = in.f32();
    if (!in.ok()) {
        return false;
    }
    std::string verr;
    return validate_online_config(cfg, &verr);
}

std::vector<uint8_t> OnlineLearner::serialize_session() const {
    if (!ok_) {
        return {};
    }
    ByteWriter w;
    w.u32(kSessionVersion);
    write_config(w);

    w.u64(static_cast<uint64_t>(params_->size()));
    for (const auto& p : *params_) {
        w.str(p.name);
        w.vec_f32(p.values);
    }

    w.u64(optimizer_.step_count());
    const auto& states = optimizer_.states();
    w.u64(static_cast<uint64_t>(states.size()));
    for (const auto& st : states) {
        w.str(st.name);
        w.u64(st.size);
        w.vec_f32(st.m);
        w.vec_f32(st.v);
    }

    w.u64(next_example_id_);
    w.u32(last_task_id_);

    plasticity_.write(w);
    replay_.write(w);
    fisher_.write(w);
    lora_.write(w);
    snapshots_.write(w);
    drift_.write(w);
    conflict_.write(w);
    distiller_.write(w);
    budget_.write(w);

    return pack_envelope(kSessionMagic, kSessionEnvelopeVersion, w.data);
}

bool OnlineLearner::deserialize_session(const std::vector<uint8_t>& bytes,
                                        std::string* error) {
    if (!require_ok(error)) {
        return false;
    }
    std::vector<uint8_t> payload;
    if (!unpack_envelope(kSessionMagic, kSessionEnvelopeVersion, bytes, payload,
                         error)) {
        return false;
    }
    ByteReader r(payload);
    const uint32_t session_version = r.u32();
    if (!r.ok() || session_version != kSessionVersion) {
        return set_fail(error, "online: unsupported session version");
    }
    OnlineConfig cfg;
    if (!read_config(r, cfg)) {
        return set_fail(error, "online: failed to decode session config");
    }

    const uint64_t pcount = r.u64();
    if (!r.ok() || pcount != params_->size() || pcount > (1ULL << 20)) {
        return set_fail(error, "online: session parameter count mismatch");
    }
    struct LoadedParam {
        std::string name;
        std::vector<float> values;
    };
    std::vector<LoadedParam> loaded_params;
    std::set<std::string> loaded_names;
    loaded_params.reserve(static_cast<std::size_t>(pcount));
    for (uint64_t i = 0; i < pcount; ++i) {
        LoadedParam lp;
        if (!r.str(lp.name) || !r.vec_f32(lp.values)) {
            return set_fail(error, "online: failed to decode session parameters");
        }
        if (!loaded_names.insert(lp.name).second) {
            return set_fail(error, "online: duplicate session parameter: " + lp.name);
        }
        const Parameter* live = find_param_by_name(*params_, lp.name);
        if (!live) {
            return set_fail(error, "online: session parameter not in live model: " + lp.name);
        }
        if (live->values.size() != lp.values.size()) {
            return set_fail(error, "online: session parameter size mismatch: " + lp.name);
        }
        for (float v : lp.values) {
            if (!finite_f(v)) {
                return set_fail(error, "online: session contains non-finite parameter value");
            }
        }
        loaded_params.push_back(std::move(lp));
    }

    const uint64_t step_count = r.u64();
    const uint64_t n_states = r.u64();
    if (!r.ok() || n_states > (1ULL << 20)) {
        return set_fail(error, "online: failed to decode optimizer states");
    }
    std::vector<OptimizerParamState> opt_states;
    opt_states.reserve(static_cast<std::size_t>(n_states));
    std::set<std::string> opt_names;
    for (uint64_t i = 0; i < n_states; ++i) {
        OptimizerParamState st;
        if (!r.str(st.name)) {
            return set_fail(error, "online: failed to decode optimizer parameter state");
        }
        if (!opt_names.insert(st.name).second) {
            return set_fail(error, "online: duplicate optimizer state: " + st.name);
        }
        st.size = r.u64();
        if (!r.vec_f32(st.m) || !r.vec_f32(st.v) || !r.ok() || st.size == 0) {
            return set_fail(error, "online: failed to decode optimizer parameter state");
        }
        const Parameter* live = find_param_by_name(*params_, st.name);
        if (!live || static_cast<uint64_t>(live->values.size()) != st.size) {
            return set_fail(error, "online: optimizer state parameter mismatch: " + st.name);
        }
        if (!st.m.empty() && st.m.size() != st.size) {
            return set_fail(error, "online: optimizer m buffer size mismatch");
        }
        if (!st.v.empty() && st.v.size() != st.size) {
            return set_fail(error, "online: optimizer v buffer size mismatch");
        }
        opt_states.push_back(std::move(st));
    }

    const uint64_t next_example = r.u64();
    const uint32_t last_task = r.u32();
    if (!r.ok() || next_example == 0) {
        return set_fail(error, "online: truncated or invalid session header");
    }

    Optimizer temp_opt(cfg.optimizer);
    temp_opt.set_step_count(step_count);
    if (!opt_states.empty()) {
        std::string oerr;
        if (!temp_opt.restore_state(opt_states, &oerr)) {
            return set_fail(error, "online: invalid session optimizer state: " + oerr);
        }
    }

    PlasticityController temp_plast(cfg.plasticity, cfg.schedule, step_count);
    if (!temp_plast.read(r)) {
        return set_fail(error, "online: failed to decode plasticity state");
    }
    ReplayBuffer temp_replay(cfg.replay, cfg.seed);
    if (!temp_replay.read(r)) {
        return set_fail(error, "online: failed to decode replay buffer");
    }
    FisherEwc temp_fisher(cfg.fisher);
    if (!temp_fisher.read(r)) {
        return set_fail(error, "online: failed to decode Fisher/EWC state");
    }
    LoRAManager temp_lora(cfg.lora, mix_seed(cfg.seed, 0x6C6F7261ULL));
    if (!temp_lora.read(r)) {
        return set_fail(error, "online: failed to decode LoRA adapters");
    }
    SnapshotManager temp_snaps(cfg.snapshot);
    if (!temp_snaps.read(r)) {
        return set_fail(error, "online: failed to decode snapshots");
    }
    DriftMonitor temp_drift(cfg.drift);
    if (!temp_drift.read(r)) {
        return set_fail(error, "online: failed to decode drift state");
    }
    ConflictDetector temp_conflict(cfg.drift);
    if (!temp_conflict.read(r)) {
        return set_fail(error, "online: failed to decode conflict state");
    }
    SelfDistiller temp_distill(
        DistillationConfig{cfg.distillation_weight, cfg.distillation_temperature});
    if (!temp_distill.read(r)) {
        return set_fail(error, "online: failed to decode distillation anchors");
    }
    BudgetAccountant temp_budget(cfg.budget);
    if (!temp_budget.read(r)) {
        return set_fail(error, "online: failed to decode budget state");
    }
    if (!r.ok() || !r.empty_left()) {
        return set_fail(error, "online: session payload has trailing or corrupt data");
    }

    // Commit point: all state decoded and validated.
    for (auto& live : *params_) {
        for (const auto& lp : loaded_params) {
            if (lp.name == live.name) {
                live.values = lp.values;
                live.grad.assign(live.values.size(), 0.0f);
                break;
            }
        }
    }
    cfg_ = std::move(cfg);
    try {
        optimizer_ = std::move(temp_opt);
    } catch (...) {
        return set_fail(error, "online: optimizer restore failed");
    }
    plasticity_ = std::move(temp_plast);
    replay_ = std::move(temp_replay);
    fisher_ = std::move(temp_fisher);
    lora_ = std::move(temp_lora);
    snapshots_ = std::move(temp_snaps);
    drift_ = std::move(temp_drift);
    conflict_ = std::move(temp_conflict);
    distiller_ = std::move(temp_distill);
    budget_ = std::move(temp_budget);
    next_example_id_ = next_example;
    last_task_id_ = last_task;
    lora_seed_ = mix_seed(cfg_.seed, 0x6C6F7261ULL);
    refresh_memory_budget();
    return true;
}

bool OnlineLearner::save_session(const std::string& path, std::string* error) const {
    if (!ok_) {
        if (error) {
            *error = init_error_.empty() ? "online: learner not initialized" : init_error_;
        }
        return false;
    }
    const std::vector<uint8_t> bytes = serialize_session();
    if (bytes.empty()) {
        return false;
    }
    return write_file_atomic(path, bytes, error);
}

bool OnlineLearner::load_session(const std::string& path, std::string* error) {
    std::vector<uint8_t> bytes;
    if (!read_file_all(path, bytes, error)) {
        return false;
    }
    return deserialize_session(bytes, error);
}

}  // namespace qwan::train::online
