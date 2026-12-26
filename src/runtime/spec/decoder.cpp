#include "decoder.hpp"

#include <algorithm>
#include <cmath>
#include <unordered_map>
#include <utility>

namespace qwan {
namespace runtime {
namespace spec {

namespace {

AdaptiveDraftConfig adaptive_from_spec(const SpecConfig& config) {
    AdaptiveDraftConfig acfg;
    acfg.min_tokens = config.min_draft_tokens;
    acfg.max_tokens = config.max_draft_tokens;
    acfg.initial_tokens = config.max_draft_tokens;
    if (acfg.max_tokens < acfg.min_tokens) {
        acfg.max_tokens = acfg.min_tokens;
    }
    acfg.initial_tokens =
        std::max(acfg.min_tokens,
                 std::min(acfg.max_tokens, acfg.initial_tokens));
    return acfg;
}

}  // namespace

SpeculativeDecoder::SpeculativeDecoder(SpecConfig config, DraftModel* draft,
                                       TargetVerifier* target,
                                       RngProvider* rng_provider)
    : config_(config),
      draft_(draft),
      target_(target),
      rng_provider_(rng_provider ? rng_provider : &default_rng_),
      self_source_(nullptr),
      recovery_(nullptr),
      adaptive_(adaptive_from_spec(config)),
      training_collector_(nullptr) {
    if (config_.max_draft_tokens < config_.min_draft_tokens) {
        config_.max_draft_tokens = config_.min_draft_tokens;
    }
}

void SpeculativeDecoder::set_config(const SpecConfig& config) {
    config_ = config;
    if (config_.max_draft_tokens < config_.min_draft_tokens) {
        config_.max_draft_tokens = config_.min_draft_tokens;
    }
    adaptive_ = AdaptiveDraftLengthController(adaptive_from_spec(config_));
}

void SpeculativeDecoder::set_draft_model(DraftModel* draft) {
    draft_ = draft;
    external_failures_ = 0;
    external_disabled_ = false;
}

void SpeculativeDecoder::set_target_verifier(TargetVerifier* target) {
    target_ = target;
}

void SpeculativeDecoder::set_rng_provider(RngProvider* provider) {
    rng_provider_ = provider ? provider : &default_rng_;
}

void SpeculativeDecoder::set_self_speculation(
    SelfSpeculationSource* source, SelfSpeculationConfig config) {
    self_source_ = source;
    self_config_ = config;
}

void SpeculativeDecoder::set_recovery_port(KvRollbackPort* port) {
    recovery_.set_port(port);
}

void SpeculativeDecoder::set_training_collector(
    DraftTrainingCollector* collector) {
    training_collector_ = collector;
}

void SpeculativeDecoder::set_training_hook(DraftTrainingHook* hook) {
    training_hooks_.clear();
    if (hook) training_hooks_.add_hook(hook);
}

void SpeculativeDecoder::add_training_hook(DraftTrainingHook* hook) {
    training_hooks_.add_hook(hook);
}

bool SpeculativeDecoder::remove_training_hook(DraftTrainingHook* hook) {
    return training_hooks_.remove_hook(hook);
}

void SpeculativeDecoder::set_adaptive_config(
    const AdaptiveDraftConfig& config) {
    adaptive_ = AdaptiveDraftLengthController(config);
}

void SpeculativeDecoder::reset() {
    stats_.reset();
    adaptive_.reset();
    external_failures_ = 0;
    external_disabled_ = false;
}

void SpeculativeDecoder::note_external_failure() {
    ++external_failures_;
    if (self_config_.max_external_failures > 0 &&
        external_failures_ >= self_config_.max_external_failures) {
        external_disabled_ = true;
    }
}

bool SpeculativeDecoder::try_self(const DraftRequest& request,
                                  DraftResponse& response,
                                  std::string& error) {
    error.clear();
    response = DraftResponse();
    if (!config_.enable_self_speculation || !self_source_ ||
        self_config_.mode == SelfSpeculationMode::Disabled) {
        error = "self-speculation is unavailable";
        return false;
    }
    std::string head_error;
    std::string exit_error;
    if (self_config_.mode == SelfSpeculationMode::Auto ||
        self_config_.mode == SelfSpeculationMode::DraftHead) {
        response = DraftResponse();
        if (self_source_->draft_head(request, response, head_error) &&
            response.ok) {
            return true;
        }
        if (head_error.empty()) head_error = "draft head returned not ok";
        if (self_config_.mode == SelfSpeculationMode::DraftHead) {
            error = head_error;
            return false;
        }
    }
    if (self_config_.mode == SelfSpeculationMode::Auto ||
        self_config_.mode == SelfSpeculationMode::EarlyExit) {
        response = DraftResponse();
        if (self_source_->early_exit(request, response, exit_error) &&
            response.ok) {
            return true;
        }
        if (exit_error.empty()) exit_error = "early exit returned not ok";
        if (!head_error.empty()) {
            error = "draft head: " + head_error + "; early exit: " + exit_error;
        } else {
            error = exit_error;
        }
        return false;
    }
    error = "self-speculation mode is disabled";
    return false;
}

uint32_t SpeculativeDecoder::choose_draft_length(
    const DecodeStepRequest& request) const {
    uint32_t k = config_.enable_adaptive ? adaptive_.current_length()
                                         : config_.max_draft_tokens;
    if (k > config_.max_draft_tokens) k = config_.max_draft_tokens;
    if (k < config_.min_draft_tokens) k = config_.min_draft_tokens;
    if (request.max_new_tokens > 0 &&
        static_cast<int64_t>(k) > request.max_new_tokens) {
        k = static_cast<uint32_t>(request.max_new_tokens);
    }
    return k;
}

bool SpeculativeDecoder::step(const DecodeStepRequest& request,
                              DecodeStepResult& result, std::string& error) {
    std::vector<DecodeStepRequest> requests(1, request);
    std::vector<DecodeStepResult> results;
    if (!step_batch(requests, results, error)) {
        if (!results.empty()) result = results[0];
        return false;
    }
    result = results[0];
    return true;
}

bool SpeculativeDecoder::step_batch(
    const std::vector<DecodeStepRequest>& requests,
    std::vector<DecodeStepResult>& results, std::string& error) {
    error.clear();
    results.assign(requests.size(), DecodeStepResult());
    if (!target_) {
        error = "target verifier is not configured";
        return false;
    }
    if (requests.empty()) return true;

    struct Work {
        bool active = false;
        bool needs_draft = false;
        uint32_t draft_len = 0;
        DraftRequest dreq;
        ProposalTree tree;
        bool used_draft = false;
        bool used_self = false;
        bool used_fallback = false;
        std::unique_ptr<RandomSource> rng;
        VerificationParams vparams;
        size_t verify_index = 0;
    };

    std::vector<Work> works(requests.size());
    std::vector<size_t> active_indices;
    std::vector<size_t> draft_indices;

    for (size_t i = 0; i < requests.size(); ++i) {
        const DecodeStepRequest& req = requests[i];
        DecodeStepResult& res = results[i];
        res.request_id = req.request_id;
        res.base_position = req.start_position;
        res.new_position = req.start_position;
        if (req.max_new_tokens <= 0) continue;
        if (!std::isfinite(req.temperature) || req.temperature < 0.0) {
            error = "request temperature must be finite and non-negative";
            return false;
        }
        if (!std::isfinite(req.top_p) || req.top_p <= 0.0) {
            error = "request top_p must be finite and positive";
            return false;
        }
        Work& w = works[i];
        w.active = true;
        const bool greedy = req.greedy || config_.greedy;
        w.draft_len = choose_draft_length(req);
        w.needs_draft = w.draft_len > 0;
        w.dreq.request_id = req.request_id;
        w.dreq.slot = req.slot;
        w.dreq.prefix = req.prefix;
        w.dreq.start_position = req.start_position;
        w.dreq.max_tokens = w.draft_len;
        w.dreq.max_tree_nodes = config_.max_tree_nodes;
        w.dreq.max_branching = config_.max_branching;
        w.dreq.temperature = req.temperature;
        w.dreq.top_k = req.top_k;
        w.dreq.top_p = req.top_p;
        w.dreq.greedy = greedy;
        w.dreq.eos_token = req.eos_token;
        w.dreq.allowed_mask = req.allowed_mask;
        w.dreq.rng_seed = req.rng_seed;
        w.dreq.rng_stream = req.rng_stream;

        uint64_t stream_id =
            derive_stream(req.rng_seed, req.request_id, req.start_position,
                          req.rng_stream);
        w.rng = rng_provider_->make_stream(req.rng_seed, stream_id);
        if (!w.rng) {
            error = "RNG provider returned a null stream";
            return false;
        }
        w.vparams.mode = config_.acceptance;
        w.vparams.temperature = req.temperature;
        w.vparams.top_k = req.top_k;
        w.vparams.top_p = req.top_p;
        w.vparams.greedy = greedy;
        w.vparams.max_new_tokens = req.max_new_tokens;
        w.vparams.eos_token = req.eos_token;
        w.vparams.allowed_mask = req.allowed_mask;
        if (config_.capture_training && training_collector_) {
            w.vparams.trace_top_k =
                training_collector_->config().target_top_k;
        }
        active_indices.push_back(i);
        if (w.needs_draft) draft_indices.push_back(i);
    }

    if (active_indices.empty()) return true;

    // ---- Draft proposals (batch external, then self-speculation fallback) --
    std::vector<DraftResponse> external_responses;
    bool external_batch_ok = false;
    if (draft_ && !external_disabled_ && !draft_indices.empty()) {
        std::vector<DraftRequest> batch_reqs;
        batch_reqs.reserve(draft_indices.size());
        for (size_t idx : draft_indices) {
            batch_reqs.push_back(works[idx].dreq);
        }
        std::string draft_error;
        if (draft_->propose_batch(batch_reqs, external_responses,
                                  draft_error) &&
            external_responses.size() == batch_reqs.size()) {
            external_batch_ok = true;
        } else {
            note_external_failure();
        }
    }

    size_t draft_pos = 0;
    for (size_t idx : active_indices) {
        Work& w = works[idx];
        if (!w.needs_draft) {
            w.used_fallback = true;
            w.tree = ProposalTree();
            continue;
        }
        DraftResponse response;
        bool got = false;
        if (external_batch_ok && draft_pos < external_responses.size() &&
            external_responses[draft_pos].ok) {
            response = external_responses[draft_pos];
            got = true;
            w.used_draft = true;
        } else {
            if (external_batch_ok && draft_pos < external_responses.size() &&
                !external_responses[draft_pos].ok) {
                note_external_failure();
            }
            std::string self_error;
            if (try_self(w.dreq, response, self_error)) {
                got = true;
                w.used_self = true;
            }
        }
        ++draft_pos;
        if (got) {
            TreeBuildConfig tcfg;
            tcfg.max_depth = w.draft_len;
            tcfg.max_nodes = config_.max_tree_nodes;
            tcfg.max_branching = config_.max_branching;
            tcfg.min_probability = 0.0;
            tcfg.normalize = true;
            std::string tree_error;
            if (!build_proposal_tree(response, tcfg, w.tree, tree_error)) {
                w.tree = ProposalTree();
                w.used_draft = false;
                w.used_self = false;
                w.used_fallback = true;
            }
        } else {
            w.tree = ProposalTree();
            w.used_fallback = true;
        }
    }

    // ---- Target verification batch ----------------------------------------
    VerificationBatchRequest vreq;
    vreq.items.reserve(active_indices.size());
    for (size_t idx : active_indices) {
        const DecodeStepRequest& req = requests[idx];
        Work& w = works[idx];
        VerificationItem item;
        item.request_id = req.request_id;
        item.slot = req.slot;
        item.prefix = req.prefix;
        item.start_position = req.start_position;
        item.tree = w.tree;
        item.temperature = req.temperature;
        item.top_k = req.top_k;
        item.top_p = req.top_p;
        item.greedy = req.greedy || config_.greedy;
        item.acceptance = config_.acceptance;
        item.max_new_tokens = req.max_new_tokens;
        item.eos_token = req.eos_token;
        item.allowed_mask = req.allowed_mask;
        w.verify_index = vreq.items.size();
        vreq.items.push_back(std::move(item));
    }

    VerificationBatchResponse vresp;
    std::string verify_error;
    if (!target_->verify_batch(vreq, vresp, verify_error)) {
        error = verify_error.empty() ? "target verification failed"
                                     : verify_error;
        for (size_t idx : active_indices) {
            DecodeStepResult& res = results[idx];
            res.error = error;
            res.used_draft_model = works[idx].used_draft;
            res.used_self_speculation = works[idx].used_self;
            res.used_target_only_fallback = works[idx].used_fallback;
            RecoveryRequest rreq;
            rreq.request_id = requests[idx].request_id;
            rreq.slot = requests[idx].slot;
            rreq.base_position = requests[idx].start_position;
            rreq.proposed_draft_tokens =
                static_cast<uint32_t>(works[idx].tree.max_depth());
            rreq.proposed_tokens = works[idx].tree.best_path_tokens();
            RecoveryResult rr;
            std::string rerr;
            recovery_.rollback_to_base(rreq, rr, rerr);
            res.recovery = rr;
            res.new_position = requests[idx].start_position;
        }
        ++stats_.verification_errors;
        adaptive_.observe_error();
        return false;
    }

    std::unordered_map<uint64_t, const VerificationItemOutput*> by_id;
    for (const VerificationItemOutput& out : vresp.items) {
        by_id.emplace(out.request_id, &out);
    }

    for (size_t idx : active_indices) {
        const DecodeStepRequest& req = requests[idx];
        Work& w = works[idx];
        DecodeStepResult& res = results[idx];
        const VerificationItemOutput* tout = nullptr;
        if (w.verify_index < vresp.items.size() &&
            (vresp.items[w.verify_index].request_id == 0 ||
             vresp.items[w.verify_index].request_id == req.request_id)) {
            tout = &vresp.items[w.verify_index];
        } else {
            auto it = by_id.find(req.request_id);
            if (it != by_id.end()) tout = it->second;
        }
        if (!tout) {
            error = "target verifier omitted request " +
                    std::to_string(req.request_id);
            res.error = error;
            RecoveryRequest rreq;
            rreq.request_id = req.request_id;
            rreq.slot = req.slot;
            rreq.base_position = req.start_position;
            rreq.proposed_draft_tokens =
                static_cast<uint32_t>(w.tree.max_depth());
            rreq.proposed_tokens = w.tree.best_path_tokens();
            RecoveryResult rr;
            std::string rerr;
            recovery_.rollback_to_base(rreq, rr, rerr);
            res.recovery = rr;
            res.new_position = req.start_position;
            ++stats_.verification_errors;
            adaptive_.observe_error();
            return false;
        }

        VerificationItemOutput target_out = *tout;
        if (target_out.request_id == 0) target_out.request_id = req.request_id;
        VerificationOutcome outcome;
        std::string sample_error;
        if (!sampler_.sample(w.vparams, w.tree, target_out, *w.rng,
                             outcome, sample_error)) {
            error = sample_error.empty() ? "acceptance sampling failed"
                                         : sample_error;
            res.error = error;
            RecoveryRequest rreq;
            rreq.request_id = req.request_id;
            rreq.slot = req.slot;
            rreq.base_position = req.start_position;
            rreq.proposed_draft_tokens =
                static_cast<uint32_t>(w.tree.max_depth());
            rreq.proposed_tokens = w.tree.best_path_tokens();
            RecoveryResult rr;
            std::string rerr;
            recovery_.rollback_to_base(rreq, rr, rerr);
            res.recovery = rr;
            res.new_position = req.start_position;
            ++stats_.verification_errors;
            adaptive_.observe_error();
            return false;
        }

        res.used_draft_model = w.used_draft;
        res.used_self_speculation = w.used_self;
        res.used_target_only_fallback = w.used_fallback;
        res.accepted_draft_tokens = outcome.accepted_draft_tokens;
        res.proposed_draft_tokens = outcome.proposed_draft_tokens;
        res.verification = outcome;
        res.emitted_tokens.reserve(outcome.emitted.size());
        for (const AcceptedToken& at : outcome.emitted) {
            res.emitted_tokens.push_back(at.token);
            if (req.eos_token >= 0 && at.token == req.eos_token) {
                res.hit_eos = true;
            }
        }

        RecoveryRequest rreq;
        rreq.request_id = req.request_id;
        rreq.slot = req.slot;
        rreq.base_position = req.start_position;
        rreq.proposed_draft_tokens = outcome.proposed_draft_tokens;
        rreq.proposed_tokens = outcome.draft_path_tokens;
        RecoveryResult rr;
        std::string recovery_error;
        if (!recovery_.apply(rreq, outcome, rr, recovery_error)) {
            error = recovery_error.empty() ? "recovery failed"
                                           : recovery_error;
            res.error = error;
            res.new_position = req.start_position;
            return false;
        }
        res.recovery = rr;
        res.new_position = rr.committed_position;

        stats_.record(outcome);
        if (config_.enable_adaptive) adaptive_.observe(outcome);
        if (training_collector_) {
            training_collector_->observe(
                outcome, vreq.items[w.verify_index], req.start_position);
        }
        if (training_hooks_.size() > 0 && training_collector_ &&
            !training_collector_->empty()) {
            DraftTrainingBatch batch;
            training_collector_->make_batch(batch, 0, true);
            std::string hook_error;
            if (!training_hooks_.dispatch(batch, hook_error)) {
                error = hook_error.empty() ? "draft training hook failed"
                                           : hook_error;
                res.error = error;
                return false;
            }
        }
    }

    return true;
}

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
