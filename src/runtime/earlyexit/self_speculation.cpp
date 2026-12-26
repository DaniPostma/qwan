#include "self_speculation.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace qwan {
namespace runtime {
namespace earlyexit {

Status SelfSpeculationConfig::validate() const {
    if (!is_finite_float(min_confidence) || min_confidence < 0.0f ||
        min_confidence > 1.0f)
        return Status::InvalidArgument;
    if (!is_finite_float(min_margin) || min_margin < 0.0f ||
        min_margin > 1.0f)
        return Status::InvalidArgument;
    if (min_draft_layer < 0) return Status::InvalidArgument;
    if (max_draft_tokens <= 0) return Status::InvalidArgument;
    switch (mode) {
        case SpeculationMode::Disabled:
        case SpeculationMode::EarlyExitDraft:
        case SpeculationMode::FullDepthDraft:
            break;
        default:
            return Status::InvalidArgument;
    }
    return Status::Ok;
}

double SelfSpeculationStats::acceptance_rate() const {
    if (tokens_proposed == 0) return 0.0;
    return static_cast<double>(tokens_accepted) /
           static_cast<double>(tokens_proposed);
}

double SelfSpeculationStats::tokens_per_verify_pass() const {
    if (verify_passes == 0) return 0.0;
    double accepted = static_cast<double>(tokens_accepted);
    double base = static_cast<double>(verify_passes);
    return (base + accepted) / base;
}

double SelfSpeculationStats::rejection_rate() const {
    if (tokens_proposed == 0) return 0.0;
    return static_cast<double>(tokens_rejected) /
           static_cast<double>(tokens_proposed);
}

Status SelfSpeculationController::initialize(const SelfSpeculationConfig& cfg) {
    Status st = cfg.validate();
    if (st != Status::Ok) return st;
    config_ = cfg;
    stats_ = SelfSpeculationStats{};
    initialized_ = true;
    return Status::Ok;
}

Status SelfSpeculationController::set_config(const SelfSpeculationConfig& cfg) {
    Status st = cfg.validate();
    if (st != Status::Ok) return st;
    config_ = cfg;
    initialized_ = true;
    return Status::Ok;
}

bool SelfSpeculationController::should_speculate(
    int slot, const ExitDecision& decision) const {
    if (!initialized_ || !config_.enabled ||
        config_.mode == SpeculationMode::Disabled)
        return false;
    if (!decision.should_exit) return false;
    if (decision.layer < config_.min_draft_layer) return false;
    if (!is_finite_float(decision.calibrated_confidence) ||
        decision.calibrated_confidence < config_.min_confidence)
        return false;
    if (!is_finite_float(decision.margin) ||
        decision.margin < config_.min_margin)
        return false;
    if (hooks_.should_speculate) {
        if (!hooks_.should_speculate(slot, decision)) return false;
    }
    return true;
}

int SelfSpeculationController::effective_draft_tokens() const {
    int max_tokens = config_.max_draft_tokens;
    if (!config_.adaptive_draft_length ||
        stats_.verify_passes < config_.min_samples_for_adaptation)
        return max_tokens;
    double rate = stats_.acceptance_rate();
    if (rate < 0.25) return std::max(1, max_tokens / 4);
    if (rate < 0.50) return std::max(1, max_tokens / 2);
    if (rate < 0.75) return std::max(1, (max_tokens * 3) / 4);
    return max_tokens;
}

bool SelfSpeculationController::build_draft(int slot,
                                            const ExitDecision& decision,
                                            const float* logits,
                                            std::size_t vocab,
                                            DraftProposal& out) {
    out = DraftProposal{};
    if (!should_speculate(slot, decision)) return false;
    if (logits == nullptr || vocab == 0) return false;

    std::vector<float> logit_vec(logits, logits + vocab);
    if (hooks_.build_draft) {
        DraftProposal proposal;
        proposal.slot = slot;
        proposal.draft_layer = decision.layer;
        if (!hooks_.build_draft(slot, decision, logit_vec, proposal))
            return false;
        if (!proposal.valid || proposal.token_ids.empty()) return false;
        if (proposal.slot < 0) proposal.slot = slot;
        if (proposal.draft_layer < 0) proposal.draft_layer = decision.layer;
        int cap = effective_draft_tokens();
        if (static_cast<int>(proposal.token_ids.size()) > cap) {
            proposal.token_ids.resize(static_cast<std::size_t>(cap));
        }
        if (proposal.logits.empty()) proposal.logits = logit_vec;
        out = std::move(proposal);
        ++stats_.drafts;
        if (hooks_.on_draft) hooks_.on_draft(slot, out);
        return true;
    }

    // Default drafter: single greedy argmax token.
    std::size_t best = 0;
    float best_v = logits[0];
    for (std::size_t i = 1; i < vocab; ++i) {
        if (logits[i] > best_v) {
            best_v = logits[i];
            best = i;
        }
    }
    out.valid = true;
    out.slot = slot;
    out.draft_layer = decision.layer;
    out.token_ids.push_back(static_cast<int>(best));
    out.logits = std::move(logit_vec);
    out.confidence = decision.calibrated_confidence;
    ++stats_.drafts;
    if (hooks_.on_draft) hooks_.on_draft(slot, out);
    return true;
}

bool SelfSpeculationController::record_draft(const DraftProposal& proposal) {
    if (!initialized_ || !proposal.valid || proposal.token_ids.empty())
        return false;
    ++stats_.drafts;
    if (hooks_.on_draft) hooks_.on_draft(proposal.slot, proposal);
    return true;
}

VerificationResult SelfSpeculationController::record_verification(
    int slot, const DraftProposal& proposal,
    const std::vector<int>& verified_tokens) {
    VerificationResult res;
    res.slot = slot;
    if (!proposal.valid || proposal.token_ids.empty()) return res;

    res.proposed = static_cast<int>(proposal.token_ids.size());
    std::size_t limit =
        std::min(proposal.token_ids.size(), verified_tokens.size());
    std::size_t i = 0;
    while (i < limit && proposal.token_ids[i] == verified_tokens[i]) ++i;
    res.accepted = static_cast<int>(i);
    res.rejected = res.proposed - res.accepted;

    // A token beyond a fully-accepted draft prefix is the verification bonus.
    if (i == proposal.token_ids.size() &&
        verified_tokens.size() > i) {
        res.bonus = 1;
        res.committed_tokens.assign(verified_tokens.begin(),
                                    verified_tokens.begin() +
                                        static_cast<std::ptrdiff_t>(i + 1));
    } else {
        res.committed_tokens.assign(
            verified_tokens.begin(),
            verified_tokens.begin() + static_cast<std::ptrdiff_t>(i));
    }

    ++stats_.verify_passes;
    stats_.tokens_proposed += static_cast<uint64_t>(res.proposed);
    stats_.tokens_accepted += static_cast<uint64_t>(res.accepted);
    stats_.tokens_rejected += static_cast<uint64_t>(res.rejected);
    stats_.bonus_tokens += static_cast<uint64_t>(res.bonus);

    if (hooks_.on_verification) hooks_.on_verification(slot, res);
    return res;
}

void SelfSpeculationController::observe_exit(int slot,
                                             const ExitDecision& decision) {
    if (hooks_.on_exit) hooks_.on_exit(slot, decision);
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
