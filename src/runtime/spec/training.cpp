#include "training.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace qwan {
namespace runtime {
namespace spec {

DraftTrainingCollector::DraftTrainingCollector(DraftTrainingConfig config)
    : config_(config) {}

void DraftTrainingCollector::observe(const VerificationOutcome& outcome,
                                     const VerificationItem& item,
                                     int64_t start_position) {
    for (const VerificationStepTrace& tr : outcome.trace) {
        if (tr.accepted && !config_.collect_accepted) continue;
        if (tr.replacement && !config_.collect_rejected) continue;
        if (tr.bonus && !config_.collect_bonus) continue;
        ++total_seen_;
        if (samples_.size() >= config_.max_samples) {
            ++dropped_;
            continue;
        }
        DraftTrainingSample s;
        s.request_id = item.request_id;
        s.slot = item.slot;
        s.start_position = start_position;
        s.depth = tr.depth;
        s.context_node_id = tr.context_node_id;
        s.draft_token = tr.draft_token;
        s.draft_prob = tr.draft_prob;
        s.emitted_token = tr.emitted_token;
        s.target_prob = tr.target_prob;
        s.accepted = tr.accepted;
        s.replacement = tr.replacement;
        s.bonus = tr.bonus;
        s.target_top_k = tr.target_top_k;
        samples_.push_back(std::move(s));
    }
}

bool DraftTrainingCollector::make_batch(DraftTrainingBatch& batch,
                                        size_t max_samples,
                                        bool consume) const {
    batch = DraftTrainingBatch();
    batch.total_seen = total_seen_;
    batch.dropped = dropped_;
    size_t limit = samples_.size();
    if (max_samples > 0 && max_samples < limit) limit = max_samples;
    batch.samples.assign(samples_.begin(),
                         samples_.begin() + static_cast<std::ptrdiff_t>(limit));
    if (consume && limit > 0) {
        DraftTrainingCollector* self = const_cast<DraftTrainingCollector*>(this);
        self->samples_.erase(
            self->samples_.begin(),
            self->samples_.begin() + static_cast<std::ptrdiff_t>(limit));
    }
    return !batch.samples.empty();
}

void DraftTrainingCollector::clear() {
    samples_.clear();
    total_seen_ = 0;
    dropped_ = 0;
}

namespace {

bool normalize_dense(const std::vector<double>& in, std::vector<double>& out,
                     std::string& error) {
    if (in.empty()) {
        error = "distribution vector is empty";
        return false;
    }
    out = in;
    double sum = 0.0;
    for (double p : out) {
        if (!std::isfinite(p) || p < 0.0) {
            error = "distribution contains invalid probability";
            return false;
        }
        sum += p;
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) {
        error = "distribution has zero mass";
        return false;
    }
    for (double& p : out) p /= sum;
    return true;
}

}  // namespace

bool compute_distillation_loss(const std::vector<double>& draft_probs,
                               const std::vector<double>& target_probs,
                               DistillationLoss& loss, std::string& error) {
    error.clear();
    loss = DistillationLoss();
    if (draft_probs.size() != target_probs.size()) {
        error = "draft and target probability vectors differ in size";
        return false;
    }
    std::vector<double> q;
    std::vector<double> p;
    if (!normalize_dense(draft_probs, q, error)) return false;
    if (!normalize_dense(target_probs, p, error)) return false;
    double ce = 0.0;
    double entropy = 0.0;
    double kl = 0.0;
    bool infinite = false;
    for (size_t i = 0; i < p.size(); ++i) {
        if (p[i] <= 0.0) continue;
        entropy -= p[i] * std::log(p[i]);
        if (q[i] <= 0.0) {
            infinite = true;
            continue;
        }
        ce -= p[i] * std::log(q[i]);
        kl += p[i] * (std::log(p[i]) - std::log(q[i]));
    }
    if (infinite) {
        ce = std::numeric_limits<double>::infinity();
        kl = std::numeric_limits<double>::infinity();
    }
    loss.cross_entropy = ce;
    loss.kl = kl;
    loss.entropy = entropy;
    size_t draft_arg = 0;
    size_t target_arg = 0;
    for (size_t i = 1; i < q.size(); ++i) {
        if (q[i] > q[draft_arg]) draft_arg = i;
    }
    for (size_t i = 1; i < p.size(); ++i) {
        if (p[i] > p[target_arg]) target_arg = i;
    }
    loss.top1_agreement = draft_arg == target_arg ? 1.0 : 0.0;
    return true;
}

bool compute_candidate_distillation_loss(
    const std::vector<Candidate>& draft,
    const std::vector<Candidate>& target, size_t vocab_size,
    DistillationLoss& loss, std::string& error) {
    error.clear();
    loss = DistillationLoss();
    size_t size = vocab_size;
    for (const Candidate& c : draft) {
        if (c.token < 0) {
            error = "draft candidate has negative token id";
            return false;
        }
        if (static_cast<size_t>(c.token) + 1 > size) {
            size = static_cast<size_t>(c.token) + 1;
        }
    }
    for (const Candidate& c : target) {
        if (c.token < 0) {
            error = "target candidate has negative token id";
            return false;
        }
        if (static_cast<size_t>(c.token) + 1 > size) {
            size = static_cast<size_t>(c.token) + 1;
        }
    }
    if (size == 0) {
        error = "candidate distributions are empty";
        return false;
    }
    std::vector<double> q(size, 0.0);
    std::vector<double> p(size, 0.0);
    for (const Candidate& c : draft) {
        if (!std::isfinite(c.prob) || c.prob < 0.0) {
            error = "draft candidate has invalid probability";
            return false;
        }
        q[static_cast<size_t>(c.token)] += c.prob;
    }
    for (const Candidate& c : target) {
        if (!std::isfinite(c.prob) || c.prob < 0.0) {
            error = "target candidate has invalid probability";
            return false;
        }
        p[static_cast<size_t>(c.token)] += c.prob;
    }
    return compute_distillation_loss(q, p, loss, error);
}

CallbackDraftTrainingHook::CallbackDraftTrainingHook(Fn fn)
    : fn_(std::move(fn)) {}

bool CallbackDraftTrainingHook::on_batch(const DraftTrainingBatch& batch,
                                         std::string& error) {
    error.clear();
    if (!fn_) {
        error = "training hook callback is not configured";
        return false;
    }
    if (!fn_(batch, error)) {
        if (error.empty()) error = "training hook callback failed";
        return false;
    }
    return true;
}

void DraftTrainingHookSet::add_hook(DraftTrainingHook* hook) {
    if (!hook) return;
    if (std::find(hooks_.begin(), hooks_.end(), hook) == hooks_.end()) {
        hooks_.push_back(hook);
    }
}

bool DraftTrainingHookSet::remove_hook(DraftTrainingHook* hook) {
    auto it = std::find(hooks_.begin(), hooks_.end(), hook);
    if (it == hooks_.end()) return false;
    hooks_.erase(it);
    return true;
}

void DraftTrainingHookSet::clear() { hooks_.clear(); }

bool DraftTrainingHookSet::dispatch(const DraftTrainingBatch& batch,
                                    std::string& error) const {
    error.clear();
    for (DraftTrainingHook* hook : hooks_) {
        if (!hook) continue;
        if (!hook->on_batch(batch, error)) {
            if (error.empty()) error = "draft training hook failed";
            return false;
        }
    }
    return true;
}

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
